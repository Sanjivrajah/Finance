import argparse
import os
from hashlib import sha256
from typing import TypedDict

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from finance_oauth import READ_SCOPE, JWTVerifier, oauth_from_environment


def say_hi() -> dict[str, str]:
    """Say hi to Chuan Zhe."""
    return {"message": "Hi Chuan Zhe!"}


class Profile(TypedDict):
    id: str


def get_profile() -> Profile:
    """Return the stable profile ID for the signed-in Finance demo user."""
    token = get_access_token()
    if token is None or not token.subject or not token.claims:
        raise ValueError("Authentication required")
    identity = f"{token.claims['iss']}\0{token.subject}"
    return {"id": sha256(identity.encode()).hexdigest()}


def create_server(auth: tuple[AuthSettings, JWTVerifier] | None = None) -> MCPServer:
    settings, verifier = auth if auth else (None, None)
    server = MCPServer("finance", auth=settings, token_verifier=verifier)
    read_only = ToolAnnotations(readOnlyHint=True)
    if settings:
        security = {"securitySchemes": [{"type": "oauth2", "scopes": [READ_SCOPE]}]}
        server.add_tool(say_hi, annotations=read_only, meta=security)
        server.add_tool(
            get_profile,
            annotations=read_only,
            meta={**security, "openai/profile": True},
        )
    else:
        server.add_tool(say_hi, annotations=read_only)
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the Finance MCP greeting demo.")
    parser.add_argument("--http", action="store_true", help="Serve Streamable HTTP at /mcp.")
    args = parser.parse_args()
    if args.http:
        try:
            server = create_server(oauth_from_environment())
        except ValueError as error:
            parser.error(str(error))
        server.run(
            transport="streamable-http",
            host="0.0.0.0",
            port=int(os.environ.get("PORT", "8000")),
            stateless_http=True,
            json_response=True,
        )
    else:
        create_server().run(transport="stdio")
