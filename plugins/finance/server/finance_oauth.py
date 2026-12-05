import asyncio
import os
from urllib.parse import urlsplit

import jwt
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings


READ_SCOPE = "finance:greeting:read"


def require_https_url(variable: str) -> str:
    value = os.environ.get(variable, "")
    url = urlsplit(value)
    if not (
        url.scheme == "https"
        and url.hostname
        and url.username is None
        and url.password is None
        and not url.query
        and not url.fragment
        and not any(character.isspace() for character in value)
    ):
        raise ValueError(f"{variable} must be an HTTPS URL")
    return value


class JWTVerifier:
    def __init__(self, *, issuer: str, resource: str, jwks_url: str) -> None:
        self.issuer = issuer
        self.resource = resource
        self.jwks = jwt.PyJWKClient(jwks_url, timeout=5)

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            if jwt.get_unverified_header(token).get("alg") != "RS256":
                return None
            key = await asyncio.to_thread(self.jwks.get_signing_key_from_jwt, token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.resource,
                options={"require": ["iss", "aud", "exp", "sub"]},
            )
        except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
            return None

        subject = claims["sub"]
        client_id = claims.get("client_id") or claims.get("azp")
        scopes = claims.get("scope", "")
        if not (
            isinstance(subject, str)
            and subject.strip()
            and isinstance(client_id, str)
            and client_id.strip()
            and isinstance(scopes, str)
        ):
            return None

        return AccessToken(
            token=token,
            client_id=client_id,
            scopes=scopes.split(),
            expires_at=int(claims["exp"]),
            resource=self.resource,
            subject=subject,
            claims={"iss": self.issuer},
        )


def oauth_from_environment() -> tuple[AuthSettings, JWTVerifier] | None:
    mode = os.environ.get("FINANCE_MCP_AUTH", "none")
    if mode == "none":
        return None
    if mode != "oauth":
        raise ValueError("FINANCE_MCP_AUTH must be none or oauth")

    resource = require_https_url("FINANCE_MCP_URL")
    if urlsplit(resource).path != "/mcp":
        raise ValueError("FINANCE_MCP_URL must end with /mcp")
    issuer = require_https_url("FINANCE_OAUTH_ISSUER")
    jwks_url = require_https_url("FINANCE_OAUTH_JWKS_URL")
    auth = AuthSettings(
        issuer_url=issuer,
        resource_server_url=resource,
        required_scopes=[READ_SCOPE],
        validate_token_resource=True,
    )
    return auth, JWTVerifier(issuer=issuer, resource=resource, jwks_url=jwks_url)
