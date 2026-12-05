"""Pure unit tests for the offline Inbox AI email drafter (reply & compose)."""

from __future__ import annotations

from backend.config import Settings
from susunai_agents import mail_drafter


async def test_draft_reply_respects_instruction_and_language() -> None:
    s = Settings(model_provider="fake", _env_file=None)
    thread = {
        "peer_name": "Kedai Maju",
        "peer_contact_name": "Encik Ali",
        "peer_email": "ali@kedaimaju.my",
        "subject": "INV-1042 is overdue",
        "invoice_ref": "INV-1042",
        "amount_sen": 420_000,
        "classification": "promise_to_pay",
        "reply_defaults": {"to": "ali@kedaimaju.my", "subject": "Re: INV-1042 is overdue"},
        "messages": [{"direction": "in", "body_text": "We will pay by Friday."}],
    }
    auto = await mail_drafter.draft_reply(thread=thread, settings=s)
    assert auto.to == "ali@kedaimaju.my" and auto.subject == "Re: INV-1042 is overdue"
    assert "INV-1042" in auto.body and "RM 4,200.00" in auto.body and "Terima kasih" in auto.body

    with_instr = await mail_drafter.draft_reply(
        thread=thread,
        instruction="Sila buat bayaran ke akaun Maybank kami sebelum Isnin",
        settings=s,
    )
    assert "Salam Encik Ali" in with_instr.body and "Maybank 5123 4567 8901" in with_instr.body


async def test_draft_new_handles_reminder_dispute_and_bm_prompts() -> None:
    s = Settings(model_provider="fake", _env_file=None)
    rem = await mail_drafter.draft_new(
        to="ali@kedaimaju.my",
        prompt="Ask for a payment update on INV-1042",
        context={"name": "Kedai Maju", "contact_name": "Encik Ali", "invoice_ref": "INV-1042", "amount_sen": 420_000},
        settings=s,
    )
    assert "INV-1042" in rem.subject and "RM 4,200.00" in rem.body and "Maybank 5123 4567 8901" in rem.body

    cn = await mail_drafter.draft_new(
        to="billing@ayamsegar.my",
        recipient_name="Ayam Segar team",
        prompt="Request a credit note for INV-552 overcharge",
        settings=s,
    )
    assert "Credit note" in cn.subject and "INV-552" in cn.body

    bm = await mail_drafter.draft_new(
        to="rahman@restoranselera.my",
        recipient_name="Encik Rahman",
        prompt="Terima kasih atas bayaran invois minggu ini",
        settings=s,
    )
    assert "Salam Encik Rahman" in bm.body and "Terima kasih" in bm.body
