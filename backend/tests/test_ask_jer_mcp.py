import json
import time
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import NAMESPACE_DNS, uuid5

import httpx
import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

from backend.app import create_app
from backend.ask_jer.oauth import SUPPORTED_SCOPES
from backend.config import get_settings
from backend.db import get_database_engine
from backend.services import auth
from backend.ask_jer.server import READ_SCOPE, WIDGET_URI, AskJerSettings, create_mcp_app
from backend.models import Approval, BankLine, Transaction
from backend.services.chaser import kl_date

RESOURCE = "https://ask-jer.example.test/mcp"
APPROVALS_SCOPE = "finance:approvals:read"
PROJECT = "https://identity.example.test"
ISSUER = PROJECT + "/auth/v1"
OWNERS = {name: uuid5(NAMESPACE_DNS, name + ".example.test")
          for name in ("kopi-owner", "kedai-owner", "empty-owner", "unassigned-owner")}
METADATA = "https://ask-jer.example.test/.well-known/oauth-protected-resource/mcp"


@pytest.fixture
def ask_jer(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="staging-key", use="sig", alg="RS256")
    settings = AskJerSettings(mcp_url=RESOURCE)
    monkeypatch.setattr(get_settings(), "supabase_url", PROJECT)

    def get_jwks(client):
        assert client.uri == ISSUER + "/.well-known/jwks.json"
        return {"keys": [jwk]}

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", get_jwks)

    def token(subject, *, signing_key=key, **claims):
        defaults = {
            "iss": ISSUER,
            "aud": RESOURCE,
            "exp": int(time.time()) + 300,
            "sub": str(OWNERS.get(subject, subject)),
            "client_id": "chatgpt-staging",
            "scope": READ_SCOPE,
        }
        return jwt.encode(defaults | claims, signing_key, algorithm="RS256", headers={"kid": jwk["kid"]})

    return create_mcp_app(settings), token


async def test_oauth_discovery_and_invalid_tokens(ask_jer):
    app, token = ask_jer
    forged_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as client:
            metadata = await client.get(METADATA)
            assert metadata.status_code == 200
            assert metadata.json()["resource"] == RESOURCE
            assert metadata.json()["authorization_servers"] == [ISSUER]
            assert set(metadata.json()["scopes_supported"]) == set(SUPPORTED_SCOPES)

            call = {
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_receivable_invoice", "arguments": {"source_reference": "AJ-0001"}},
            }
            denied = await client.post(RESOURCE, json=call)
            assert denied.status_code == 401
            assert f'resource_metadata="{METADATA}"' in denied.headers["www-authenticate"]
            for credentials in (
                token("kopi-owner", aud="https://other.example.test/mcp"),
                token("kopi-owner", iss="https://other.example.test"),
                token("kopi-owner", exp=int(time.time()) - 1),
                token("kopi-owner", signing_key=forged_key),
            ):
                denied = await client.post(RESOURCE, json=call, headers={"Authorization": f"Bearer {credentials}"})
                assert denied.status_code == 401

            denied = await client.post(
                RESOURCE, json=call, headers={"Authorization": f"Bearer {token('kopi-owner', scope='other:read')}"}
            )
            assert denied.status_code == 403


@pytest.fixture
async def accounts(seeded, monkeypatch):
    users = {name: uid for name, uid in OWNERS.items() if name != "unassigned-owner"}

    async def confirm_email(credentials, *, signup):
        assert signup
        return users[credentials.email.split("@")[0]]

    monkeypatch.setattr(auth, "verify_credentials", confirm_email)
    monkeypatch.setattr(get_settings(), "finance_auth_local_preview", False)
    workspaces = {}
    try:
        for owner in users:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="https://app.test") as web:
                response = await web.post("/api/auth/sign-up", json={"email": f"{owner}@example.test", "password": "demo-password"})
                assert response.status_code == 204
                workspaces[owner] = await auth.session_workspace(web.cookies.get(auth.COOKIE))
                assert workspaces[owner] is not None
        assert len(set(workspaces.values())) == len(users)
        yield workspaces
    finally:
        async with get_database_engine().begin() as connection:
            for uid in users.values():
                await connection.execute(text("DELETE FROM finance_auth.accounts WHERE user_id = :uid"), {"uid": uid})


