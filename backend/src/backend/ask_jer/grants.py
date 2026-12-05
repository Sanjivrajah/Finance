"""Persist only digests of OAuth credentials in the private account schema."""
import hmac
import secrets
from base64 import urlsafe_b64encode
from hashlib import sha256

from mcp.server.auth.provider import AccessToken
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import text

from backend.ask_jer.oauth import canonical_scope
from backend.db import get_database_engine
from backend.services.auth import digest

ACCESS_SECONDS = 3600


class InvalidScope(ValueError):
    """The token request specified a different scope than the owner consented to."""


def new_secret() -> str:
    return secrets.token_urlsafe(32)


class SigningSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ASK_JER_OAUTH_", hide_input_in_errors=True)
    signing_key: SecretStr = Field(min_length=32)


def signed_handle(handle: str, issuer: str, resource: str) -> str:
    key = SigningSettings().signing_key.get_secret_value().encode()
    payload = "\x00".join(("aj1", issuer, resource, handle)).encode()
    signature = urlsafe_b64encode(hmac.digest(key, payload, "sha256")).rstrip(b"=").decode()
    return f"aj1.{handle}.{signature}"


def pkce_challenge(verifier: str) -> str:
    return urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


async def create_request(fields: dict, *, browser_nonce: str) -> str:
    request_id = new_secret()
    async with get_database_engine().begin() as conn:
        await conn.execute(text("DELETE FROM finance_auth.oauth_grants WHERE expires_at <= now()"))
        await conn.execute(text("""
            INSERT INTO finance_auth.oauth_grants
                (request_digest, browser_digest, state, challenge, issuer, resource, scope, client_id, redirect_uri, expires_at)
            VALUES (:request_digest, :browser_digest, :state, :code_challenge, :issuer, :resource, :scope,
                    :client_id, :redirect_uri, now() + interval '10 minutes')
        """), {**fields, "request_digest": digest(request_id), "browser_digest": digest(browser_nonce)})
    return request_id


async def consent_request(*, request_id: str, browser_nonce: str, session: str, issuer: str,
                          resource: str, client_id: str, redirect_uris: tuple[str, ...], decision: str | None):
    async with get_database_engine().begin() as conn:
        args = {"request": digest(request_id), "nonce": digest(browser_nonce), "session": digest(session),
                "issuer": issuer, "resource": resource, "client": client_id}
        result = await conn.execute(text("""
            SELECT g.id, g.scope, g.state, g.redirect_uri, s.user_id
            FROM finance_auth.oauth_grants g CROSS JOIN finance_auth.sessions s
            WHERE g.request_digest=:request AND g.browser_digest=:nonce AND g.expires_at > now()
              AND g.issuer=:issuer AND g.resource=:resource AND g.client_id=:client
              AND s.digest=:session AND s.expires_at > now() AND (g.user_id IS NULL OR g.user_id=s.user_id)
            FOR UPDATE OF g
        """), args)
        row = result.mappings().one_or_none()
        if row is None or canonical_scope(row["scope"]) is None or row["redirect_uri"] not in redirect_uris:
            return None
        if decision is None:
            # Keep an already open consent screen tied to the account that reviewed it.
            await conn.execute(text("UPDATE finance_auth.oauth_grants SET user_id=:user_id WHERE id=:id"),
                               {"id": row["id"], "user_id": row["user_id"]})
            return {"client_name": "ChatGPT", "scope": row["scope"]}
        response = {"state": row["state"]} if row["state"] is not None else {}
        if decision == "deny":
            await conn.execute(text("DELETE FROM finance_auth.oauth_grants WHERE id=:id"), {"id": row["id"]})
            response["error"] = "access_denied"
        else:
            code = new_secret()
            await conn.execute(text("""
                UPDATE finance_auth.oauth_grants SET request_digest=NULL, browser_digest=NULL, state=NULL,
                    code_digest=:code, user_id=:user_id, expires_at=now() + interval '5 minutes' WHERE id=:id
            """), {"code": digest(code), "user_id": row["user_id"], "id": row["id"]})
            response["code"] = code
        return row["redirect_uri"], response


