"""Finance Inbox domain service: threaded email view, direct/AI-assisted send with Policy Gate + 8s Undo, and dispatch.

Unifies:
* Real sent & received rows in ``email_messages`` (SMTP / Resend / IMAP / fake outbox / inbound intake).
* Historical seeded email entries on ``FollowUp.conversation_json`` (deduped by ``message_id``) so the Inbox is
  immediately useful on first boot without altering the seeded ``email_messages`` table.
* Pending AI reply/reminder drafts (``Approval`` rows) and standalone composed emails (``action_type="send_email"``).

Every outbound email — whether AI-drafted or typed manually — still passes through Policy Gate Rule #4 (Amber),
waits out the 8-second Undo window, writes to ``audit_events``, and publishes live SSE events.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.channels import duitnow_qr, mail
from backend.config import get_settings
from backend.core import clock
from backend.core.policy import PolicyFacts, evaluate_policy
from backend.models import Approval, Document, EmailMessage, FollowUp, Transaction
from backend.services import chaser as chaser_svc
from backend.services import followups_view, policy_store
from backend.services.audit import commit_and_publish, queue_event, record_step

INBOX_TABS = ("all", "inbox", "sent", "needs_ok")
STANDALONE_ACTION = "send_email"


class InboxError(ValueError):
    """Invalid inbox request (mapped to HTTP 400/404/409 by the mail routes)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _aware(at: datetime | None) -> datetime | None:
    if at is None:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _split_conv_email(text: str, fallback_subject: str) -> tuple[str, str]:
    """Seeded outbound conversation entries store ``'Subject\\n\\nBody'``."""
    raw = (text or "").strip()
    if "\n\n" in raw:
        first, rest = raw.split("\n\n", 1)
        if len(first) <= 180 and "\n" not in first:
            return first.strip(), rest.strip()
    return fallback_subject, raw


def _snippet(text: str | None, limit: int = 130) -> str:
    flat = " ".join((text or "").split())
    return f"{flat[: limit - 1]}…" if len(flat) > limit else flat


def _render_preview_html(
    *,
    company_name: str,
    subject: str,
    body: str,
    redirected: bool,
    original_to: str | None,
    invoice_ref: str | None = None,
    amount_sen: int | None = None,
    due_date: Any | None = None,
    is_ar: bool = False,
) -> str:
    """Render branded HTML preview for the in-app sandboxed iframe (inlines DuitNow QR as a data URI for AR)."""
    due_label = f"{due_date.day} {due_date:%b %Y}" if due_date and is_ar else None
    qr_placeholder = "duitnow-qr" if is_ar else None
    rendered = mail.render_email_html(
        company_name=company_name,
        subject=subject,
        body=body,
        redirected=redirected,
        original_to=original_to,
        invoice_ref=invoice_ref,
        amount_rm=chaser_svc.rm(amount_sen) if amount_sen else None,
        due_date_label=due_label,
        show_bank_details=is_ar,
        qr_cid=qr_placeholder,
    )
    if is_ar:
        png = duitnow_qr.generate_duitnow_qr_png(
            merchant_name=company_name,
            amount_sen=amount_sen or 0,
            invoice_ref=invoice_ref,
            scale=4,
            border=3,
        )
        b64 = base64.b64encode(png).decode("ascii")
        rendered = rendered.replace('src="cid:duitnow-qr"', f'src="data:image/png;base64,{b64}"')
    return rendered


# --------------------------------------------------------------------------------------
# thread assembly (read side)
# --------------------------------------------------------------------------------------


async def _load_workspace_data(
    session: AsyncSession, workspace_id: int
) -> tuple[str, list[FollowUp], list[EmailMessage], list[Approval], dict[int, Transaction], dict[int, Document]]:
    company = await chaser_svc._company(session, workspace_id)
    fus = list(
        (
            await session.execute(
                select(FollowUp)
                .where(FollowUp.workspace_id == workspace_id, FollowUp.channel == "email")
                .order_by(FollowUp.updated_at.desc(), FollowUp.id.desc())
            )
        ).scalars()
    )
    emails = list(
        (
            await session.execute(
                select(EmailMessage)
                .where(EmailMessage.workspace_id == workspace_id)
                .order_by(EmailMessage.created_at.asc(), EmailMessage.id.asc())
            )
        ).scalars()
    )
    approvals = list(
        (
            await session.execute(
                select(Approval)
                .where(
                    Approval.workspace_id == workspace_id,
                    Approval.action_type.in_((*chaser_svc.MESSAGE_ACTIONS, STANDALONE_ACTION)),
                )
                .order_by(Approval.id.desc())
            )
        ).scalars()
    )
    txn_ids = {f.transaction_id for f in fus if f.transaction_id}
    txns: dict[int, Transaction] = {}
    if txn_ids:
        txns = {t.id: t for t in (await session.execute(select(Transaction).where(Transaction.id.in_(txn_ids)))).scalars()}
    doc_ids = {t.document_id for t in txns.values() if t.document_id} | {e.document_id for e in emails if e.document_id}
    docs: dict[int, Document] = {}
    if doc_ids:
        docs = {d.id: d for d in (await session.execute(select(Document).where(Document.id.in_(doc_ids)))).scalars()}
    return company, fus, emails, approvals, txns, docs