@pytest.fixture
async def receivables(session, frozen, accounts):
    today = kl_date(frozen.now())
    due = today - timedelta(days=10)
    kopi = accounts["kopi-owner"]
    kedai = accounts["kedai-owner"]

    def invoice(code, workspace_id, customer, **overrides):
        values = {
            "record_code": code, "workspace_id": workspace_id, "counterparty_name": customer,
            "type": "invoice", "direction": "in", "amount_sen": 125050, "channel": "web",
            "proof_status": "receipt_only", "approval_status": "approved",
            "reference_no": "INV-101", "date": due - timedelta(days=30), "due_date": due,
        }
        return Transaction(**(values | overrides))

    matched = invoice("AJ-0009", kopi, "Matched")
    session.add_all([
        invoice("AJ-0001", kopi, "Kopi Customer"),
        invoice("AJ-0001", kedai, "Kedai Customer"),
        invoice("AJ-0002", kedai, "Kedai Only", due_date=today),
        invoice("AJ-0003", kopi, "Paid", paid_at=frozen.now()),
        invoice("AJ-0004", kopi, "Due today", due_date=today),
        invoice("AJ-0005", kopi, "Rejected", approval_status="rejected"),
        invoice("AJ-0006", kopi, "Supplier", direction="out"),
        invoice("AJ-0007", kopi, "Other income", type="income"),
        invoice("AJ-0008", kopi, "Merged", approval_status="merged"),
        matched,
    ])
    await session.flush()
    session.add(BankLine(
        workspace_id=kopi, account_name="Fixture bank", date=today, description="Matched receipt",
        amount_sen=matched.amount_sen, direction="in", fingerprint="ask-jer-fixture",
        matched_transaction_id=matched.id,
    ))
    await session.commit()
    return today, due


@asynccontextmanager
async def signed_in_client(app, bearer):
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), headers={"Authorization": f"Bearer {bearer}"},
    ) as client:
        async with streamable_http_client(RESOURCE, http_client=client) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=10) as mcp:
                await mcp.initialize()
                yield mcp


@pytest.mark.db
async def test_overdue_tool_returns_only_the_signed_in_workspace(ask_jer, receivables, accounts):
    app, token = ask_jer
    today, due = receivables

    async def read_workspace(subject, expected_customer, expected_code, *, inspect_resources=False):
        async with signed_in_client(app, token(subject)) as mcp:
            if inspect_resources:
                tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}
                assert set(tools) >= {
                    "list_overdue_invoices", "get_receivable_invoice", "get_profile",
                    "count_customer_invoices", "list_pending_approvals",
                }
                assert tools["list_overdue_invoices"].meta["ui"]["resourceUri"] == WIDGET_URI
                resource = next(r for r in (await mcp.list_resources()).resources if str(r.uri) == WIDGET_URI)
                assert str(resource.uri) == WIDGET_URI
                assert resource.mime_type == "text/html;profile=mcp-app"
                widget = (await mcp.read_resource(resource.uri)).contents[0]
                assert "ui/notifications/tool-result" in widget.text
                another_workspace = await mcp.call_tool(
                    "list_overdue_invoices", {"workspace_id": accounts["kedai-owner"]}
                )
                if not another_workspace.is_error:
                    invoices = another_workspace.structured_content["invoices"]
                    assert [invoice["source_reference"] for invoice in invoices] == ["AJ-0001"]
            result = await mcp.call_tool("list_overdue_invoices", {})
            profile = await mcp.call_tool("get_profile", {})
            if expected_code is None and expected_customer is None:
                assert not result.is_error
                assert result.structured_content == {"as_of": today.isoformat(), "invoices": []}
                assert "No overdue customer invoices" in result.content[0].text
            else:
                assert not result.is_error, result.content
                assert result.structured_content == {
                    "as_of": today.isoformat(),
                    "invoices": [{
                        "reference": "INV-101",
                        "customer": expected_customer,
                        "due_date": due.isoformat(),
                        "amount_sen": 125050,
                        "source_reference": expected_code,
                    }],
                }
                assert f"{expected_customer} | due {due} | RM 1,250.50 | source {expected_code}" in result.content[0].text
            assert not profile.is_error
            return profile.structured_content["id"]

    async with app.router.lifespan_context(app):
        first = await read_workspace("kopi-owner", "Kopi Customer", "AJ-0001", inspect_resources=True)
        assert (await read_workspace("kopi-owner", "Kopi Customer", "AJ-0001")) == first
        assert (await read_workspace("kedai-owner", "Kedai Customer", "AJ-0001")) != first
        await read_workspace("empty-owner", None, None)

        async with signed_in_client(app, token("unassigned-owner")) as mcp:
            denied = await mcp.call_tool("list_overdue_invoices", {"workspace_id": accounts["kopi-owner"]})
            assert denied.is_error
            assert denied.structured_content is None


