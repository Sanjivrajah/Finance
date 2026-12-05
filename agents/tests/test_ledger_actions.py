"""Offline tests for channel-agnostic agent ledger edit & adjustment wrappers."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.services import ledger_edit
from susunai_agents import ledger_actions


@pytest.mark.asyncio
async def test_propose_ledger_edit_resolves_record_code_and_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_session = AsyncMock()
    fake_session.execute = AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: 42))
    mock_request = AsyncMock(return_value=SimpleNamespace(id=99, action_type="edit_transaction"))
    monkeypatch.setattr(ledger_edit, "request_transaction_edit", mock_request)

    ap = await ledger_actions.propose_ledger_edit(
        fake_session,
        record_code="sa-0412",
        patch={"category": "Supplies"},
        reason="Owner requested on Telegram",
        via="telegram",
        actor="Telegram",
    )
    assert ap.id == 99
    mock_request.assert_awaited_once_with(
        fake_session,
        42,
        {"category": "Supplies"},
        actor="Telegram",
        via="telegram",
        reason="Owner requested on Telegram",
        workspace_id=1,
    )


@pytest.mark.asyncio
async def test_propose_ledger_adjustment_delegates_with_txn_id(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_session = AsyncMock()
    mock_request = AsyncMock(return_value=SimpleNamespace(id=101, action_type="post_adjustment"))
    monkeypatch.setattr(ledger_edit, "request_transaction_adjustment", mock_request)

    ap = await ledger_actions.propose_ledger_adjustment(
        fake_session,
        parent_txn_id=17,
        amount_sen=2500,
        direction="in",
        adj_date=date(2026, 12, 1),
        reason="Supplier credit note",
        via="email",
        actor="Chaser",
        reference_no="CN-12",
    )
    assert ap.id == 101
    mock_request.assert_awaited_once_with(
        fake_session,
        17,
        amount_sen=2500,
        direction="in",
        adj_date=date(2026, 12, 1),
        reason="Supplier credit note",
        actor="Chaser",
        via="email",
        document_id=None,
        reference_no="CN-12",
        description=None,
        workspace_id=1,
    )


@pytest.mark.asyncio
async def test_resolve_transaction_id_raises_404_when_missing() -> None:
    fake_session = AsyncMock()
    fake_session.execute = AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: None))
    with pytest.raises(ledger_edit.LedgerEditError) as exc_info:
        await ledger_actions.resolve_transaction_id(fake_session, record_code="SA-9999")
    assert exc_info.value.status_code == 404
