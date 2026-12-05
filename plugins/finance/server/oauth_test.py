import base64
import hashlib
import json
import os
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import ClientSession
from mcp.client.auth.oauth2 import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata

from finance_oauth import READ_SCOPE, oauth_from_environment
from server import create_server


ISSUER = "https://identity.example.test"
RESOURCE = "https://finance.example.test/mcp"
CLIENT_ID = "https://client.example.test/oauth/client.json"
REDIRECT_URI = "https://client.example.test/oauth/callback"
METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"


class MemoryCredentials:
    tokens = None
    client_info = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.client_info

    async def set_client_info(self, client_info):
        self.client_info = client_info


class GreetingOAuthTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.signing_key.public_key()))
        jwk.update(kid="test-key", use="sig", alg="RS256")
        with patch.dict(os.environ, {
            "FINANCE_MCP_AUTH": "oauth",
            "FINANCE_MCP_URL": RESOURCE,
            "FINANCE_OAUTH_ISSUER": ISSUER,
            "FINANCE_OAUTH_JWKS_URL": f"{ISSUER}/jwks",
        }):
            auth = oauth_from_environment()
        assert auth is not None
        _, verifier = auth
        patcher = patch.object(verifier.jwks, "fetch_data", return_value={"keys": [jwk]})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = create_server(auth).streamable_http_app(
            stateless_http=True, json_response=True, host="0.0.0.0"
        )
        self.transport = httpx2.ASGITransport(app=self.app)

    def token(self, *, signing_key=None, **overrides):
        claims = {
            "iss": ISSUER,
            "aud": RESOURCE,
            "exp": int(time.time()) + 300,
            "sub": "greeting-test-user",
            "azp": CLIENT_ID,
            "scope": READ_SCOPE,
        }
        return jwt.encode(
            claims | overrides,
            signing_key or self.signing_key,
            algorithm="RS256",
            headers={"kid": "test-key"},
        )

    async def test_missing_invalid_and_unscoped_tokens(self):
        async with self.app.router.lifespan_context(self.app):
            async with httpx2.AsyncClient(transport=self.transport) as client:
                metadata = await client.get(f"https://finance.example.test{METADATA_PATH}")
                self.assertEqual(metadata.status_code, 200)
                self.assertEqual(metadata.json()["resource"], RESOURCE)
                self.assertEqual(metadata.json()["authorization_servers"], [ISSUER])
                self.assertEqual(metadata.json()["scopes_supported"], [READ_SCOPE])

                no_token = await client.post(RESOURCE)
                self.assertEqual(no_token.status_code, 401)
                self.assertIn(METADATA_PATH, no_token.headers["WWW-Authenticate"])
                for invalid in (
                    self.token(aud="https://another.example.test/mcp"),
                    self.token(iss="https://another.example.test"),
                    self.token(exp=int(time.time()) - 1),
                    self.token(signing_key=rsa.generate_private_key(
                        public_exponent=65537, key_size=2048
                    )),
                    jwt.encode({"sub": "greeting-test-user"}, "x" * 32, algorithm="HS256"),
                ):
                    denied = await client.post(RESOURCE, headers={"Authorization": f"Bearer {invalid}"})
                    self.assertEqual(denied.status_code, 401)

                wrong_scope = self.token(scope="other:read")
                denied = await client.post(RESOURCE, headers={"Authorization": f"Bearer {wrong_scope}"})
                self.assertEqual(denied.status_code, 403)

    async def test_sign_in_and_call_greeting(self):
        authorization = {}

        async def redirect(url):
            self.assertEqual(urlsplit(url).path, "/authorize")
            authorization.update(parse_qs(urlsplit(url).query))
            self.assertEqual(authorization["code_challenge_method"], ["S256"])
            self.assertEqual(authorization["client_id"], [CLIENT_ID])
            self.assertEqual(authorization["resource"], [RESOURCE])
            self.assertIn(READ_SCOPE, authorization["scope"][0].split())

        async def callback():
            return AuthorizationCodeResult(
                code="test-code", state=authorization["state"][0], iss=ISSUER
            )

        async def dispatch(request):
            if request.url.host == "finance.example.test":
                return await self.transport.handle_async_request(request)
            self.assertEqual(request.url.host, "identity.example.test")
            if request.url.path == "/.well-known/oauth-authorization-server":
                return httpx2.Response(200, json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                    "token_endpoint_auth_methods_supported": ["none"],
                    "client_id_metadata_document_supported": True,
                    "authorization_response_iss_parameter_supported": True,
                })
            self.assertEqual(request.url.path, "/token")
            form = parse_qs((await request.aread()).decode())
            self.assertEqual(form["code"], ["test-code"])
            self.assertEqual(form["redirect_uri"], [REDIRECT_URI])
            self.assertEqual(form["resource"], [RESOURCE])
            verifier_hash = hashlib.sha256(form["code_verifier"][0].encode()).digest()
            challenge = base64.urlsafe_b64encode(verifier_hash).decode().rstrip("=")
            self.assertEqual([challenge], authorization["code_challenge"])
            return httpx2.Response(200, json={
                "access_token": self.token(),
                "token_type": "Bearer",
                "expires_in": 300,
                "scope": READ_SCOPE,
            })

        oauth = OAuthClientProvider(
            server_url=RESOURCE,
            client_metadata=OAuthClientMetadata(
                redirect_uris=[REDIRECT_URI], scope=READ_SCOPE, application_type="web"
            ),
            storage=MemoryCredentials(),
            redirect_handler=redirect,
            callback_handler=callback,
            client_metadata_url=CLIENT_ID,
        )
        async with self.app.router.lifespan_context(self.app):
            async with httpx2.AsyncClient(transport=httpx2.MockTransport(dispatch), auth=oauth) as client:
                async with streamable_http_client(RESOURCE, http_client=client) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                        self.assertEqual(set(tools), {"say_hi", "get_profile"})
                        self.assertEqual(tools["say_hi"].meta["securitySchemes"], [
                            {"type": "oauth2", "scopes": [READ_SCOPE]}
                        ])
                        self.assertIs(tools["get_profile"].meta["openai/profile"], True)
                        self.assertEqual(
                            (await session.call_tool("say_hi", {})).structured_content,
                            {"message": "Hi Chuan Zhe!"},
                        )
                        profile = await session.call_tool("get_profile", {})
                        self.assertFalse(profile.is_error, profile.content)
                        self.assertEqual(profile.structured_content, {
                            "id": hashlib.sha256(f"{ISSUER}\0greeting-test-user".encode()).hexdigest()
                        })


if __name__ == "__main__":
    unittest.main()