async def redeem(*, issuer: str, resource: str, client_id: str, code: str | None = None,
                 redirect_uri: str | None = None, verifier: str | None = None, refresh: str | None = None,
                 requested_scope: str | None = None):
    access_token, refresh_token = signed_handle(new_secret(), issuer, resource), new_secret()
    args = {"issuer": issuer, "resource": resource, "client": client_id,
            "access": digest(access_token), "refresh": digest(refresh_token), "seconds": ACCESS_SECONDS}
    if code is not None and verifier is not None:
        condition = "code_digest=:old AND redirect_uri=:redirect AND challenge=:challenge"
        args.update(old=digest(code), redirect=redirect_uri, challenge=pkce_challenge(verifier))
        unused = condition + " AND access_digest IS NULL"
        replay = condition
        expiry = "now() + interval '30 days'"
    elif refresh is not None:
        unused = "refresh_digest=:old"
        replay = "id IN (SELECT grant_id FROM finance_auth.oauth_spent_refresh WHERE digest=:old)"
        args["old"] = digest(refresh)
        expiry = "expires_at"
    else:
        return None
    async with get_database_engine().begin() as conn:
        # A single conditional update consumes the code or refresh credential once, including concurrent retries.
        query = f"""
            UPDATE finance_auth.oauth_grants SET access_digest=:access, refresh_digest=:refresh,
                access_expires_at=least({expiry}, now() + make_interval(secs => :seconds)),
                expires_at={expiry}
            WHERE {unused} AND issuer=:issuer AND resource=:resource
              AND client_id=:client AND expires_at > now()
            RETURNING id, scope, ceil(extract(epoch FROM (access_expires_at - now())))::int AS seconds
        """
        row = (await conn.execute(text(query), args)).mappings().one_or_none()
        if row is None:
            # A correctly authenticated replay revokes only this consent's token family.
            await conn.execute(text(f"""
                DELETE FROM finance_auth.oauth_grants WHERE {replay} AND access_digest IS NOT NULL
                    AND issuer=:issuer AND resource=:resource AND client_id=:client
            """), args)
            return None
        if canonical_scope(row["scope"]) is None or (requested_scope is not None and requested_scope != row["scope"]):
            # Raising rolls back the credential rotation, leaving the original grant usable.
            raise InvalidScope
        if refresh is not None:
            await conn.execute(text("""
                INSERT INTO finance_auth.oauth_spent_refresh (digest, grant_id) VALUES (:old, :grant_id)
            """), {"old": args["old"], "grant_id": row["id"]})
    return {"access_token": access_token, "token_type": "Bearer", "expires_in": row["seconds"],
            "refresh_token": refresh_token, "scope": row["scope"]}


async def lookup_access_token(token: str, *, issuer: str, resource: str) -> AccessToken | None:
    if len(token) != 91 or not token.isascii():
        return None
    version, _, remainder = token.partition(".")
    handle, _, signature = remainder.partition(".")
    if version != "aj1" or len(handle) != 43 or len(signature) != 43:
        return None
    if not hmac.compare_digest(token, signed_handle(handle, issuer, resource)):
        return None
    async with get_database_engine().connect() as conn:
        result = await conn.execute(text("""
            SELECT user_id, client_id, scope, access_expires_at FROM finance_auth.oauth_grants
            WHERE access_digest=:digest AND issuer=:issuer AND resource=:resource
              AND access_expires_at > now() AND expires_at > now()
        """), {"digest": digest(token), "issuer": issuer, "resource": resource})
        row = result.mappings().one_or_none()
    if row is None or canonical_scope(row["scope"]) is None:
        return None
    return AccessToken(token=token, client_id=row["client_id"], scopes=row["scope"].split(" "),
                       expires_at=int(row["access_expires_at"].timestamp()), resource=resource,
                       subject=str(row["user_id"]), claims={"iss": issuer})


class LetJerTokenVerifier:
    def __init__(self, *, issuer: str, resource: str) -> None:
        SigningSettings()
        self.issuer = issuer
        self.resource = resource

    async def verify_token(self, token: str) -> AccessToken | None:
        return await lookup_access_token(token, issuer=self.issuer, resource=self.resource)
