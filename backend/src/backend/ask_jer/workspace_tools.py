"""Publish the app's owner workflows through MCP, using the web handlers and their dependencies."""

import base64
import binascii
import inspect
import json
import secrets
from dataclasses import dataclass
from hashlib import sha256
from email.message import Message
from typing import Annotated
from urllib.parse import quote

import httpx
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.params import File, Form
from fastapi.routing import iter_route_contexts
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.routes import build_resource_metadata_url
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from backend.ask_jer.oauth import READ_SCOPE, WORKSPACE_READ, WORKSPACE_WRITE
from backend.config import get_settings
from backend.db import get_database_engine
from backend.services.studio_catalog import APP_PROCESSES
from backend.tenancy import workspace_scope

CARD = "ui://ask-jer/workspace-action.html"
# Host controls, login, transport and simulator endpoints are outside the owner tool catalog.
GROUPS = {
    "Capture",
    "Bank reconciliation",
    "Ledger",
    "Approvals",
    "Audit and policy",
    "Follow-ups",
    "Mission Control",
    "Treasury",
    "Company Knowledge",
    "Inbox",
    "Invoicing",
    "Scheduled Tasks Studio",
}
EXCLUDE = {"POST /api/mail/poll-now", "GET /api/mail/outbox"}
NAMES = {
    "decide": "decide_approval",
    "batch_approve": "batch_approve_items",
    "get_record": "get_audit_record",
    "summary_dashboard": "get_finance_briefing",
    "summary_treasury": "get_cash_actuals",
    "runway": "get_cash_runway",
    "search": "search_company_knowledge",
    "plan": "preview_scheduled_task",
    "manual": "run_scheduled_task",
    "save": "save_scheduled_task",
    "change_state": "change_scheduled_task_state",
    "activate": "activate_scheduled_task",
    "tasks": "list_scheduled_tasks",
    "runs": "list_scheduled_task_runs",
    "update_settings": "update_workspace_settings",
    "list_tools": "list_studio_processes",
    "sent": "list_sent_invoices",
    "receivables": "list_receivables",
    "attention": "list_task_findings",
    "counts": "get_task_counts",
    "skill_file": "get_task_instructions",
    "graph": "get_agent_workflow",
    "hold": "set_invoice_follow_up_hold",
    "activity": "get_workspace_activity",
    "totals": "get_dashboard_totals",
    "nudge": "draft_follow_up",
    "get_rules": "list_policy_rules",
    "get_simulation": "preview_policy",
    "dry_run": "test_scheduled_task",
    "relearn": "review_learned_facts",
}


class Attachment(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    media_type: str = Field(max_length=120)
    data: str = Field(max_length=32 * 1024 * 1024)


class BusinessSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    safety_buffer_sen: int | None = Field(default=None, ge=0, le=10_000_000_000)
    company_name: str | None = Field(default=None, min_length=1, max_length=200)
    owner_name: str | None = Field(default=None, min_length=1, max_length=120)


def reply(message, *, meta=None, error=False):
    return CallToolResult(content=[TextContent(type="text", text=message)], is_error=error, meta=meta)


def permissions(scopes):
    return {"securitySchemes": [{"type": "oauth2", "scopes": scopes}]}


def challenge(scopes, resource):
    token = get_access_token()
    if token and set(scopes).issubset(token.scopes):
        return None
    auth = f'Bearer error="insufficient_scope", scope="{" ".join(scopes)}", resource_metadata="{build_resource_metadata_url(resource)}"'
    return reply(
        "Reconnect Ask Jer to review the permissions for this workspace action.",
        meta={"mcp/www_authenticate": [auth]},
        error=True,
    )


@dataclass
class Operation:
    name: str
    method: str
    route: object
    api: FastAPI
    description: str

    @property
    def fields(self):
        d = self.route.dependant
        return [*d.path_params, *d.query_params, *d.header_params, *d.body_params]

    @property
    def file_field(self):
        return next((f for f in self.fields if isinstance(f.field_info, File)), None)

    def signature(self):
        params = []
        for f in self.fields:
            info = f.field_info
            if isinstance(info, File) or (self.name == "capture_file" and f.name == "channel"):
                continue
            annotation = (
                BusinessSettings
                if self.name == "update_workspace_settings" and f.name == "body"
                else info.annotation
            )
            if info.metadata:
                annotation = Annotated[(annotation, *info.metadata)]
            params.append(
                inspect.Parameter(
                    f.name,
                    inspect.Parameter.KEYWORD_ONLY,
                    annotation=annotation,
                    default=inspect.Parameter.empty if info.is_required() else info.default,
                )
            )
        return inspect.Signature(params, return_annotation=CallToolResult)

    async def invoke(self, workspace, args, attachment=None):
        d = self.route.dependant
        path = self.route.path
        for f in d.path_params:
            part = str(args[f.name])
            if not part or part in (".", "..") or any(c in part for c in "/\\\0"):
                raise ToolError("Invalid record reference.")
            path = path.replace("{" + f.name + "}", quote(part, safe=""))
        query = {f.alias: args[f.name] for f in d.query_params if args.get(f.name) is not None}
        headers = {f.alias: str(args[f.name]) for f in d.header_params if args.get(f.name) is not None}
        kwargs = {}
        if any(isinstance(f.field_info, Form) for f in d.body_params):
            kwargs["data"] = {f.alias: args[f.name] for f in d.body_params if args.get(f.name) is not None}
            if attachment is not None:
                try:
                    data = base64.b64decode(attachment.data, validate=True)
                except (ValueError, binascii.Error):
                    raise ToolError("Choose a valid file and try again.") from None
                if len(data) > get_settings().max_upload_mb * 1024**2:
                    raise ToolError("The file exceeds the workspace upload limit.")
                kwargs["files"] = {self.file_field.alias: (attachment.filename, data, attachment.media_type)}
        elif d.body_params:
            kwargs["json"] = args.get(d.body_params[0].name)
        with workspace_scope(workspace, source="ask_jer"):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.api), base_url="https://workspace.invalid"
            ) as client:
                response = await client.request(self.method, path, params=query, headers=headers, **kwargs)
        if not response.is_success:
            detail = (
                response.json().get("detail")
                if response.headers.get("content-type", "").startswith("application/json")
                else None
            )
            if isinstance(detail, list):
                detail = "; ".join(e.get("msg", "Invalid input") for e in detail if isinstance(e, dict))
            raise ToolError(str(detail or f"The workspace returned HTTP {response.status_code}."))
        return response


