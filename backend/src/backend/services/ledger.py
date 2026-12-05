"""Ledger service: documents vault, transactions, record codes and duplicate detection."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import Integer, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.config import get_settings
from backend.models import Document, Transaction

ALLOWED_FILE_TYPES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}

ALLOWED_AUDIO_TYPES: dict[str, str] = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "video/webm": ".webm",  # some browsers label MediaRecorder output this way
}

_MAGIC: dict[str, tuple[bytes, ...]] = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "application/pdf": (b"%PDF",),
}


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sniff_matches(media_type: str, data: bytes) -> bool:
    """Cheap magic-byte check so a renamed file can't masquerade as an image/PDF."""
    if media_type == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    prefixes = _MAGIC.get(media_type)
    if prefixes is None:
        return True
    return any(data.startswith(p) for p in prefixes)


def safe_filename(name: str | None, fallback: str = "upload") -> str:
    base = Path(name or fallback).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-.") or fallback
    return cleaned[:120]


def upload_root() -> Path:
    root = Path(get_settings().upload_dir).resolve()
    if current_workspace() != 1:
        root = root / str(current_workspace())
    root.mkdir(parents=True, exist_ok=True)
    return root


def store_file(data: bytes, filename: str, sha256: str) -> str:
    """Write bytes into the local vault; returns the path relative to ``UPLOAD_DIR``."""
    now = datetime.now(timezone.utc)
    rel = Path(f"{now:%Y}") / f"{now:%m}" / f"{sha256[:16]}-{safe_filename(filename)}"
    dest = upload_root() / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        dest.write_bytes(data)
    return rel.as_posix()


def resolve_document_path(file_path: str) -> Path | None:
    """Resolve a stored relative path, refusing anything that escapes ``UPLOAD_DIR``."""
    root = upload_root()
    candidate = (root / file_path).resolve()
    if root not in candidate.parents and candidate != root:
        return None
    return candidate if candidate.is_file() else None


async def find_document_by_sha(
    session: AsyncSession, sha256: str, workspace_id: int | None = None
) -> Document | None:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = (
        select(Document)
        .where(Document.workspace_id == workspace_id, Document.sha256 == sha256)
        .order_by(Document.id)
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def transaction_for_document(session: AsyncSession, document_id: int) -> Transaction | None:
    stmt = select(Transaction).where(Transaction.document_id == document_id).order_by(Transaction.id).limit(1)
    return (await session.execute(stmt)).scalar_one_or_none()


async def next_record_code(session: AsyncSession) -> str:
    stmt = select(func.max(cast(func.substr(Transaction.record_code, 4), Integer)))
    current = (await session.execute(stmt)).scalar_one_or_none() or 400
    return f"SA-{current + 1:04d}"


@dataclass(frozen=True)
class DuplicateMatch:
    transaction: Transaction
    reason: str


async def find_duplicate(
    session: AsyncSession,
    *,
    counterparty_name: str | None,
    amount_sen: int,
    reference_no: str | None,
    on_date: date | None,
    window_days: int,
    workspace_id: int | None = None,
) -> DuplicateMatch | None:
    """Same supplier + same amount within ``window_days``, or the same invoice reference."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    conditions = []
    name = (counterparty_name or "").strip().lower()
    ref = (reference_no or "").strip().lower()
    anchor = on_date or date.today()

    if name and amount_sen > 0:
        lo, hi = anchor - timedelta(days=window_days), anchor + timedelta(days=window_days)
        conditions.append(
            and_(
                func.lower(Transaction.counterparty_name) == name,
                Transaction.amount_sen == amount_sen,
                Transaction.date.between(lo, hi),
            )
        )
    if ref:
        conditions.append(
            and_(
                func.lower(Transaction.reference_no) == ref,
                or_(func.lower(Transaction.counterparty_name) == name, Transaction.amount_sen == amount_sen),
            )
        )
    if not conditions:
        return None

    stmt = (
        select(Transaction)
        .where(
            Transaction.workspace_id == workspace_id,
            Transaction.approval_status.notin_(("rejected", "merged")),
            Transaction.type.notin_(("quotation", "adjustment")),  # quotations & adjustments are not earlier copies of an invoice
            Transaction.adjusts_transaction_id.is_(None),
            Transaction.channel != "bank",  # nor is the bank payment that settled it
            or_(*conditions),
        )
        .order_by(Transaction.id)
        .limit(1)
    )
    match = (await session.execute(stmt)).scalar_one_or_none()
    if match is None:
        return None
    same_ref = bool(ref) and (match.reference_no or "").strip().lower() == ref
    logged = match.date.strftime("%-d %b") if match.date else "earlier"
    if same_ref:
        reason = f"Same invoice number {match.reference_no} already logged {logged} as {match.record_code}."
    else:
        reason = (
            f"Same supplier and same amount (RM {amount_sen / 100:,.2f}) already logged {logged} "
            f"as {match.record_code}."
        )
    return DuplicateMatch(transaction=match, reason=reason)