@pytest.mark.db
async def test_receivable_invoice_lookup(ask_jer, receivables, accounts):
    app, token = ask_jer
    today, due = receivables
    name = "get_receivable_invoice"
    async with app.router.lifespan_context(app):
        async with signed_in_client(app, token("kopi-owner")) as mcp:
            tool = next(t for t in (await mcp.list_tools()).tools if t.name == name)
            assert tool.annotations.read_only_hint
            assert tool.meta["securitySchemes"] == [{"type": "oauth2", "scopes": [READ_SCOPE]}]
            assert set(tool.input_schema["properties"]) == {"source_reference"}

            detail = await mcp.call_tool(name, {"source_reference": "AJ-0001"})
            assert not detail.is_error, detail.content
            assert detail.structured_content == {
                "as_of": today.isoformat(), "source_reference": "AJ-0001", "reference": "INV-101",
                "customer": "Kopi Customer", "amount_sen": 125050, "issue_date": (due - timedelta(days=30)).isoformat(),
                "due_date": due.isoformat(), "paid_at": None, "approval_status": "approved",
                "payment_status": "overdue",
            }
            summary = detail.content[0].text
            for field in ("AJ-0001", "INV-101", "Kopi Customer", "RM 1,250.50", due.isoformat()):
                assert field in summary

            for code, expected in (("AJ-0003", "marked_paid"), ("AJ-0004", "open"), ("AJ-0009", "bank_matched")):
                detail = await mcp.call_tool(name, {"source_reference": code})
                assert not detail.is_error, detail.content
                assert detail.structured_content["payment_status"] == expected

            # A foreign receivable, non-receivables, ineligible records and unknown sources look alike.
            for code in ("AJ-0002", "AJ-0005", "AJ-0006", "AJ-0007", "AJ-0008", "AJ-0999"):
                unavailable = await mcp.call_tool(name, {"source_reference": code})
                assert unavailable.is_error and unavailable.structured_content is None
                assert "Customer invoice not found." in unavailable.content[0].text
                assert "Kedai Customer" not in unavailable.content[0].text
            override = await mcp.call_tool(name, {"source_reference": "AJ-0002", "workspace_id": accounts["kedai-owner"]})
            assert override.is_error and override.structured_content is None

        async with signed_in_client(app, token("kedai-owner")) as mcp:
            detail = await mcp.call_tool(name, {"source_reference": "AJ-0001"})
            assert not detail.is_error, detail.content
            assert detail.structured_content["reference"] == "INV-101"
            assert detail.structured_content["customer"] == "Kedai Customer"

        async with signed_in_client(app, token("unassigned-owner")) as mcp:
            denied = await mcp.call_tool(name, {"source_reference": "AJ-0001"})
            assert denied.is_error and denied.structured_content is None


