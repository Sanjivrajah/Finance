"""Tests for /api/settings: masked secrets, .env persistence, live reload, audit trail, and offline tests."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings, set_env_file_override
from backend.models import AuditEvent, WorkspaceSettings


@pytest.fixture
def isolated_env(tmp_path: Path) -> Iterator[Path]:
    """Point settings_store at a temp .env and restore os.environ + cache afterward."""
    env_file = tmp_path / ".env"
    env_file.write_text("# let jer test config\nMODEL_PROVIDER=fake\nOPENAI_MODEL_DEFAULT=gpt-6-luna\n", encoding="utf-8")
    snapshot = dict(os.environ)
    set_env_file_override(env_file)
    try:
        yield env_file
    finally:
        set_env_file_override(None)
        os.environ.clear()
        os.environ.update(snapshot)
        get_settings.cache_clear()


async def test_get_settings_returns_groups_and_masks_secrets(
    client: httpx.AsyncClient, isolated_env: Path
) -> None:
    resp = await client.get("/api/settings")
    assert resp.status_code == 200
    body = resp.json()
    for section in ("ai", "voice", "brain", "telegram", "email", "automation", "workspace", "workers", "options"):
        assert section in body
    assert body["ai"]["model_provider"] == "fake"
    assert body["ai"]["openai_api_key"] == {"is_set": False, "masked": ""}
    assert body["env_file"] == str(isolated_env)


async def test_put_settings_persists_env_reloads_live_and_redacts_audit(
    client: httpx.AsyncClient, session: AsyncSession, isolated_env: Path
) -> None:
    secret_key = "sk-test-super-secret-9876"
    resp = await client.put(
        "/api/settings",
        json={
            "openai_model_default": "gpt-6-sol",
            "openai_reasoning_effort": "medium",
            "openai_live_service_tier": "priority",
            "openai_api_key": secret_key,
            "telegram_owner_chat_id": "555123456",
            "telegram_staff": [{"chat_id": "111222", "name": "Aisyah"}, {"chat_id": "333444", "name": "Ravi"}],
            "mail_redirect_mode": "all",
            "mail_redirect_to": "demo@example.com",
            "chaser_undo_seconds": 12,
            "company_name": "Kopi & Co KL",
            "safety_buffer_sen": 2500000,
        },
    )
    assert resp.status_code == 200
    body = resp.json()

    # Live settings reloaded and returned safely
    assert body["ai"]["openai_model_default"] == "gpt-6-sol"
    assert body["ai"]["openai_reasoning_effort"] == "medium"
    assert body["voice"]["openai_live_service_tier"] == "priority"
    assert body["ai"]["openai_api_key"]["is_set"] is True
    assert secret_key not in body["ai"]["openai_api_key"]["masked"]
    assert body["ai"]["openai_api_key"]["masked"].endswith("9876")
    assert body["telegram"]["telegram_staff"] == [
        {"chat_id": "111222", "name": "Aisyah"},
        {"chat_id": "333444", "name": "Ravi"},
    ]
    assert body["email"]["mail_redirect_mode"] == "all"
    assert body["automation"]["chaser_undo_seconds"] == 12
    assert body["workspace"]["company_name"] == "Kopi & Co KL"
    assert body["workspace"]["safety_buffer_sen"] == 2500000
    assert body["workspace"]["telegram_chat_id"] == "555123456"

    # .env file preserved comment and wrote keys
    env_text = isolated_env.read_text(encoding="utf-8")
    assert "# let jer test config" in env_text
    assert "OPENAI_MODEL_DEFAULT=gpt-6-sol" in env_text
    assert "OPENAI_LIVE_SERVICE_TIER=priority" in env_text
    assert "TELEGRAM_STAFF_CHAT_IDS=111222:Aisyah,333444:Ravi" in env_text

    # Workspace row in Postgres was updated
    ws = (await session.execute(select(WorkspaceSettings))).scalar_one()
    assert ws.company_name == "Kopi & Co KL"
    assert ws.telegram_chat_id == "555123456"

    # Audit event was recorded and does NOT contain raw secret
    events = (await session.execute(select(AuditEvent).order_by(AuditEvent.id.desc()))).scalars().all()
    settings_event = next(e for e in events if e.step_title == "You updated app settings")
    assert secret_key not in str(settings_event.details_json)
    assert settings_event.details_json["changes"]["openai_api_key"]["after"] == "<updated>"

    # Leaving secret blank preserves it; clear_secrets removes it
    keep = await client.put("/api/settings", json={"openai_api_key": "", "chaser_undo_seconds": 10})
    assert keep.status_code == 200
    assert keep.json()["ai"]["openai_api_key"]["is_set"] is True

    cleared = await client.put("/api/settings", json={"clear_secrets": ["openai_api_key"]})
    assert cleared.status_code == 200
    assert cleared.json()["ai"]["openai_api_key"] == {"is_set": False, "masked": ""}


async def test_connection_tests_and_reindex_offline(client: httpx.AsyncClient, isolated_env: Path) -> None:
    for path in (
        "/api/settings/test/openai",
        "/api/settings/test/telegram",
        "/api/settings/test/email",
        "/api/settings/test/imap",
    ):
        res = await client.post(path)
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["mode"] == "fake"

    reindex = await client.post("/api/settings/brain/reindex")
    assert reindex.status_code == 200
    assert reindex.json()["ok"] is True


@pytest.mark.parametrize("path", ["/api/settings", "/api/demo/reset"])
async def test_local_controls_require_loopback_without_forwarding(client, path):
    call = client.get if path.endswith("settings") else client.post
    for headers in ({"Host": "finance.example.test"}, {"Origin": "https://outside.example.test"},
                    {"X-Forwarded-For": "192.0.2.1"}):
        assert (await call(path, headers=headers)).status_code == 404


async def test_send_connection_check_uses_mail_adapter(client, monkeypatch, mail_fake):
    monkeypatch.setattr(get_settings(), "mail_provider", "smtp")
    monkeypatch.setattr("backend.routes.settings.get_mail", lambda: mail_fake)
    response = await client.post("/api/settings/test/email", json={"send_test": True, "to_email": "owner@example.test"})
    assert response.json()["ok"] is True
    assert mail_fake.outbox[-1].subject == "let jer · Email connection test"
