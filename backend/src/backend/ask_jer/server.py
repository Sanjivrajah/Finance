from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from mcp.server.apps import Apps
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.routes import build_resource_metadata_url, create_protected_resource_routes
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.applications import Starlette

from backend.ask_jer.workspace_tools import CARD, register_workspace_tools
from backend.ask_jer.endpoints import IssuerOrigin, McpUrl
from backend.ask_jer.grants import LetJerTokenVerifier
from backend.ask_jer.oauth import APPROVALS_SCOPE, JWTVerifier, READ_SCOPE, SUPPORTED_SCOPES
from backend.config import get_settings
from backend.core import clock
from backend.db import get_database_engine, get_session_factory
from backend.services import approvals, chaser
from backend.services.auth import account_workspace
from backend.services.chaser import kl_date, overdue_invoices, receivable_by_record_code
from backend.tenancy import workspace_scope

WIDGET_URI = "ui://ask-jer/overdue-invoices.html"
WIDGET_FILE = Path(__file__).with_name("overdue-invoices.html")


def _https_endpoint(url: AnyHttpUrl) -> AnyHttpUrl:
    if url.scheme != "https" or url.username is not None or url.password is not None or url.query or url.fragment:
        raise ValueError("Use an HTTPS URL without credentials, query, or fragment.")
    return url


class AskJerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ASK_JER_", url_preserve_empty_path=True, hide_input_in_errors=True
    )

    mcp_url: McpUrl
    shared_files: bool = True
    oauth_issuer: IssuerOrigin | None = None


class InvoiceRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    reference: str
    customer: str | None
    due_date: date
    amount_sen: int
    source_reference: str


class OverdueInvoices(BaseModel):
    as_of: date
    invoices: list[InvoiceRow]


class InvoiceDetail(BaseModel):
    as_of: date
    source_reference: str
    reference: str
    customer: str | None
    amount_sen: int
    issue_date: date | None
    due_date: date | None
    paid_at: datetime | None
    approval_status: str
    payment_status: Literal["bank_matched", "marked_paid", "overdue", "open"]


def _format_rm(amount_sen: int) -> str:
    ringgit, sen = divmod(abs(amount_sen), 100)
    sign = "-" if amount_sen < 0 else ""
    return f"RM {sign}{ringgit:,}.{sen:02d}"


class CustomerInvoiceCount(BaseModel):
    total: int


class Profile(BaseModel):
    id: str