def operations():
    from backend.app import app
    from fastapi.routing import APIRoute

    routes = {
        f"{m} {r.path}": r
        for r in iter_route_contexts(app.routes)
        if isinstance(r.route, APIRoute)
        for m in r.methods
    }
    result = {}
    for process in APP_PROCESSES:
        if process.group not in GROUPS and process.id not in {"inspect_workspace", "manage_workspace"}:
            continue
        for key in process.routes:
            if key in EXCLUDE or key not in routes:
                continue
            r = routes[key]
            method = key.split()[0]
            source_name = r.name if r.name != "summary" else f"summary_{r.path.split('/')[2]}"
            name = NAMES.get(source_name, source_name)
            if name in result:
                if result[name].route.path != r.path:
                    raise ValueError(f"Duplicate workspace tool {name}")
                continue
            # A one-route app preserves FastAPI validation, inherited dependencies, feature flags and background work.
            # It has no network listener and cannot route a supplied reference to any other endpoint.
            api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
            api.state = app.state
            api.openapi = app.openapi
            api.add_api_route(
                r.path,
                r.endpoint,
                methods=[method],
                dependencies=r.dependencies,
                response_class=r.response_class,
                response_model=r.response_model,
                status_code=r.status_code,
            )
            result[name] = Operation(
                name,
                method,
                r,
                api,
                f"{r.summary or name.replace('_', ' ').capitalize()}. {process.description}",
            )
    return result


def response_result(response):
    kind = response.headers.get("content-type", "").split(";")[0]
    if kind == "application/json":
        return reply(response.text)
    if kind == "text/plain" and "content-disposition" not in response.headers:
        return reply(response.text)
    msg = Message()
    msg["Content-Disposition"] = response.headers.get("Content-Disposition", "")
    filename = msg.get_filename() or "download"
    return reply(
        f"{filename} is ready to download.",
        meta={
            "download": {
                "filename": filename,
                "type": kind,
                "data": base64.b64encode(response.content).decode("ascii"),
            }
        },
    )


async def remember_review(subject, workspace, operation, args, snapshot):
    secret = secrets.token_urlsafe(32)
    async with get_database_engine().begin() as conn:
        await conn.execute(text("DELETE FROM finance_auth.action_reviews WHERE expires_at <= now()"))
        await conn.execute(
            text("""INSERT INTO finance_auth.action_reviews
            (digest,user_id,workspace_id,operation,arguments,snapshot) VALUES
            (:digest,:uid,:workspace,:name,CAST(:args AS jsonb),CAST(:snapshot AS jsonb))"""),
            {
                "digest": sha256(secret.encode()).hexdigest(),
                "uid": subject,
                "workspace": workspace,
                "name": operation,
                "args": json.dumps(args),
                "snapshot": json.dumps(snapshot),
            },
        )
    return secret