def _email_row_to_msg(
    row: EmailMessage,
    *,
    company: str,
    docs: dict[int, Document],
    fu: FollowUp | None = None,
    include_html: bool = False,
) -> dict[str, Any]:
    meta = dict(row.meta_json or {})
    is_out = row.direction == "out"
    from_name = company if is_out else (str(meta.get("from_name") or "").strip() or (fu.recipient_name if fu else None) or row.from_addr)
    atts: list[dict[str, Any]] = []
    raw_atts = meta.get("attachments") or []
    doc = docs.get(row.document_id) if row.document_id else None
    for idx, att in enumerate(raw_atts):
        if not isinstance(att, dict):
            continue
        url = f"/api/documents/{doc.id}/file" if (idx == 0 and doc and doc.file_path) else None
        atts.append(
            {
                "filename": att.get("filename") or "attachment",
                "media_type": att.get("media_type") or "application/octet-stream",
                "size": att.get("size") or 0,
                "url": url,
            }
        )
    if not atts and doc is not None and doc.file_path:
        atts.append(
            {
                "filename": doc.filename or "document.pdf",
                "media_type": doc.media_type or "application/pdf",
                "size": 0,
                "url": f"/api/documents/{doc.id}/file",
            }
        )
    captured = [str(c) for c in (meta.get("captured_records") or []) if c]
    redirected = bool(meta.get("redirected") or row.original_to_addr)
    html_preview = None
    if include_html and is_out:
        html_preview = _render_preview_html(
            company_name=company,
            subject=row.subject or "",
            body=row.body_text or "",
            redirected=redirected,
            original_to=row.original_to_addr,
            invoice_ref=fu.invoice_ref if fu else None,
            amount_sen=fu.amount_sen if fu else None,
            due_date=fu.due_date if fu else None,
            is_ar=bool(fu and fu.tab == "ar_overdue"),
        )
    return {
        "id": f"em-{row.id}",
        "message_id": row.message_id,
        "direction": row.direction,
        "from_name": from_name,
        "from_addr": row.from_addr,
        "to_addr": row.to_addr,
        "original_to_addr": row.original_to_addr,
        "redirected": redirected,
        "subject": row.subject or "(no subject)",
        "body_text": row.body_text or "",
        "html_preview": html_preview,
        "at": row.created_at.isoformat() if row.created_at else None,
        "status": row.status,
        "classification": row.classification,
        "attachments": atts,
        "captured_records": captured,
        "meta": meta.get("summary") or (f"Redirected from {row.original_to_addr}" if redirected else None),
    }


def _conv_entry_to_msg(
    entry: dict[str, Any],
    idx: int,
    *,
    fu: FollowUp,
    company: str,
    our_addr: str,
    doc: Document | None,
    include_html: bool = False,
) -> dict[str, Any]:
    is_out = entry.get("direction") == "out"
    fallback_subj = (
        f"Invoice {fu.invoice_ref or fu.counterparty_name}"
        if entry.get("kind") == "invoice"
        else f"Re: {fu.invoice_ref or fu.counterparty_name}"
    )
    if is_out:
        subject, body = _split_conv_email(str(entry.get("text") or ""), fallback_subj)
        sender = followups_view.conversation_sender(entry)
        from_name = company if sender == "let jer" else sender or company
        from_addr = our_addr
        to_addr = str(entry.get("to") or fu.recipient_contact or "")
    else:
        subject = f"Re: {fu.invoice_ref or fu.counterparty_name}"
        body = str(entry.get("text") or "")
        from_name = str(entry.get("who") or fu.recipient_name or fu.counterparty_name)
        from_addr = str(fu.recipient_contact or "")
        to_addr = our_addr
    atts: list[dict[str, Any]] = []
    if is_out and fu.tab == "ar_overdue":
        if doc is not None and doc.file_path:
            atts.append(
                {
                    "filename": doc.filename or f"{fu.invoice_ref or 'Invoice'}.pdf",
                    "media_type": doc.media_type or "application/pdf",
                    "size": 0,
                    "url": f"/api/documents/{doc.id}/file",
                }
            )
        atts.append({"filename": duitnow_qr.qr_filename(fu.invoice_ref), "media_type": "image/png", "size": 0, "url": None})
    rec = entry.get("record_code")
    html_preview = None
    if include_html and is_out:
        html_preview = _render_preview_html(
            company_name=company,
            subject=subject,
            body=body,
            redirected=bool(entry.get("original_to")),
            original_to=entry.get("original_to"),
            invoice_ref=fu.invoice_ref,
            amount_sen=fu.amount_sen,
            due_date=fu.due_date,
            is_ar=(fu.tab == "ar_overdue"),
        )
    return {
        "id": f"conv-{fu.id}-{idx}",
        "message_id": entry.get("message_id"),
        "direction": "out" if is_out else "in",
        "from_name": from_name,
        "from_addr": from_addr,
        "to_addr": to_addr,
        "original_to_addr": entry.get("original_to"),
        "redirected": bool(entry.get("original_to")),
        "subject": subject,
        "body_text": body,
        "html_preview": html_preview,
        "at": entry.get("at"),
        "status": entry.get("status") or ("recorded" if is_out else "received"),
        "classification": entry.get("kind") if not is_out else None,
        "attachments": atts,
        "captured_records": [str(rec)] if rec else [],
        "meta": entry.get("meta"),
    }