@pytest.mark.db
async def test_count_customer_invoices_across_payment_states(ask_jer, receivables):
    app, token = ask_jer
    async with app.router.lifespan_context(app):
        for owner, total in (("kopi-owner", 4), ("kedai-owner", 2), ("empty-owner", 0)):
            async with signed_in_client(app, token(owner)) as mcp:
                result = await mcp.call_tool("count_customer_invoices", {})
                assert not result.is_error, result.content
                assert result.structured_content == {"total": total}


@pytest.mark.db
async def test_pending_approvals_are_paginated_and_scoped(ask_jer, accounts, session):
    app, token = ask_jer

    def approval(owner, title, status):
        return Approval(
            workspace_id=accounts[owner], title=title, status=status,
            tier="amber", agent_name="Collector", action_type="pick_amount",
            payload_json={"amount_sen": 14850, "draft": {"body": "Private draft"}},
        )

    session.add_all([
        approval("kopi-owner", "Review faded receipt", "pending"),
        approval("kopi-owner", "Review salary advance", "pending"),
        approval("kopi-owner", "Previously approved", "approved"),
        approval("kopi-owner", "Duplicate on hold", "blocked"),
        approval("kedai-owner", "Review supplier receipt", "pending"),
    ])
    await session.commit()

    tool_name = "list_pending_approvals"
    scopes = f"{READ_SCOPE} {APPROVALS_SCOPE}"
    async with app.router.lifespan_context(app):
        async with signed_in_client(app, token("kopi-owner")) as mcp:
            denied = await mcp.call_tool(tool_name, {})
            assert denied.is_error and denied.structured_content is None
            assert APPROVALS_SCOPE in str(denied.meta["mcp/www_authenticate"])
            assert "Review faded receipt" not in denied.content[0].text

        async with signed_in_client(app, token("kopi-owner", scope=scopes)) as mcp:
            tool = next(t for t in (await mcp.list_tools()).tools if t.name == tool_name)
            assert tool.annotations.read_only_hint
            assert APPROVALS_SCOPE in tool.meta["securitySchemes"][0]["scopes"]
            assert set(tool.input_schema["properties"]) == {"limit", "offset"}
            first = await mcp.call_tool(tool_name, {"limit": 1})
            assert not first.is_error, first.content
            page = first.structured_content
            assert page["total"] == 2 and page["next_offset"] == 1
            assert [row["title"] for row in page["items"]] == ["Review salary advance"]
            assert page["items"][0]["amount_sen"] == 14850
            assert "Review salary advance" in first.content[0].text
            assert "RM 148.50" in first.content[0].text
            assert "Private draft" not in str(first.content)
            assert "draft" not in page["items"][0]

            second = await mcp.call_tool(tool_name, {"limit": 1, "offset": page["next_offset"]})
            page = second.structured_content
            assert page["total"] == 2 and page["next_offset"] is None
            assert [row["title"] for row in page["items"]] == ["Review faded receipt"]

            after_last = await mcp.call_tool(tool_name, {"offset": 10})
            assert after_last.structured_content == {"total": 2, "next_offset": None, "items": []}
            for arguments in ({"limit": 0}, {"limit": 51}, {"offset": -1}):
                invalid = await mcp.call_tool(tool_name, arguments)
                assert invalid.is_error and invalid.structured_content is None

        async with signed_in_client(app, token("kedai-owner", scope=scopes)) as mcp:
            result = await mcp.call_tool(tool_name, {})
            assert result.structured_content["total"] == 1
            assert [row["title"] for row in result.structured_content["items"]] == ["Review supplier receipt"]

        async with signed_in_client(app, token("empty-owner", scope=scopes)) as mcp:
            result = await mcp.call_tool(tool_name, {})
            assert result.structured_content == {"total": 0, "items": [], "next_offset": None}

        async with signed_in_client(app, token("unassigned-owner", scope=scopes)) as mcp:
            result = await mcp.call_tool(tool_name, {})
            assert result.is_error and result.structured_content is None