def create_mcp_app(settings: AskJerSettings | None = None) -> Starlette:
    settings = settings or AskJerSettings()
    resource = str(settings.mcp_url)
    # A Supabase UUID identifies an account only within the project that provisioned it.
    identity_issuer = get_settings().supabase_url.rstrip("/") + "/auth/v1"
    if settings.oauth_issuer is not None:
        issuer_url = settings.oauth_issuer
        verifier = LetJerTokenVerifier(issuer=str(issuer_url), resource=resource)
    else:
        issuer_url = _https_endpoint(AnyHttpUrl(identity_issuer))
        verifier = JWTVerifier(issuer=identity_issuer, resource=resource, jwks_url=identity_issuer + "/.well-known/jwks.json")

    ui = Apps()
    ui.add_html_resource(WIDGET_URI, WIDGET_FILE.read_text(encoding="utf-8"), title="Overdue customer invoices")
    ui.add_html_resource(CARD, Path(__file__).with_name("workspace-action.html").read_text(), title="Review workspace action")
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
    security = {"securitySchemes": [{"type": "oauth2", "scopes": [READ_SCOPE]}]}

    async def authorized_identity() -> tuple[UUID, int]:
        token = get_access_token()
        if token is None or token.subject is None:
            raise ToolError("This account has no Ask Jer workspace access.")
        try:
            user_id = UUID(token.subject)
        except ValueError:
            raise ToolError("This account has no Ask Jer workspace access.") from None
        async with get_database_engine().connect() as connection:
            workspace = await account_workspace(connection, user_id)
        if workspace is None:
            raise ToolError("Sign in to the let jer web app to set up your workspace.")
        return user_id, workspace

    @ui.tool(resource_uri=WIDGET_URI, annotations=read_only, meta=security)
    async def list_overdue_invoices() -> Annotated[CallToolResult, OverdueInvoices]:
        """List overdue customer invoices from the signed-in let jer workspace."""
        _, workspace_id = await authorized_identity()
        now = clock.now()
        with workspace_scope(workspace_id):
            async with get_session_factory()() as session:
                records = await overdue_invoices(session, now, workspace_id)

        rows = [
            InvoiceRow(
                reference=record.reference_no or record.record_code,
                customer=record.counterparty_name,
                due_date=record.due_date,
                amount_sen=record.amount_sen,
                source_reference=record.record_code,
            )
            for record in records
            if record.due_date is not None
        ]
        result = OverdueInvoices(as_of=kl_date(now), invoices=rows)
        summary = f"Overdue customer invoices as of {result.as_of.isoformat()} (Kuala Lumpur):"
        if not rows:
            summary += "\nNo overdue customer invoices."
        for row in rows:
            summary += (
                f"\n{row.reference} | {row.customer or 'Customer not recorded'} | "
                f"due {row.due_date.isoformat()} | {_format_rm(row.amount_sen)} | source {row.source_reference}"
            )
        return CallToolResult(
            content=[TextContent(type="text", text=summary)],
            structured_content=result.model_dump(mode="json"),
        )

    server = MCPServer(
        "Ask Jer",
        extensions=[ui],
        auth=AuthSettings(
            issuer_url=issuer_url,
            resource_server_url=settings.mcp_url,
            required_scopes=[READ_SCOPE],
            validate_token_resource=True,
        ),
        token_verifier=verifier,
    )

    @server.tool(annotations=read_only, meta={**security, "ui": {"visibility": ["model", "app"]}})
    async def get_receivable_invoice(
        source_reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)],
    ) -> Annotated[CallToolResult, InvoiceDetail]:
        """Inspect a customer invoice using its exact ledger source reference from the signed-in workspace."""
        _, workspace_id = await authorized_identity()
        today = kl_date(clock.now())
        with workspace_scope(workspace_id):
            async with get_session_factory()() as session:
                receivable = await receivable_by_record_code(session, workspace_id, source_reference)
        if receivable is None:
            raise ToolError("Customer invoice not found.")
        invoice, bank_matched = receivable
        if bank_matched:
            status = "bank_matched"
        elif invoice.paid_at is not None:
            status = "marked_paid"
        elif invoice.due_date is not None and invoice.due_date < today:
            status = "overdue"
        else:
            status = "open"

        result = InvoiceDetail(
            as_of=today, source_reference=invoice.record_code, reference=invoice.reference_no or invoice.record_code,
            customer=invoice.counterparty_name, amount_sen=invoice.amount_sen, issue_date=invoice.date,
            due_date=invoice.due_date, paid_at=invoice.paid_at, approval_status=invoice.approval_status,
            payment_status=status,
        )
        lines = [
            f"{result.reference} | {result.customer or 'Customer not recorded'} | {_format_rm(result.amount_sen)}",
            f"Issued {result.issue_date or 'date not recorded'} | due {result.due_date or 'date not recorded'}",
            f"Payment {status.replace('_', ' ')} | approval {result.approval_status.replace('_', ' ')}",
        ]
        if result.paid_at:
            lines.append(f"Marked paid on {kl_date(result.paid_at)}")
        lines.append(f"Source {result.source_reference} | as of {today} (Kuala Lumpur)")
        return CallToolResult(
            content=[TextContent(type="text", text="\n".join(lines))],
            structured_content=result.model_dump(mode="json"),
        )

    @server.tool(annotations=read_only, meta=security)
    async def count_customer_invoices() -> CustomerInvoiceCount:
        """Count customer invoice records in the signed-in ledger across payment states, excluding rejected and merged records."""
        _, workspace_id = await authorized_identity()
        with workspace_scope(workspace_id):
            async with get_session_factory()() as session:
                total = await chaser.count_customer_invoices(session, workspace_id)
        return CustomerInvoiceCount(total=total)

    @server.tool(annotations=read_only, meta={"ui": {"resourceUri": CARD}, "securitySchemes": [{"type": "oauth2", "scopes": [READ_SCOPE, APPROVALS_SCOPE]}]})
    async def list_pending_approvals(
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
        offset: Annotated[int, Field(ge=0, le=2147483647)] = 0,
    ) -> Annotated[CallToolResult, approvals.PendingApprovalsPage]:
        """Show items awaiting the owner's approval, newest first, with the full queue count. Use next_offset for the next page."""
        token = get_access_token()
        if token is None or APPROVALS_SCOPE not in token.scopes:
            metadata_url = build_resource_metadata_url(settings.mcp_url)
            challenge = (
                f'Bearer error="insufficient_scope", scope="{" ".join((READ_SCOPE, APPROVALS_SCOPE))}", '
                f'resource_metadata="{metadata_url}"'
            )
            return CallToolResult(is_error=True, content=[TextContent(
                type="text", text="Reconnect Ask Jer and allow read access to pending approvals.",
            )], meta={"mcp/www_authenticate": [challenge]})
        _, workspace_id = await authorized_identity()
        with workspace_scope(workspace_id):
            async with get_session_factory()() as session:
                page = await approvals.list_pending_approvals(session, workspace_id, limit=limit, offset=offset)
        lines = [f"{page.total} items awaiting approval."]
        for item in page.items:
            lines.append(f"Approval {item.id} | {item.title} | {_format_rm(item.amount_sen)} | {item.tier}")
        if page.next_offset is not None:
            lines.append(f"Next offset: {page.next_offset}")
        return CallToolResult(content=[TextContent(type="text", text="\n".join(lines))],
                              structured_content=page.model_dump(mode="json"))

    @server.tool(annotations=read_only, meta={**security, "openai/profile": True})
    async def get_profile() -> Profile:
        """Identify the signed-in Ask Jer account."""
        subject, _ = await authorized_identity()
        return Profile(id=sha256(f"{identity_issuer}\0{subject}".encode()).hexdigest())

    register_workspace_tools(server, authorized_identity, settings.mcp_url, shared_files=settings.shared_files)

    app = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[urlsplit(resource).netloc],
            allowed_origins=["https://chatgpt.com"],
        ),
    )
    # The SDK uses its mandatory transport scopes for discovery by default. Also advertise
    # the optional approval permission without requiring it for existing invoice clients.
    for route in create_protected_resource_routes(settings.mcp_url, [issuer_url], list(SUPPORTED_SCOPES)):
        app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", None) != route.path]
        app.router.routes.append(route)
    return app