def _build_fu_thread(
    fu: FollowUp,
    *,
    company: str,
    our_addr: str,
    fu_emails: list[EmailMessage],
    fu_approvals: list[Approval],
    txn: Transaction | None,
    docs: dict[int, Document],
    now: datetime,
    include_html: bool = False,
) -> dict[str, Any] | None:
    doc = docs.get(txn.document_id) if txn and txn.document_id else None
    real_mids = {e.message_id for e in fu_emails if e.message_id}
    msgs: list[dict[str, Any]] = []

    for idx, entry in enumerate(fu.conversation_json or []):
        if entry.get("channel") != "email" or entry.get("direction") not in ("in", "out"):
            continue
        mid = entry.get("message_id")
        if mid and mid in real_mids:
            continue
        # If an inbound email row already exists around the same timestamp, prefer the real EmailMessage row
        if entry.get("direction") == "in" and fu_emails:
            entry_dt = _parse_iso(entry.get("at"))
            if entry_dt and any(
                e.direction == "in" and e.created_at and abs((_aware(e.created_at) - entry_dt).total_seconds()) < 10  # type: ignore[operator]
                for e in fu_emails
            ):
                continue
        msgs.append(_conv_entry_to_msg(entry, idx, fu=fu, company=company, our_addr=our_addr, doc=doc, include_html=include_html))

    for row in fu_emails:
        msgs.append(_email_row_to_msg(row, company=company, docs=docs, fu=fu, include_html=include_html))

    msgs.sort(key=lambda m: m.get("at") or "")

    pending = next((a for a in fu_approvals if a.action_type in chaser_svc.MESSAGE_ACTIONS and a.status in ("pending", "blocked")), None)
    scheduled = next(
        (
            a
            for a in fu_approvals
            if a.status == "approved" and (a.payload_json or {}).get("send_state") == "scheduled"
        ),
        None,
    )
    failed = next(
        (
            a
            for a in fu_approvals
            if a.status == "approved" and (a.payload_json or {}).get("send_state") == "failed"
        ),
        None,
    )
    active_ap = pending or scheduled or failed
    draft_dict = dict((active_ap.payload_json or {}).get("draft") or {}) if active_ap else (dict(fu.draft_json) if fu.draft_json else None)

    if not msgs and not draft_dict:
        return None

    undo_ms = 0
    send_after_dt = None
    if scheduled is not None:
        send_after_dt = _parse_iso((scheduled.payload_json or {}).get("send_after")) or _aware(fu.send_after)
        if send_after_dt is not None:
            undo_ms = max(int((send_after_dt - now).total_seconds() * 1000), 0)

    has_pending = pending is not None or (fu.tab == "supplier_dispute" and fu.status in chaser_svc.OPEN_STATUSES and bool(fu.draft_json))
    latest_msg = msgs[-1] if msgs else None
    latest_in = next((m for m in reversed(msgs) if m["direction"] == "in"), None)
    subject = (
        (draft_dict or {}).get("subject")
        if (draft_dict and (not latest_msg or has_pending))
        else (latest_msg["subject"] if latest_msg else f"{fu.invoice_ref or fu.counterparty_name}")
    ) or f"{fu.invoice_ref or fu.counterparty_name}"
    snippet = _snippet((draft_dict or {}).get("body") if (has_pending and draft_dict) else (latest_msg["body_text"] if latest_msg else ""))
    last_at = (
        max(
            [t for t in [latest_msg["at"] if latest_msg else None, active_ap.created_at.isoformat() if active_ap and active_ap.created_at else None] if t]
            or [fu.updated_at.isoformat() if fu.updated_at else ""]
        )
        or None
    )
    captured = list(dict.fromkeys(c for m in msgs for c in m.get("captured_records") or []))
    rfc_ids = [e.message_id for e in fu_emails if e.message_id and e.message_id.startswith("<") and e.message_id.endswith(">")]
    reply_subj = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    reply_to = (latest_in["from_addr"] if latest_in and latest_in.get("from_addr") else None) or fu.recipient_contact or ""

    draft_attachments: list[dict[str, Any]] = []
    if fu.tab == "ar_overdue":
        if doc is not None and doc.file_path:
            draft_attachments.append({"label": f"{fu.invoice_ref or 'Invoice'}.pdf", "kind": "document", "url": f"/api/documents/{doc.id}/file"})
        draft_attachments.append({"label": "DuitNow QR", "kind": "qr", "url": None})

    return {
        "id": f"fu-{fu.id}",
        "kind": "follow_up",
        "follow_up_id": fu.id,
        "follow_up_tab": fu.tab,
        "follow_up_status": fu.status,
        "record_code": txn.record_code if txn else None,
        "transaction_id": txn.id if txn else None,
        "invoice_ref": fu.invoice_ref,
        "amount_sen": fu.amount_sen,
        "peer_name": fu.counterparty_name,
        "peer_contact_name": fu.recipient_name,
        "peer_email": reply_to,
        "subject": subject,
        "snippet": snippet,
        "last_at": last_at,
        "message_count": len(msgs),
        "has_inbound": any(m["direction"] == "in" for m in msgs),
        "has_outbound": any(m["direction"] == "out" for m in msgs),
        "classification": latest_in.get("classification") if latest_in else (latest_msg.get("status") if latest_msg else "draft"),
        "has_pending_draft": has_pending,
        "pending_approval_id": pending.id if pending else None,
        "scheduled_approval_id": scheduled.id if scheduled else None,
        "scheduled_kind": "mail" if (scheduled and scheduled.action_type == STANDALONE_ACTION) else "follow_up",
        "undo_ms_left": undo_ms,
        "captured_records": captured,
        "inbound_highlight": followups_view._inbound_proof_highlight(fu),
        "channel_note": followups_view._email_channel_note(fu, draft_dict),
        "messages": msgs,
        "pending_draft": (
            {
                "approval_id": active_ap.id if active_ap else None,
                "action_type": active_ap.action_type if active_ap else "request_credit_note",
                "status": active_ap.status if active_ap else "pending",
                "tier": active_ap.tier if active_ap else "amber",
                "to": draft_dict.get("to") or reply_to,
                "subject": draft_dict.get("subject") or reply_subj,
                "body": draft_dict.get("body") or "",
                "rationale": active_ap.rationale if active_ap else None,
                "drafted_by": (active_ap.payload_json or {}).get("drafted_by") if active_ap else "template",
                "editable": fu.status in chaser_svc.OPEN_STATUSES and scheduled is None and failed is None and has_pending,
                "send_state": (active_ap.payload_json or {}).get("send_state") if active_ap else None,
                "undo_ms_left": undo_ms,
                "attachments": draft_attachments,
            }
            if draft_dict and (has_pending or scheduled is not None or failed is not None)
            else None
        ),
        "reply_defaults": {
            "to": reply_to,
            "subject": reply_subj,
            "in_reply_to": rfc_ids[-1] if rfc_ids else None,
            "references": " ".join(rfc_ids[-10:]) if rfc_ids else None,
        },
        "actions": {
            "can_mark_paid": fu.status in chaser_svc.OPEN_STATUSES and fu.tab != "missing_receipt",
            "mark_paid_label": "Mark as paid" if fu.tab == "ar_overdue" else "Credit note received",
            "can_open_follow_up": True,
            "can_undo": undo_ms > 0,
            "undo_id": (scheduled.id if (scheduled and scheduled.action_type == STANDALONE_ACTION) else fu.id) if undo_ms > 0 else None,
            "undo_kind": "mail" if (scheduled and scheduled.action_type == STANDALONE_ACTION) else "follow_up",
        },
    }


