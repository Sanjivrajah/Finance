"""Verify Supabase-style ES256 access tokens with an ephemeral issuer key."""

import time

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from backend.ask_jer.oauth import JWTVerifier
from backend.ask_jer.server import READ_SCOPE

ISSUER = "https://accounts.example.test/auth/v1"
RESOURCE = "https://ask-jer.example.test/mcp"


async def test_es256_requires_issuer_resource_expiry_and_a_matching_public_key(monkeypatch):
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk.update(kid="test-key", alg="ES256", use="sig", key_ops=["verify"])
    verifier = JWTVerifier(issuer=ISSUER, resource=RESOURCE, jwks_url=f"{ISSUER}/.well-known/jwks.json")
    mislabeled = jwk | {"kid": "other-algorithm", "alg": "ES384"}
    monkeypatch.setattr(verifier.jwks, "fetch_data", lambda: {"keys": [jwk, mislabeled]})
    claims = {
        "iss": ISSUER, "aud": RESOURCE, "exp": int(time.time()) + 300,
        "sub": "demo-owner", "client_id": "test-client", "scope": READ_SCOPE,
    }

    def sign(signing_key=key, *, kid="test-key", **overrides):
        return jwt.encode(claims | overrides, signing_key, algorithm="ES256", headers={"kid": kid})

    token = await verifier.verify_token(sign())
    assert token is not None
    assert (token.subject, token.client_id, token.resource, token.scopes) == (
        "demo-owner", "test-client", RESOURCE, [READ_SCOPE],
    )
    assert await verifier.verify_token(sign(aud="authenticated")) is None
    assert await verifier.verify_token(sign(iss="https://other.example.test/auth/v1")) is None
    assert await verifier.verify_token(sign(exp=int(time.time()) - 60)) is None
    assert await verifier.verify_token(sign(ec.generate_private_key(ec.SECP256R1()))) is None

    # The resource server applies its normal per-tool scope check to these exact scopes.
    ordinary_scope = await verifier.verify_token(sign(scope="openid"))
    assert ordinary_scope is not None and ordinary_scope.scopes == ["openid"]
    assert await verifier.verify_token(sign(kid="other-algorithm")) is None