@pytest.mark.db
async def test_workspace_tools_review_is_owner_bound_and_single_use(ask_jer, accounts, session):
    from backend.ask_jer.oauth import WORKSPACE_READ, WORKSPACE_WRITE
    app, token = ask_jer
    approval = Approval(workspace_id=accounts["kopi-owner"], title="Check receipt", status="pending",
                        tier="amber", agent_name="Collector", action_type="pick_amount", payload_json={"amount_sen": 14850})
    session.add(approval)
    await session.commit()
    item = {"approval_id": approval.id}
    decision = {**item, "body": {"decision": "reject", "reason": "Incorrect receipt"}}
    full = " ".join((READ_SCOPE, WORKSPACE_READ, WORKSPACE_WRITE))
    async with app.router.lifespan_context(app):
        async with signed_in_client(app, token("kopi-owner", scope=f"{READ_SCOPE} {WORKSPACE_READ}")) as reader:
            denied = await reader.call_tool("decide_approval", decision)
            assert denied.is_error and WORKSPACE_WRITE in str(denied.meta)
        async with signed_in_client(app, token("kopi-owner", scope=full)) as owner:
            tools = {t.name: t for t in (await owner.list_tools()).tools}
            assert {"list_commitments","list_threads","search_company_knowledge","list_transactions",
                    "create_invoice","list_scheduled_tasks","get_cash_runway","capture_file"} <= tools.keys()
            assert tools["apply_reviewed_action"].meta["ui"]["visibility"] == ["app"]
            assert "telegram_chat_id" not in str(tools["update_workspace_settings"].input_schema)
            assert not {"reset","outbox","poll_now","open_session","status"} & tools.keys()
            review = await owner.call_tool("decide_approval", decision)
            assert not review.is_error, review.content
            assert review.meta["review"]["record"]["status"] == "pending"
            assert "apply_reviewed_action" not in str(review.content)
            assert review.meta["ticket"] not in str(review.content)
            ticket = {"ticket": review.meta["ticket"]}
            async with signed_in_client(app, token("kedai-owner", scope=full)) as other:
                assert (await other.call_tool("get_approval", item)).is_error
                assert (await other.call_tool("apply_reviewed_action", ticket)).is_error
            applied = await owner.call_tool("apply_reviewed_action", ticket)
            assert not applied.is_error, applied.content
            assert (await owner.call_tool("apply_reviewed_action", ticket)).is_error
            current = await owner.call_tool("get_approval", item)
            assert json.loads(current.content[0].text)["status"] == "rejected"


@pytest.mark.db
async def test_workspace_attachment_and_download_use_the_same_evidence(ask_jer, accounts, monkeypatch):
    import base64
    from backend.ask_jer.oauth import WORKSPACE_READ, WORKSPACE_WRITE
    app, token = ask_jer
    scopes = " ".join((READ_SCOPE, WORKSPACE_READ, WORKSPACE_WRITE))
    monkeypatch.setattr(get_settings(), "finance_local_admin", True)
    data = b"Supplier terms: invoices fall due in 30 days."
    async with app.router.lifespan_context(app):
        async with signed_in_client(app, token("kopi-owner", scope=scopes)) as owner:
            prepared = await owner.call_tool("upload_knowledge", {"title":"Test terms","kind":"supplier_terms","counterparty_name":"Test supplier"})
            assert not prepared.is_error, prepared.content
            assert prepared.meta["upload"]["required"]
            applied = await owner.call_tool("apply_reviewed_action", {
                "ticket": prepared.meta["ticket"],
                "attachment":{"filename":"terms.txt","media_type":"text/plain","data":base64.b64encode(data).decode()},
            })
            assert not applied.is_error, applied.content
            document_id = json.loads(applied.content[0].text)["document"]["document_id"]
            evidence = await owner.call_tool("document_file", {"document_id": document_id})
            assert base64.b64decode(evidence.meta["download"]["data"]) == data
            docs = await owner.call_tool("list_knowledge", {})
            assert "Test terms" in docs.content[0].text
        async with signed_in_client(app, token("kedai-owner", scope=scopes)) as other:
            assert (await other.call_tool("document_file", {"document_id": document_id})).is_error
            docs = await other.call_tool("list_knowledge", {})
            assert "Test terms" not in docs.content[0].text
