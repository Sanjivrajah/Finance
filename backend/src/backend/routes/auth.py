"""First-party account endpoints for the let jer web app."""

import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from backend.services import web_auth
from backend.workspace_access import require_workspace_member

router = APIRouter(prefix="/auth", tags=["web auth"], dependencies=[Depends(web_auth.auth_config)])
write_checks = [Depends(web_auth.require_same_origin)]


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=4096)


async def credentials(request: Request) -> Credentials:
    # Suppress Pydantic's default echo of invalid inputs: this body contains a password.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Use a JSON request", headers=web_auth.PRIVATE_HEADERS)
    try:
        value = Credentials.model_validate(await request.json())
        if not re.fullmatch(r"[^\s@]+@[^\s@]+", value.email):
            raise ValueError
        return value
    except ValueError:
        raise HTTPException(422, "Invalid email or password", headers=web_auth.PRIVATE_HEADERS) from None


@router.post("/sign-in", dependencies=write_checks, status_code=204)
async def sign_in(request: Request, value: Credentials = Depends(credentials)):
    data = await web_auth.exchange("token", value.model_dump(), {"grant_type": "password"}, fallback_status=401)
    response = Response(status_code=204, headers=web_auth.PRIVATE_HEADERS)
    await web_auth.establish_session(data, request, response)
    return response


@router.post("/sign-up", dependencies=write_checks, status_code=204, responses={202: {"description": "Confirm email"}})
async def sign_up(request: Request, value: Credentials = Depends(credentials)):
    if len(value.password) < 8:
        raise HTTPException(422, "Use at least eight password characters", headers=web_auth.PRIVATE_HEADERS)
    flow = web_auth.LoginFlow.start()
    data = await web_auth.exchange("signup", {**value.model_dump(), "code_challenge": flow.challenge,
                                  "code_challenge_method": "s256"}, {"redirect_to": flow.callback_url()},
                                  fallback_status=422)
    if "access_token" not in data:
        try:
            UUID(data["id"])
        except (KeyError, ValueError, TypeError, AttributeError):
            raise HTTPException(503, "Account service unavailable", headers=web_auth.PRIVATE_HEADERS) from None
        response = Response(status_code=202, headers=web_auth.PRIVATE_HEADERS)
        flow.remember(response, 3600)
        return response
    response = Response(status_code=204, headers=web_auth.PRIVATE_HEADERS)
    await web_auth.establish_session(data, request, response)
    return response


@router.get("/callback")
async def callback(request: Request):
    flow = web_auth.LoginFlow.from_callback(request)
    code = request.query_params.get("code")
    failure = RedirectResponse("/auth/sign-in?error=confirmation", status_code=303, headers=web_auth.PRIVATE_HEADERS)
    if flow is None:
        return failure
    web_auth.clear_cookie(failure, "pkce")
    if not code or len(code) > 2048 or "error" in request.query_params:
        return failure
    response = RedirectResponse("/#mission-control", status_code=303, headers=web_auth.PRIVATE_HEADERS)
    try:
        data = await web_auth.exchange("token", {"auth_code": code, "code_verifier": flow.verifier},
                                       {"grant_type": "pkce"}, fallback_status=401)
        await web_auth.establish_session(data, request, response)
    except HTTPException:
        return failure
    return response


@router.get("/session")
async def session(request: Request):
    user_id = await web_auth.verified_web_user_id(request)
    require_workspace_member(user_id)
    return JSONResponse({"user": {"id": user_id}}, headers=web_auth.PRIVATE_HEADERS)


@router.post("/sign-out", dependencies=write_checks, status_code=204)
async def sign_out(request: Request):
    response = Response(status_code=204, headers=web_auth.PRIVATE_HEADERS)
    await web_auth.end_session(request, response)
    return response