def _group_standalone_emails(emails: list[EmailMessage]) -> list[list[EmailMessage]]:
    """Group non-follow-up emails into threads via ``in_reply_to`` / ``references``."""
    by_mid: dict[str, int] = {}
    groups: list[list[EmailMessage]] = []
    for row in emails:
        refs = [row.in_reply_to] if row.in_reply_to else []
        if row.references:
            refs.extend(row.references.split())
        target_idx = next((by_mid[r] for r in refs if r in by_mid), None)
        if target_idx is None:
            target_idx = len(groups)
            groups.append([row])
        else:
            groups[target_idx].append(row)
        if row.message_id:
            by_mid[row.message_id] = target_idx
    return groups


def _build_standalone_thread(
    group: list[EmailMessage],
    *,
    company: str,
    our_addr: str,
    scheduled_by_ref: dict[str, Approval],
    docs: dict[int, Document],
    now: datetime,
    include_html: bool = False,
) -> dict[str, Any]:
    root = group[0]
    msgs = [_email_row_to_msg(r, company=company, docs=docs, include_html=include_html) for r in group]
    msgs.sort(key=lambda m: m.get("at") or "")
    latest = msgs[-1]
    latest_in = next((m for m in reversed(msgs) if m["direction"] == "in"), None)
    inv_meta = next((dict(r.meta_json or {}) for r in group if (r.meta_json or {}).get("invoice_number")), {})
    peer_email = (
        latest_in["from_addr"]
        if latest_in
        else (group[-1].original_to_addr or group[-1].to_addr or group[-1].from_addr)
    )
    peer_name = (
        latest_in["from_name"]
        if latest_in
        else (
            str(inv_meta.get("customer_name") or "").strip()
            or (peer_email.split("@", 1)[0].replace(".", " ").title() if "@" in peer_email else peer_email)
        )
    )
    rfc_ids = [r.message_id for r in group if r.message_id and r.message_id.startswith("<") and r.message_id.endswith(">")]
    sched = next((scheduled_by_ref[mid] for mid in reversed(rfc_ids) if mid in scheduled_by_ref), None)
    undo_ms = 0
    if sched is not None:
        sa = _parse_iso((sched.payload_json or {}).get("send_after"))
        if sa is not None:
            undo_ms = max(int((sa - now).total_seconds() * 1000), 0)
    subj = latest["subject"] or "(no subject)"
    reply_subj = subj if subj.lower().startswith("re:") else f"Re: {subj}"
    captured = list(dict.fromkeys(c for m in msgs for c in m.get("captured_records") or []))
    return {
        "id": f"em-{root.id}",
        "kind": "email",
        "follow_up_id": None,
        "follow_up_tab": None,
        "follow_up_status": None,
        "record_code": captured[0] if captured else None,
        "transaction_id": None,
        "invoice_ref": inv_meta.get("invoice_number"),
        "amount_sen": inv_meta.get("amount_sen"),
        "peer_name": peer_name,
        "peer_contact_name": peer_name,
        "peer_email": peer_email,
        "subject": subj,
        "snippet": _snippet(latest["body_text"]),
        "last_at": latest["at"],
        "message_count": len(msgs),
        "has_inbound": any(m["direction"] == "in" for m in msgs),
        "has_outbound": any(m["direction"] == "out" for m in msgs),
        "classification": latest_in.get("classification") if latest_in else latest.get("status"),
        "has_pending_draft": False,
        "pending_approval_id": None,
        "scheduled_approval_id": sched.id if sched else None,
        "scheduled_kind": "mail",
        "undo_ms_left": undo_ms,
        "captured_records": captured,
        "inbound_highlight": None,
        "channel_note": _generic_email_note(peer_email),
        "messages": msgs,
        "pending_draft": (
            {
                "approval_id": sched.id,
                "action_type": STANDALONE_ACTION,
                "status": sched.status,
                "tier": sched.tier,
                "to": (sched.payload_json or {}).get("draft", {}).get("to") or peer_email,
                "subject": (sched.payload_json or {}).get("draft", {}).get("subject") or reply_subj,
                "body": (sched.payload_json or {}).get("draft", {}).get("body") or "",
                "rationale": sched.rationale,
                "drafted_by": (sched.payload_json or {}).get("drafted_by") or "human",
                "editable": False,
                "send_state": (sched.payload_json or {}).get("send_state"),
                "undo_ms_left": undo_ms,
                "attachments": [],
            }
            if sched is not None and undo_ms > 0
            else None
        ),
        "reply_defaults": {
            "to": peer_email,
            "subject": reply_subj,
            "in_reply_to": rfc_ids[-1] if rfc_ids else None,
            "references": " ".join(rfc_ids[-10:]) if rfc_ids else None,
        },
        "actions": {
            "can_mark_paid": False,
            "mark_paid_label": None,
            "can_open_follow_up": False,
            "can_undo": undo_ms > 0,
            "undo_id": sched.id if (sched and undo_ms > 0) else None,
            "undo_kind": "mail",
        },
    }


