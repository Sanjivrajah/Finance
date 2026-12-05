"""Wire the receipt and ledger APIs into let jer."""

from fastapi import Depends, FastAPI, HTTPException, Request
from sqlalchemy.dialects.postgresql import insert

from backend.config import get_settings
from backend.core.policy import PolicyConfig
from backend.db import get_session_factory
from backend.local_admin import local_admin_available
from backend.models import DEFAULT_WORKSPACE_ID, WorkspaceSettings
from backend.routes import approvals, audit, bank, capture, documents, events, policy, transactions
from backend.routes.health import router as workspace_router
from backend.services.policy_store import default_policy_rows


async def initialize_workspace() -> None:
    async with get_session_factory()() as session, session.begin():
        statement = insert(WorkspaceSettings).values(
            id=DEFAULT_WORKSPACE_ID, company_name="let jer", owner_name="Owner",
            safety_buffer_sen=PolicyConfig().safety_buffer_sen,
        ).on_conflict_do_nothing(index_elements=["id"]).returning(WorkspaceSettings.id)
        if (await session.scalar(statement)) is not None:
            session.add_all(default_policy_rows())


def require_live_provider() -> None:
    if message := get_settings().capture_setup_error:
        raise HTTPException(status_code=503, detail=message)


def register_capture_routes(app: FastAPI) -> None:
    @app.get("/api/capture/status")
    async def capture_status(request: Request) -> dict[str, str | bool | None]:
        settings = get_settings()
        return {"local_admin": local_admin_available(request), "model_provider": settings.model_provider, "setup_error": settings.capture_setup_error}

    for module in (capture, bank):
        app.include_router(module.router, prefix="/api", dependencies=[Depends(require_live_provider)])
    for module in (documents, approvals, audit, policy, events, transactions):
        app.include_router(module.router, prefix="/api")
    app.include_router(workspace_router, prefix="/api")
