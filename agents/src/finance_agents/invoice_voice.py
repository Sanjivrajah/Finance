"""Invoice-only adapter for the finance.voice entry point."""
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.services import invoices as invoices_svc, voice as vsvc
from backend.services.audit import commit_and_publish
from finance_agents.voice_cfo import VoiceCFO


class InvoiceVoiceCFO(VoiceCFO):
    tool_names = ("create_and_send_invoice", "confirm_action", "cancel_action", "undo_last_send")

    async def known_names(self, session: AsyncSession) -> list[str]:
        customers = await invoices_svc.suggest_customers(session, workspace_id=self.workspace_id)
        return [customer["name"] for customer in customers]

    async def start_session(self, session: AsyncSession, *, now: datetime | None = None) -> dict[str, Any]:
        sid = vsvc.new_session_id()
        provider, model = "fake", "fake-voice-cfo"
        await vsvc.start(session, sid=sid, provider=provider, model=model, voice=None,
                         workspace_id=self.workspace_id)
        await commit_and_publish(session)
        return {"session_id": sid, "provider": provider, "model": model}

    async def _card(self, session, sid, cid, now, via):
        card = await super()._card(session, sid, cid, now, via)
        return card if card and card.action.get("type") == "send_invoice" else None

    async def _undoable_follow_ups(self, session, now):
        return []