def _build_scheduled_only_thread(ap: Approval, *, company: str, now: datetime) -> dict[str, Any]:
    payload = dict(ap.payload_json or {})
    draft = dict(payload.get("draft") or {})
    to_addr = str(draft.get("to") or "")
    subj = str(draft.get("subject") or "(no subject)")
    body = str(draft.get("body") or "")
    sa = _parse_iso(payload.get("send_after"))
    undo_ms = max(int((sa - now).total_seconds() * 1000), 0) if sa else 0
    peer_name = to_addr.split("@", 1)[0].replace(".", " ").title() if "@" in to_addr else to_addr
    return {
        "id": f"ap-{ap.id}",
        "kind": "email",
        "follow_up_id": None,
        "follow_up_tab": None,
        "follow_up_status": None,
        "record_code": None,
        "transaction_id": None,
        "invoice_ref": None,
        "amount_sen": None,
        "peer_name": peer_name or to_addr,
        "peer_contact_name": peer_name,
        "peer_email": to_addr,
        "subject": subj,
        "snippet": _snippet(body),
        "last_at": ap.created_at.isoformat() if ap.created_at else now.isoformat(),
        "message_count": 0,
        "has_inbound": False,
        "has_outbound": True,
        "classification": payload.get("send_state") or "scheduled",
        "has_pending_draft": False,
        "pending_approval_id": None,
        "scheduled_approval_id": ap.id,
        "scheduled_kind": "mail",
        "undo_ms_left": undo_ms,
        "captured_records": [],
        "inbound_highlight": None,
        "channel_note": _generic_email_note(to_addr),
        "messages": [],
        "pending_draft": {
            "approval_id": ap.id,
            "action_type": STANDALONE_ACTION,
            "status": ap.status,
            "tier": ap.tier,
            "to": to_addr,
            "subject": subj,
            "body": body,
            "rationale": ap.rationale,
            "drafted_by": payload.get("drafted_by") or "human",
            "editable": False,
            "send_state": payload.get("send_state"),
            "undo_ms_left": undo_ms,
            "attachments": [],
        },
        "reply_defaults": {"to": to_addr, "subject": f"Re: {subj}" if not subj.lower().startswith("re:") else subj, "in_reply_to": None, "references": None},
        "actions": {
            "can_mark_paid": False,
            "mark_paid_label": None,
            "can_open_follow_up": False,
            "can_undo": undo_ms > 0,
            "undo_id": ap.id if undo_ms > 0 else None,
            "undo_kind": "mail",
        },
    }


def _generic_email_note(target: str) -> str:
    client = mail.get_mail()
    if client.name == "fake":
        return "Email is in fake mode — approved emails are recorded in the outbox and Audit trail."
    if client.name == "disabled":
        return f"Email isn't ready yet: {getattr(client, 'reason', 'check backend/.env')}"
    provider = "SMTP" if client.name == "smtp" else "Resend"
    delivered, redirected = mail.resolve_recipient(target)
    if redirected:
        return f"Sent via {provider} ({mail.default_from_addr()}). Demo redirect active: {target} → {delivered}."
    return f"Sent via {provider} from {mail.default_from_addr()}."


def _summary_item(thread: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in thread.items() if k not in ("messages", "pending_draft", "reply_defaults")}


