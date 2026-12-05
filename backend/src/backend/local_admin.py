"""Local runtime controls require an explicit opt-in and a loopback request."""
from ipaddress import ip_address
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from backend.config import get_settings
from backend.tenancy import scoped_workspace


def _loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host or "").is_loopback
    except ValueError:
        return False


def is_loopback_request(request: Request) -> bool:
    if not request.client:
        return False
    if not _loopback(request.client.host) or not _loopback(request.url.hostname):
        return False
    if any(header in request.headers for header in ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip")):
        return False
    origin = request.headers.get("origin")
    return origin is None or _loopback(urlsplit(origin).hostname)


def local_admin_available(request: Request) -> bool:
    return scoped_workspace() is None and get_settings().finance_local_admin and is_loopback_request(request)


def require_local_admin(request: Request) -> None:
    if not local_admin_available(request):
        raise HTTPException(404, "Local controls are unavailable.")
