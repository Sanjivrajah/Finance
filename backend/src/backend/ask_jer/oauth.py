import asyncio

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from mcp.server.auth.provider import AccessToken


READ_SCOPE = "finance:invoices:read"
APPROVALS_SCOPE = "finance:approvals:read"
WORKSPACE_READ = "finance:workspace:read"
WORKSPACE_WRITE = "finance:workspace:write"
SUPPORTED_SCOPES = (READ_SCOPE, APPROVALS_SCOPE, WORKSPACE_READ, WORKSPACE_WRITE)


def canonical_scope(value: str) -> str | None:
    """Invoice access is the baseline. Approval access requires additional consent."""
    requested = set(value.split(" "))
    if READ_SCOPE not in requested or not requested.issubset(SUPPORTED_SCOPES):
        return None
    return " ".join(scope for scope in SUPPORTED_SCOPES if scope in requested)


class JWTVerifier:
    def __init__(self, *, issuer: str, resource: str, jwks_url: str) -> None:
        self.issuer = issuer
        self.resource = resource
        self.jwks = jwt.PyJWKClient(jwks_url, timeout=5)

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            header = jwt.get_unverified_header(token)
            algorithm = header.get("alg")
            kid = header.get("kid")
            if algorithm not in ("RS256", "ES256") or not isinstance(kid, str) or not kid:
                return None
            jwk = await asyncio.to_thread(self.jwks.get_signing_key, kid)
            if jwk.algorithm_name != algorithm:
                return None
            key = jwk.key
            if algorithm == "ES256":
                if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
                    return None
            elif not isinstance(key, rsa.RSAPublicKey):
                return None
            claims = jwt.decode(
                token,
                key,
                algorithms=[algorithm],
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