async def take_review(subject, workspace, secret):
    async with get_database_engine().begin() as conn:
        result = await conn.execute(
            text("""DELETE FROM finance_auth.action_reviews WHERE digest=:digest
            AND user_id=:uid AND workspace_id=:workspace AND expires_at>now() RETURNING operation, arguments, snapshot"""),
            {"digest": sha256(secret.encode()).hexdigest(), "uid": subject, "workspace": workspace},
        )
        return result.mappings().first()


def register_workspace_tools(server, identity, resource, *, shared_files):
    catalog = operations()
    read = [READ_SCOPE, WORKSPACE_READ]
    write = [*read, WORKSPACE_WRITE]

    async def evidence(op, workspace, args):
        # For decisions that refer to a record, show the current record before the owner confirms.
        lookups = {
            "decide_approval": ("get_approval", "approval_id"),
            "approve_send": ("get_follow_up", "fu_id"),
            "send_invoice": ("get_invoice", "invoice_id"),
        }
        if op.name in lookups:
            lookup, field = lookups[op.name]
            return (await catalog[lookup].invoke(workspace, {field: args[field]})).json()
        if op.name == "batch_approve_items":
            return [
                (await catalog["get_approval"].invoke(workspace, {"approval_id": i})).json()
                for i in args["body"]["ids"]
            ]
        if op.name == "send_gap_reminders":
            ids = (args.get("body") or {}).get("follow_up_ids")
            if not ids:
                raise ToolError(
                    "Review the cash runway and supply the specific follow-up IDs for the reminders."
                )
            return [(await catalog["get_follow_up"].invoke(workspace, {"fu_id": i})).json() for i in ids]
        return None

    def register(op):
        changes = op.method != "GET"
        scopes = write if changes else read

        async def call(**arguments):
            if denied := challenge(scopes, resource):
                return denied
            subject, workspace = await identity()
            args = jsonable_encoder(arguments, exclude_unset=True)
            if not shared_files and (
                op.name in {"send_invoice", "document_file", "get_logo"}
                or (op.file_field is not None and op.file_field.field_info.is_required())
            ):
                raise ToolError(
                    "This staging service does not share the web app’s evidence storage. Use let jer for this file operation."
                )

            if not changes:
                return response_result(await op.invoke(workspace, args))
            snapshot = await evidence(op, workspace, args)
            key = await remember_review(subject, workspace, op.name, args, snapshot)
            details = {"operation": op.name, "arguments": args, "record": snapshot}
            file = op.file_field if shared_files else None
            return reply(
                "Review the proposed action in the card and confirm to apply it.",
                meta={
                    "review": details,
                    "ticket": key,
                    "upload": None
                    if file is None
                    else {
                        "required": file.field_info.is_required(),
                        "maxBytes": get_settings().max_upload_mb * 1024**2,
                    },
                },
            )

        call.__signature__ = op.signature()
        server.add_tool(
            call,
            name=op.name,
            description=op.description
            + (" Opens a review card before applying changes." if changes else ""),
            annotations=ToolAnnotations(
                read_only_hint=not changes, destructive_hint=changes, open_world_hint=changes
            ),
            meta={
                **permissions(scopes),
                **(
                    {"ui": {"resourceUri": CARD, "visibility": ["model", "app"]}}
                    if changes
                    or op.name
                    in {"document_file", "export_ledger", "export_record", "get_invoice_pdf", "get_logo"}
                    else {}
                ),
            },
        )

    for op in catalog.values():
        register(op)

    @server.tool(
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True),
        meta={**permissions(write), "ui": {"visibility": ["app"]}},
    )
    async def apply_reviewed_action(
        ticket: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")], attachment: Attachment | None = None
    ) -> CallToolResult:
        """Apply the single action the signed-in owner confirmed in the review card."""
        if denied := challenge(write, resource):
            return denied
        subject, workspace = await identity()
        reviewed = await take_review(subject, workspace, ticket)
        if not reviewed:
            raise ToolError(
                "This review expired or was already used. Check the workspace before starting a new review."
            )
        op = catalog[reviewed["operation"]]
        args = reviewed["arguments"]
        if attachment and (op.file_field is None or not shared_files):
            raise ToolError("This action does not accept an attachment.")
        if await evidence(op, workspace, args) != reviewed["snapshot"]:
            raise ToolError("The record changed. Open a fresh review before confirming.")
        return response_result(await op.invoke(workspace, args, attachment))
