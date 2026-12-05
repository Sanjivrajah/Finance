"""Ask Jer OAuth authorization endpoints on the let jer web origin."""
import base64
import binascii
import re
import secrets
from typing import Literal
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, SecretStr, ValidationError, model_validator
from pydantic_settings import SettingsConfigDict
from pydantic_settings.exceptions import SettingsError

from backend.ask_jer import grants
from backend.ask_jer.endpoints import IssuerOrigin, McpUrl
from backend.ask_jer.oauth import SUPPORTED_SCOPES, canonical_scope
from backend.services.auth import COOKIE

router = APIRouter()
PRIVATE = {"Cache-Control": "no-store", "Pragma": "no-cache", "Referrer-Policy": "no-referrer"}
OPAQUE_ID = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")


def browser_cookie_name(issuer: str) -> str:
    return "__Host-jer_connect" if issuer.startswith("https://") else "jer_connect"


def valid_callback(value: str) -> bool:
    url = urlsplit(value)
    if not url.hostname or url.username is not None or url.password is not None or "#" in value:
        return False
    if "\\" in value or any(ord(c) <= 32 for c in value):
        return False
    return url.scheme == "https"


class ClientSettings(grants.SigningSettings):
    model_config = SettingsConfigDict(env_prefix="ASK_JER_", hide_input_in_errors=True, url_preserve_empty_path=True)
    signing_key: SecretStr = Field(validation_alias="ASK_JER_OAUTH_SIGNING_KEY", min_length=32)
    oauth_issuer: IssuerOrigin
    mcp_url: McpUrl
    oauth_client_id: str = Field(min_length=1)
    oauth_client_secret: SecretStr = Field(min_length=32)
    oauth_redirect_uris: tuple[str, ...] = Field(min_length=1)

    @property
    def issuer(self) -> str:
        return str(self.oauth_issuer)

    @property
    def resource(self) -> str:
        return str(self.mcp_url)

    @model_validator(mode="after")
    def valid_deployment(self):
        if self.oauth_client_secret.get_secret_value() == self.signing_key.get_secret_value():
            raise ValueError("Use distinct client and issuer credentials.")
        for uri in self.oauth_redirect_uris:
            if not valid_callback(uri) or any(k in {"code", "error", "state", "iss"} for k, _ in parse_qsl(urlsplit(uri).query, keep_blank_values=True)):
                raise ValueError("Register the exact HTTPS callback URL.")
        return self


def settings() -> ClientSettings:
    try:
        return ClientSettings()
    except (SettingsError, ValidationError, ValueError):
        raise HTTPException(503, "Ask Jer connection is unavailable.") from None


def error(name: str, status: int = 400):
    headers = dict(PRIVATE)
    if name == "invalid_client":
        headers["WWW-Authenticate"] = 'Basic realm="Ask Jer"'
    return JSONResponse({"error": name}, status_code=status, headers=headers)


@router.get("/.well-known/oauth-authorization-server")
async def metadata():
    cfg = settings()
    return JSONResponse({
        "issuer": cfg.issuer,
        "authorization_endpoint": cfg.issuer + "/api/oauth/authorize",
        "token_endpoint": cfg.issuer + "/api/oauth/token",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": list(SUPPORTED_SCOPES),
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        "authorization_response_iss_parameter_supported": True,
    }, headers=PRIVATE)


def callback(uri: str, params: dict, issuer: str) -> str:
    target = urlsplit(uri)
    query = urlencode({**params, "iss": issuer})
    if target.query:
        query = target.query + "&" + query
    return target._replace(query=query).geturl()


@router.get("/api/oauth/authorize")
async def authorize(request: Request):
    cfg = settings()
    query = request.query_params
    if len(query) != len(query.multi_items()) or len(request.url.query) > 8192:
        return error("invalid_request")
    if query.get("client_id") != cfg.oauth_client_id or query.get("redirect_uri") not in cfg.oauth_redirect_uris:
        return error("invalid_request")
    state = query.get("state")
    if state is not None and not all(32 <= ord(c) < 127 for c in state):
        return error("invalid_request")
    scope = canonical_scope(query.get("scope", ""))
    failure = None
    if query.get("response_type") != "code":
        failure = "unsupported_response_type"
    elif query.get("resource") != cfg.resource:
        failure = "invalid_target"
    elif scope is None:
        failure = "invalid_scope"
    elif query.get("code_challenge_method") != "S256" or not OPAQUE_ID.fullmatch(query.get("code_challenge", "")):
        failure = "invalid_request"
    if failure:
        params = {"error": failure}
        if state is not None:
            params["state"] = state
        return RedirectResponse(callback(query["redirect_uri"], params, cfg.issuer), 303, headers=PRIVATE)
    cookie_name = browser_cookie_name(cfg.issuer)
    nonce = request.cookies.get(cookie_name, "")
    if not OPAQUE_ID.fullmatch(nonce):
        nonce = grants.new_secret()
    request_id = await grants.create_request({
        "state": state, "code_challenge": query["code_challenge"], "issuer": cfg.issuer,
        "resource": cfg.resource, "scope": scope, "client_id": cfg.oauth_client_id, "redirect_uri": query["redirect_uri"],
    }, browser_nonce=nonce)
    response = RedirectResponse(cfg.issuer + "/auth/connect?" + urlencode({"request": request_id}), 303, headers=PRIVATE)
    response.set_cookie(cookie_name, nonce, max_age=600, path="/",
                        httponly=True, samesite="lax", secure=cfg.issuer.startswith("https://"))
    return response


