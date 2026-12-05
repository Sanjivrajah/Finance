"""Same-origin email sign-in and session endpoints."""
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from backend.local_admin import _loopback
from backend.services import auth

router = APIRouter(prefix="/api/auth")


async def start_session(user_id: UUID, request: Request) -> Response:
    token = await auth.start_session(user_id, request.cookies.get(auth.COOKIE))
    response = Response(status_code=204)
    response.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_SECONDS, httponly=True,
                        secure=not _loopback(request.url.hostname), samesite="lax", path="/")
    return response


@router.post("/sign-up")
async def signup(credentials: auth.Credentials, request: Request):
    user_id = await auth.verify_credentials(credentials, signup=True)
    if user_id is None:
        return Response(status_code=202)
    return await start_session(user_id, request)


@router.post("/sign-in")
async def signin(credentials: auth.Credentials, request: Request):
    user_id = await auth.verify_credentials(credentials, signup=False)
    if user_id is None:
        raise HTTPException(401, "Sign in to continue.")
    return await start_session(user_id, request)


@router.get("/session")
async def session_status(request: Request):
    if await auth.session_workspace(request.cookies.get(auth.COOKIE)) is None:
        raise HTTPException(401, "Sign in to continue.")
    return Response(status_code=204)


@router.post("/sign-out")
async def signout(request: Request):
    await auth.revoke_session(request.cookies.get(auth.COOKIE))
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE, path="/")
    return response
