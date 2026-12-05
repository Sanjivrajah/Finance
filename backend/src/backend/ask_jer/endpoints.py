"""Canonical public endpoints shared by the OAuth issuer and its MCP resource."""
from typing import Annotated

from pydantic import AfterValidator, AnyHttpUrl, BeforeValidator


def _unambiguous(value):
    if isinstance(value, str) and ("\\" in value or "?" in value or "#" in value or any(c.isspace() for c in value)):
        raise ValueError("Specify an endpoint without whitespace, backslashes, query or fragment.")
    return value


def _issuer(url: AnyHttpUrl) -> AnyHttpUrl:
    if url.path or url.query or url.fragment or url.username is not None or url.password is not None:
        raise ValueError("Specify the canonical let jer origin without a trailing slash.")
    if url.scheme != "https" and url.host not in ("localhost", "127.0.0.1", "[::1]"):
        raise ValueError("The let jer issuer requires HTTPS outside loopback development.")
    return url


def _mcp(url: AnyHttpUrl) -> AnyHttpUrl:
    if url.scheme != "https" or url.path != "/mcp" or url.username is not None or url.password is not None or url.query or url.fragment:
        raise ValueError("Specify the public HTTPS Ask Jer endpoint ending in /mcp.")
    return url


IssuerOrigin = Annotated[AnyHttpUrl, BeforeValidator(_unambiguous), AfterValidator(_issuer)]
McpUrl = Annotated[AnyHttpUrl, BeforeValidator(_unambiguous), AfterValidator(_mcp)]