class ConsentDecision(BaseModel):
    request: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    decision: Literal["allow", "deny"]


async def consent(request: Request, request_id: str, decision: str | None):
    cfg = settings()
    if not OPAQUE_ID.fullmatch(request_id):
        return error("invalid_request")
    if decision is not None and request.headers.get("origin", cfg.issuer) != cfg.issuer:
        return error("invalid_request", 403)
    cookie_name = browser_cookie_name(cfg.issuer)
    result = await grants.consent_request(
        request_id=request_id, browser_nonce=request.cookies.get(cookie_name, ""), session=request.cookies.get(COOKIE, ""),
        issuer=cfg.issuer, resource=cfg.resource, client_id=cfg.oauth_client_id,
        redirect_uris=cfg.oauth_redirect_uris, decision=decision)
    if result is None:
        return error("invalid_request")
    if decision is None:
        return JSONResponse(result, headers=PRIVATE)
    uri, params = result
    return JSONResponse({"redirect_uri": callback(uri, params, cfg.issuer)}, headers=PRIVATE)


@router.get("/api/oauth/consent")
async def consent_info(request: Request):
    return await consent(request, request.query_params.get("request", ""), None)


@router.post("/api/oauth/consent")
async def consent_decision(request: Request, choice: ConsentDecision):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return error("invalid_request", 415)
    return await consent(request, choice.request, choice.decision)


def client_authenticated(cfg: ClientSettings, auth: str | None, fields: dict[str, str]):
    client, secret = fields.get("client_id", ""), fields.get("client_secret", "")
    if auth is not None:
        scheme, _, credentials = auth.partition(" ")
        if scheme.lower() != "basic" or "client_secret" in fields:
            return False
        try:
            pair = base64.b64decode(credentials, validate=True).decode("utf-8")
        except (ValueError, binascii.Error):
            return False
        client, separator, secret = pair.partition(":")
        client, secret = unquote_plus(client), unquote_plus(secret)
        if not separator or ("client_id" in fields and fields["client_id"] != client):
            return False
    return client == cfg.oauth_client_id and secrets.compare_digest(
        secret.encode(), cfg.oauth_client_secret.get_secret_value().encode())


@router.post("/api/oauth/token")
async def exchange(request: Request):
    cfg = settings()
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        return error("invalid_request")
    body = bytearray()
    async for chunk in request.stream():
        if len(chunk) + len(body) > 16384:
            return error("invalid_request")
        body.extend(chunk)
    try:
        pairs = parse_qsl(body.decode(), keep_blank_values=True, max_num_fields=32, strict_parsing=True)
    except ValueError:
        return error("invalid_request")
    fields = dict(pairs)
    if len(fields) != len(pairs):
        return error("invalid_request")
    if not client_authenticated(cfg, request.headers.get("authorization"), fields):
        return error("invalid_client", 401)
    if fields.get("resource", cfg.resource) != cfg.resource:
        return error("invalid_target")
    requested_scope = canonical_scope(fields["scope"]) if "scope" in fields else None
    if "scope" in fields and requested_scope is None:
        return error("invalid_scope")
    target = {"issuer": cfg.issuer, "resource": cfg.resource, "client_id": cfg.oauth_client_id, "requested_scope": requested_scope}
    if fields.get("grant_type") == "authorization_code":
        code, verifier, uri = fields.get("code", ""), fields.get("code_verifier", ""), fields.get("redirect_uri", "")
        if not OPAQUE_ID.fullmatch(code) or not VERIFIER.fullmatch(verifier) or uri not in cfg.oauth_redirect_uris:
            return error("invalid_grant")
        target.update(code=code, verifier=verifier, redirect_uri=uri)
    elif fields.get("grant_type") == "refresh_token":
        refresh = fields.get("refresh_token", "")
        if not OPAQUE_ID.fullmatch(refresh):
            return error("invalid_grant")
        target["refresh"] = refresh
    else:
        return error("unsupported_grant_type")
    try:
        result = await grants.redeem(**target)
    except grants.InvalidScope:
        return error("invalid_scope")
    return JSONResponse(result, headers=PRIVATE) if result else error("invalid_grant")
