"""Private owner text conversations using the same tools and confirmations as Ask Jer."""
from __future__ import annotations

import json

from openai import AsyncOpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.config import get_settings
from backend.core import clock
from backend.models import AuditEvent
from backend.services import voice
from backend.services.audit import commit_and_publish
from backend.tenancy import current_workspace
from finance_agents.grounding import ungrounded
from finance_agents.voice_cfo import CONTROL_TOOLS, READ_TOOLS, TOOLS, FakeVoiceCFO, ToolResult, VoiceCFO, instructions


TEXT_CONTROLS = {
    **dict.fromkeys(("yes", "yes, send it", "yes, log it", "ya", "boleh", "confirm"), "confirm_action"),
    **dict.fromkeys(("no", "not now", "cancel", "tak nak", "nanti"), "cancel_action"),
    **dict.fromkeys(("undo", "batal"), "undo_last_send"),
}


def confirmation_reply(result: ToolResult) -> str:
    card = result.card
    assert card is not None
    draft = card.get("draft") or {}
    parts = [card["title"], card.get("subtitle"), card.get("amount")]
    parts.extend(f"{line['label']}: {line['value']}" for line in card.get("lines", []))
    parts.extend([draft.get("to"), draft.get("subject"), draft.get("body"), card.get("note")])
    parts.append("Reply yes to confirm or no to cancel.")
    return "\n".join(str(part) for part in parts if part)


async def model_turn(session: AsyncSession, cfo: VoiceCFO, sid: str, history: list[dict[str, str]]) -> tuple[str, bool]:
    settings = get_settings()
    company, owner, today, names = await cfo._call_context(session, clock.now())
    prompt = instructions(company=company, owner=owner, today=today) + (
        "\nYou are Ask Jer in a private Telegram text chat. Use the owner's language. "
        "Look up business facts using tools. Ask for clarification when needed. "
        "For follow-ups, use the recent conversation. Available counterparty names: " + ", ".join(names)
    )
    messages = [{"role": "system", "content": prompt}, *history]
    functions = [{"type": "function", "function": {k: v for k, v in t.items() if k != "type"}}
                 for t in TOOLS if t["name"] not in CONTROL_TOOLS]
    last_reply = "Could you clarify which record or question you'd like me to look into?"
    evidence = [line["content"] for line in history if line["role"] == "assistant"]
    async with AsyncOpenAI(api_key=settings.openai_api_key, timeout=30, max_retries=1) as client:
        for _ in range(4):
            response = await client.chat.completions.create(
                model=settings.openai_model_default, messages=messages, tools=functions, parallel_tool_calls=False,
            )
            msg = response.choices[0].message
            if not msg.tool_calls:
                reply = msg.content or last_reply
                if ungrounded(reply, evidence) or voice.claims_completion(reply):
                    return last_reply, False
                return reply, False
            messages.append(msg.model_dump(exclude_none=True))
            for call in msg.tool_calls:
                name = call.function.name
                if name in CONTROL_TOOLS:
                    return "Reply yes, no or undo to make that decision.", False
                result = await cfo.call(session, sid, name, json.loads(call.function.arguments), call_id=call.id)
                if result.status == "confirm":
                    return confirmation_reply(result), False
                if name not in READ_TOOLS or result.status != "ok":
                    return result.say, result.status == "done"
                last_reply = result.say
                output = json.dumps(result.output(), default=str, ensure_ascii=False)
                evidence.append(output)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
    return last_reply, False


async def answer_message(factory: async_sessionmaker[AsyncSession], chat_id: str, message_id: str, text: str) -> tuple[str, bool]:
    cfo = VoiceCFO(channel="telegram")
    workspace = current_workspace()
    settings = get_settings()
    detail = AuditEvent.details_json
    async with factory() as guard, factory() as session:
        # Voice tools commit independently. Hold the chat lock through all those commits.
        await voice.lock(guard, f"telegram-chat:{workspace}:{chat_id}")
        starts = select(AuditEvent).where(
            AuditEvent.workspace_id == workspace, detail["kind"].astext == voice.SESSION,
            detail["provider"].astext == "telegram", detail["backend"]["chat_id"].astext == chat_id,
        ).order_by(AuditEvent.id.desc()).limit(1)
        start = await session.scalar(starts)
        if start is None or await voice.session_ended(session, start.details_json["session_id"]):
            sid = voice.new_session_id()
            await voice.start(session, sid=sid, provider="telegram", model=settings.openai_model_default,
                              voice=None, backend={"chat_id": chat_id})
        else:
            sid = start.details_json["session_id"]

        lines = select(AuditEvent).where(AuditEvent.workspace_id == workspace, detail["session_id"].astext == sid,
                                         detail["kind"].astext == voice.LINE).order_by(AuditEvent.id.desc())
        previous = await session.scalar(lines.where(detail["item_id"].astext == message_id).limit(1))
        if previous:
            if previous.details_json["role"] == "assistant":
                return previous.summary, False
            return "I already received that message. Check your recent activity before sending it again.", False

        recent = list(await session.scalars(lines.limit(16)))
        history = [{"role": e.details_json["role"], "content": e.summary} for e in reversed(recent)]
        history.append({"role": "user", "content": text})
        await voice.add_line(session, sid, role="user", text_=text, source="telegram", item_id=message_id)
        await commit_and_publish(session)
        control = TEXT_CONTROLS.get(text.casefold().strip(" .!"))
        changed = False
        if control:
            result = await cfo.call(session, sid, control)
            reply, changed = result.say, result.status == "done"
        elif settings.model_provider == "fake":
            plans = cfo.brain.plan(text, names=await cfo.known_names(session), pending=False)
            results = [await cfo.call(session, sid, name, args) for name, args in plans if name not in CONTROL_TOOLS]
            reply = "\n".join(confirmation_reply(r) if r.status == "confirm" else r.say for r in results) or FakeVoiceCFO.HELP
        else:
            reply, changed = await model_turn(session, cfo, sid, history)
        await voice.add_line(session, sid, role="assistant", text_=reply, source="telegram", item_id=message_id)
        await commit_and_publish(session)
        return reply, changed