async def _assemble_all(
    session: AsyncSession,
    *,
    now: datetime,
    workspace_id: int,
    target_id: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    company, fus, emails, approvals, txns, docs = await _load_workspace_data(session, workspace_id)
    our_addr = mail.extract_email_addr(mail.default_from_addr()) or "finance@kopico.my"

    emails_by_fu: dict[int, list[EmailMessage]] = {}
    standalone_emails: list[EmailMessage] = []
    for row in emails:
        if row.status == "undone":
            continue
        if row.follow_up_id is not None:
            emails_by_fu.setdefault(row.follow_up_id, []).append(row)
        else:
            standalone_emails.append(row)

    approvals_by_fu: dict[int, list[Approval]] = {}
    standalone_scheduled: list[Approval] = []
    scheduled_by_ref: dict[str, Approval] = {}
    for ap in approvals:
        if ap.follow_up_id is not None:
            approvals_by_fu.setdefault(ap.follow_up_id, []).append(ap)
        elif ap.action_type == STANDALONE_ACTION and ap.status == "approved" and (ap.payload_json or {}).get("send_state") in ("scheduled", "sending", "failed"):
            in_reply_to = (ap.payload_json or {}).get("in_reply_to")
            if in_reply_to:
                scheduled_by_ref[str(in_reply_to)] = ap
            else:
                standalone_scheduled.append(ap)

    threads: list[dict[str, Any]] = []
    contacts: list[dict[str, Any]] = []
    seen_contacts: set[str] = set()

    for fu in fus:
        if fu.recipient_contact and mail.extract_email_addr(fu.recipient_contact) not in seen_contacts:
            seen_contacts.add(mail.extract_email_addr(fu.recipient_contact))
            contacts.append(
                {
                    "name": fu.counterparty_name,
                    "contact_name": fu.recipient_name,
                    "email": fu.recipient_contact,
                    "follow_up_id": fu.id,
                    "invoice_ref": fu.invoice_ref,
                    "amount_sen": fu.amount_sen,
                }
            )
        tid = f"fu-{fu.id}"
        if target_id and target_id != tid:
            continue
        t = _build_fu_thread(
            fu,
            company=company,
            our_addr=our_addr,
            fu_emails=emails_by_fu.get(fu.id, []),
            fu_approvals=approvals_by_fu.get(fu.id, []),
            txn=txns.get(fu.transaction_id) if fu.transaction_id else None,
            docs=docs,
            now=now,
            include_html=(target_id == tid),
        )
        if t is not None:
            threads.append(t)

    for group in _group_standalone_emails(standalone_emails):
        tid = f"em-{group[0].id}"
        first_in = next((r for r in group if r.direction == "in"), None)
        if first_in and mail.extract_email_addr(first_in.from_addr) not in seen_contacts:
            seen_contacts.add(mail.extract_email_addr(first_in.from_addr))
            contacts.append(
                {
                    "name": (first_in.meta_json or {}).get("from_name") or first_in.from_addr,
                    "contact_name": (first_in.meta_json or {}).get("from_name"),
                    "email": first_in.from_addr,
                    "follow_up_id": None,
                    "invoice_ref": None,
                    "amount_sen": None,
                }
            )
        if target_id and target_id != tid:
            continue
        threads.append(
            _build_standalone_thread(
                group,
                company=company,
                our_addr=our_addr,
                scheduled_by_ref=scheduled_by_ref,
                docs=docs,
                now=now,
                include_html=(target_id == tid),
            )
        )

    for ap in standalone_scheduled:
        tid = f"ap-{ap.id}"
        if target_id and target_id != tid:
            continue
        threads.append(_build_scheduled_only_thread(ap, company=company, now=now))

    threads.sort(key=lambda t: (t.get("last_at") or "", t["id"]), reverse=True)
    return threads, contacts


async def list_threads(
    session: AsyncSession,
    *,
    tab: str = "all",
    q: str | None = None,
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    all_threads, contacts = await _assemble_all(session, now=now, workspace_id=workspace_id)
    counts = {
        "all": len(all_threads),
        "inbox": sum(1 for t in all_threads if t["has_inbound"]),
        "sent": sum(1 for t in all_threads if t["has_outbound"]),
        "needs_ok": sum(1 for t in all_threads if t["has_pending_draft"]),
    }
    filtered = all_threads
    if tab == "inbox":
        filtered = [t for t in filtered if t["has_inbound"]]
    elif tab == "sent":
        filtered = [t for t in filtered if t["has_outbound"]]
    elif tab == "needs_ok":
        filtered = [t for t in filtered if t["has_pending_draft"]]

    query = (q or "").strip().lower()
    if query:
        filtered = [
            t
            for t in filtered
            if query
            in " ".join(
                str(x or "")
                for x in (
                    t["peer_name"],
                    t["peer_email"],
                    t["subject"],
                    t["snippet"],
                    t["invoice_ref"],
                    t["record_code"],
                    " ".join(t["captured_records"]),
                )
            ).lower()
        ]
    return {
        "tab": tab,
        "counts": counts,
        "threads": [_summary_item(t) for t in filtered],
        "contacts": contacts[:20],
        "server_now": now.isoformat(),
    }


async def get_thread(
    session: AsyncSession,
    thread_id: str,
    *,
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    threads, _ = await _assemble_all(session, now=now, workspace_id=workspace_id, target_id=thread_id)
    if not threads:
        raise InboxError("Email thread not found", 404)
    return threads[0]


# --------------------------------------------------------------------------------------
# send / undo / dispatch (Policy Gate Rule #4 Amber + 8s Undo + Audit Trail)
# --------------------------------------------------------------------------------------


async def schedule_email(
    session: AsyncSession,
    *,
    to: str,
    subject: str,
    body: str,
    follow_up_id: int | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
    drafted_by: str = "human",
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    """Queue a direct or AI-drafted inbox email through Policy Gate Rule #4 (Amber) + 8s Undo."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    clean_to = to.strip()
    bare = mail.extract_email_addr(clean_to)
    if not bare or "@" not in bare or "." not in bare.rsplit("@", 1)[1]:
        raise InboxError("Please enter a valid recipient email address.", 400)
    clean_subject = subject.strip()[:250]
    clean_body = body.strip()[:6000]
    if not clean_subject:
        raise InboxError("Subject cannot be empty.", 400)
    if len(clean_body) < 2:
        raise InboxError("Message body cannot be empty.", 400)

    fu: FollowUp | None = None
    txn: Transaction | None = None
    if follow_up_id is not None:
        fu = await session.get(FollowUp, follow_up_id)
        if fu is None or fu.workspace_id != workspace_id:
            raise InboxError("Linked follow-up not found.", 404)
        txn = await chaser_svc.txn_of(session, fu)

    # Policy Gate Rule #4: Talking to outsiders (always Amber)
    specs = await policy_store.load_rule_specs(session, workspace_id)
    facts = PolicyFacts(
        amount_sen=fu.amount_sen if fu else 0,
        confidence=1.0,
        is_external_message=True,
    )
    decision = evaluate_policy(facts, rules=specs)
    owner = await chaser_svc._owner(session, workspace_id)
    send_after = now + timedelta(seconds=chaser_svc.undo_seconds())
    delivered_to, redirected = mail.resolve_recipient(clean_to)

    draft = {"channel": "email", "to": clean_to, "subject": clean_subject, "body": clean_body}
    approval = Approval(
        workspace_id=workspace_id,
        transaction_id=txn.id if txn else None,
        follow_up_id=fu.id if fu else None,
        agent_name="Email" if drafted_by == "human" else "Chaser",
        tier="amber",
        status="approved",
        title=f"Email to {fu.counterparty_name if fu else clean_to}"[:200],
        subtitle=clean_subject[:300],
        rationale=(
            f"Sent by {owner} from the Finance Inbox ({'AI-assisted draft' if drafted_by != 'human' else 'written directly'}). "
            f"Goes out in {chaser_svc.undo_seconds()}s unless undone."
        ),
        action_type=STANDALONE_ACTION,
        payload_json={
            "facts": facts.to_dict(),
            "rule_key": decision.rule_key,
            "amount_sen": fu.amount_sen if fu else 0,
            "draft": draft,
            "channel": "email",
            "drafted_by": drafted_by,
            "follow_up_id": fu.id if fu else None,
            "in_reply_to": in_reply_to,
            "references": references,
            "send_state": "scheduled",
            "send_after": send_after.isoformat(),
            "decided_via": "ui",
        },
        confidence=1.0,
        matched_rule_id=decision.rule_id,
        decided_by=owner,
        decided_via="ui",
        decided_at=now,
    )
    session.add(approval)
    await session.flush()

    common = {
        "record_code": txn.record_code if txn else None,
        "transaction_id": txn.id if txn else None,
        "workspace_id": workspace_id,
    }
    await record_step(
        session,
        actor_type="policy",
        actor_name="Your rules",
        step_title="Checked outbound email rule",
        summary=f"Rule #{decision.order_index or 4} {decision.rule_name}: outbound email confirmed by {owner} with {chaser_svc.undo_seconds()}s undo.",
        details={"rule_key": decision.rule_key, "approval_id": approval.id, "facts": facts.to_dict()},
        tier="amber",
        **common,
    )
    await record_step(
        session,
        actor_type="human",
        actor_name=owner,
        step_title=f"Approved email to {clean_to}",
        summary=f"“{clean_subject}” — goes out in {chaser_svc.undo_seconds()} seconds unless you undo it.",
        details={"approval_id": approval.id, "to": clean_to, "drafted_by": drafted_by, "follow_up_id": fu.id if fu else None},
        tier="green",
        **common,
    )
    queue_event(
        session,
        "mail.scheduled",
        agent=owner,
        summary=f"Email to {clean_to} · goes out in {chaser_svc.undo_seconds()}s unless you undo",
        tier="green",
        data={"approval_id": approval.id, "to": clean_to, "subject": clean_subject, "follow_up_id": fu.id if fu else None},
    )
    await commit_and_publish(session)
    return {
        "approval_id": approval.id,
        "send_after": send_after.isoformat(),
        "undo_ms_left": chaser_svc.undo_seconds() * 1000,
        "to": clean_to,
        "delivered_to": delivered_to,
        "redirected": redirected,
        "subject": clean_subject,
        "thread_id": f"fu-{fu.id}" if fu else f"ap-{approval.id}",
    }


async def undo_email(
    session: AsyncSession,
    approval_id: int,
    *,
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    """Cancel a scheduled standalone Inbox email inside its 8-second Undo window."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    stmt = (
        select(Approval)
        .where(
            Approval.id == approval_id,
            Approval.workspace_id == workspace_id,
            Approval.action_type == STANDALONE_ACTION,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    approval = (await session.execute(stmt)).scalar_one_or_none()
    if approval is None:
        raise InboxError("Scheduled email not found.", 404)
    payload = dict(approval.payload_json or {})
    state = payload.get("send_state")
    send_after = _parse_iso(payload.get("send_after"))
    if state in ("sending", "sent", "recorded"):
        raise InboxError("It has already gone out, so it can't be undone.", 409)
    if state != "scheduled" or send_after is None:
        raise InboxError("There's nothing waiting to go out on this email.", 409)
    if now >= send_after:
        raise InboxError("Too late — the undo window has closed and it's being sent.", 409)

    owner = await chaser_svc._owner(session, workspace_id)
    left = (send_after - now).total_seconds()
    approval.status = "rejected"
    approval.decision_note = "Undone in the Inbox"
    approval.payload_json = {**payload, "send_state": "undone", "send_after": None}
    txn = await session.get(Transaction, approval.transaction_id) if approval.transaction_id else None
    await record_step(
        session,
        actor_type="human",
        actor_name=owner,
        step_title="You undid the email send",
        summary=f"Stopped {left:.0f}s before it went out from the Inbox.",
        details={"approval_id": approval.id, "seconds_left": round(left, 1)},
        record_code=txn.record_code if txn else None,
        transaction_id=txn.id if txn else None,
        tier="amber",
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "mail.undone",
        agent=owner,
        summary=f"Undid email · {approval.subtitle or approval.title}",
        tier="amber",
        data={"approval_id": approval.id},
    )
    await commit_and_publish(session)
    return {"undone": True, "approval_id": approval.id, "draft": payload.get("draft")}


async def dispatch_due_emails(session: AsyncSession, *, now: datetime | None = None) -> list[int]:
    """Send every standalone Inbox email whose Undo window has closed. Returns approval IDs dispatched."""
    now = now or clock.now()
    stmt = (
        select(Approval.id)
        .where(
            Approval.action_type == STANDALONE_ACTION,
            Approval.status == "approved",
            Approval.payload_json["send_state"].astext == "scheduled",
        )
        .order_by(Approval.id)
    )
    candidate_ids = list((await session.execute(stmt)).scalars())
    dispatched: list[int] = []
    for ap_id in candidate_ids:
        lock_stmt = select(Approval).where(Approval.id == ap_id).with_for_update().execution_options(populate_existing=True)
        approval = (await session.execute(lock_stmt)).scalar_one_or_none()
        if approval is None:
            continue
        payload = dict(approval.payload_json or {})
        send_after = _parse_iso(payload.get("send_after"))
        if payload.get("send_state") != "scheduled" or send_after is None or send_after > now:
            await session.commit()
            continue

        draft = dict(payload.get("draft") or {})
        fu = await session.get(FollowUp, approval.follow_up_id) if approval.follow_up_id else None
        txn = await session.get(Transaction, approval.transaction_id) if approval.transaction_id else None
        company = await chaser_svc._company(session, approval.workspace_id)
        in_reply_to = payload.get("in_reply_to")
        references = payload.get("references")
        if fu is not None and not in_reply_to:
            in_reply_to, references = await chaser_svc._email_thread_headers(session, fu)

        # Claim it first: undo is refused once sending starts
        approval.payload_json = {**payload, "send_state": "sending", "send_after": None}
        await session.commit()

        s = get_settings()
        client = mail.get_mail()
        original_to = str(draft.get("to") or "").strip()
        delivered_to, redirected = mail.resolve_recipient(original_to, s)
        from_addr = mail.default_from_addr(s)
        reply_to = s.mail_reply_to.strip() or from_addr
        message_id = (
            f"inbox-{approval.id}"
            if client.name == "fake"
            else mail.make_message_id(from_addr, f"inb-{approval.id}")
        )
        subject = str(draft.get("subject") or "(no subject)").strip()
        body = str(draft.get("body") or "")
        is_ar = bool(fu and fu.tab == "ar_overdue")
        due_label = f"{fu.due_date.day} {fu.due_date:%b %Y}" if fu and fu.due_date and is_ar else None
        attachments: list[mail.MailAttachment] = []
        qr_cid: str | None = None
        if is_ar and fu is not None:
            ref = fu.invoice_ref or (txn.record_code if txn else None)
            qr_bytes = duitnow_qr.generate_duitnow_qr_png(merchant_name=company, amount_sen=fu.amount_sen, invoice_ref=ref)
            attachments.append(
                mail.MailAttachment(
                    filename=duitnow_qr.qr_filename(ref),
                    media_type="image/png",
                    data=qr_bytes,
                    content_id="duitnow-qr",
                )
            )
            qr_cid = "duitnow-qr"
        html_body = mail.render_email_html(
            company_name=company,
            subject=subject,
            body=body,
            redirected=redirected,
            original_to=original_to,
            invoice_ref=fu.invoice_ref if fu else None,
            amount_rm=chaser_svc.rm(fu.amount_sen) if fu and fu.amount_sen else None,
            due_date_label=due_label,
            show_bank_details=is_ar,
            qr_cid=qr_cid,
        )
        outbound = mail.OutboundEmail(
            to=delivered_to,
            original_to=original_to,
            redirected=redirected,
            from_addr=from_addr,
            reply_to=reply_to,
            subject=subject,
            body=body,
            html_body=html_body,
            message_id=message_id,
            in_reply_to=in_reply_to,
            references=references,
            attachments=attachments,
            follow_up_id=fu.id if fu else None,
        )

        common = {
            "record_code": txn.record_code if txn else None,
            "transaction_id": txn.id if txn else None,
            "workspace_id": approval.workspace_id,
        }
        try:
            res = await client.send(outbound)
        except mail.MailError as exc:
            approval.payload_json = {**(approval.payload_json or {}), "send_state": "failed", "send_error": str(exc)}
            await record_step(
                session,
                actor_type="channel",
                actor_name="Email",
                step_title="Couldn't send email",
                summary=str(exc),
                details={"approval_id": approval.id, "to": delivered_to, "error": str(exc)},
                tier="red",
                **common,
            )
            queue_event(
                session,
                "mail.failed",
                agent="Email",
                summary=f"Couldn't send email to {original_to}: {exc}",
                tier="red",
                data={"approval_id": approval.id, "to": original_to},
            )
            await commit_and_publish(session)
            dispatched.append(approval.id)
            continue

        approval.payload_json = {
            **(approval.payload_json or {}),
            "send_state": res.status,
            "message_id": res.message_id,
            "sent_at": now.isoformat(),
            "delivered_to": res.delivered_to,
            "redirected": res.redirected,
            "provider": res.provider,
        }
        session.add(
            EmailMessage(
                workspace_id=approval.workspace_id,
                message_id=res.message_id,
                in_reply_to=in_reply_to,
                references=references,
                direction="out",
                from_addr=from_addr,
                to_addr=res.delivered_to,
                original_to_addr=res.original_to if res.redirected else None,
                subject=subject,
                body_text=body,
                follow_up_id=fu.id if fu else None,
                approval_id=approval.id,
                provider=res.provider,
                status=res.status,
                meta_json={
                    "redirected": res.redirected,
                    "drafted_by": payload.get("drafted_by") or "human",
                    "attachments": [a.summary() for a in attachments],
                },
                created_at=now,
            )
        )
        if fu is not None:
            via = f" via {res.provider.upper()}" if res.provider == "smtp" else f" via {res.provider.title()}" if res.provider != "fake" else " · outbox"
            redir = f" · demo redirect from {res.original_to}" if res.redirected else ""
            chaser_svc.append(
                fu,
                chaser_svc.conversation_entry(
                    at=now,
                    who=approval.decided_by or "You",
                    direction="out",
                    channel="email",
                    text=f"{subject}\n\n{body}",
                    meta=f"Email · {'logged in outbox' if res.status == 'recorded' else f'sent to {res.delivered_to}'}{via}{redir}",
                    status=res.status,
                    message_id=res.message_id,
                    to=res.delivered_to,
                    original_to=res.original_to if res.redirected else None,
                    label="Reply sent" if in_reply_to else "Email sent",
                ),
            )
            fu.updated_at = now

        step_title = (
            "Logged the email in the outbox"
            if res.status == "recorded"
            else f"Sent email to {res.delivered_to}"
        )
        await record_step(
            session,
            actor_type="channel",
            actor_name="Email",
            step_title=step_title,
            summary=f"“{subject}”" + (f" (demo redirect from {res.original_to})" if res.redirected else "") + ".",
            details={"approval_id": approval.id, "message_id": res.message_id, "to": res.delivered_to, "provider": res.provider},
            tier="green",
            **common,
        )
        queue_event(
            session,
            "mail.sent",
            agent="Email",
            summary=f"Email {'logged' if res.status == 'recorded' else 'sent'} to {res.delivered_to} · {subject}",
            tier="green",
            data={"approval_id": approval.id, "to": res.delivered_to, "message_id": res.message_id, "follow_up_id": fu.id if fu else None},
        )
        await commit_and_publish(session)
        dispatched.append(approval.id)
    return dispatched
