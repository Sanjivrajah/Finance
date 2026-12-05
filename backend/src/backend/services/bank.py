"""Bank statement import: parse → store the file → insert new ``bank_lines`` (idempotent).

Matching is *not* done here; the Auditor agent runs right after in the same transaction.
Re-importing the same (or an overlapping) statement never creates duplicate lines: every line gets a
fingerprint of its date, time, amount, direction, reference and description, plus an occurrence counter
so two genuinely identical lines on the same day (two RM 5.00 tolls) are both kept.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.models import BankLine, Document
from backend.services import ledger
from backend.services.audit import record_step
from backend.services.bank_csv import ParsedLine, ParsedStatement, parse_statement


def line_fingerprint(line: ParsedLine, occurrence: int) -> str:
    desc = re.sub(r"\s+", " ", line.description.strip().lower())
    key = "|".join(
        [
            line.date.isoformat(),
            line.time.strftime("%H:%M") if line.time else "",
            str(line.amount_sen),
            line.direction,
            (line.reference or "").strip().upper(),
            desc,
            str(occurrence),
        ]
    )
    return hashlib.sha256(key.encode()).hexdigest()


def fingerprints(lines: list[ParsedLine]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for line in lines:
        base = line_fingerprint(line, 0)
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.append(line_fingerprint(line, n))
    return out


@dataclass
class ImportResult:
    document_id: int | None
    filename: str
    account_name: str
    total_rows: int
    new_lines: int
    duplicate_lines: int
    period_start: str | None
    period_end: str | None
    money_in_sen: int
    money_out_sen: int
    warnings: list[str]
    same_file_before: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "filename": self.filename,
            "account_name": self.account_name,
            "total_rows": self.total_rows,
            "new_lines": self.new_lines,
            "duplicate_lines": self.duplicate_lines,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "money_in_sen": self.money_in_sen,
            "money_out_sen": self.money_out_sen,
            "warnings": self.warnings,
            "same_file_before": self.same_file_before,
        }


async def insert_lines(
    session: AsyncSession,
    statement: ParsedStatement,
    *,
    document_id: int | None,
    workspace_id: int | None = None,
) -> tuple[int, int, int, int]:
    """Insert unseen lines. Returns ``(new, duplicates, money_in_sen, money_out_sen)`` for the *new* lines."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    prints = fingerprints(statement.lines)
    existing = set(
        (
            await session.execute(
                select(BankLine.fingerprint).where(
                    BankLine.workspace_id == workspace_id, BankLine.fingerprint.in_(prints)
                )
            )
        ).scalars()
    )
    new = dup = money_in = money_out = 0
    for line, fp in zip(statement.lines, prints, strict=True):
        if fp in existing:
            dup += 1
            continue
        existing.add(fp)
        session.add(
            BankLine(
                workspace_id=workspace_id,
                document_id=document_id,
                account_name=statement.account_name,
                date=line.date,
                time=line.time,
                description=line.description,
                reference=line.reference,
                amount_sen=line.amount_sen,
                direction=line.direction,
                balance_sen=line.balance_sen,
                fingerprint=fp,
            )
        )
        new += 1
        if line.direction == "in":
            money_in += line.amount_sen
        else:
            money_out += line.amount_sen
    await session.flush()
    return new, dup, money_in, money_out


async def import_statement(
    session: AsyncSession,
    *,
    data: bytes,
    filename: str,
    workspace_id: int | None = None,
    at: datetime | None = None,
    publish: bool = True,
) -> ImportResult:
    """Parse and store a statement. Raises :class:`~backend.services.bank_csv.StatementError` on a bad file."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    statement = parse_statement(data)
    sha = ledger.sha256_hex(data)
    existing_doc = await ledger.find_document_by_sha(session, sha, workspace_id)
    same_file = existing_doc is not None and existing_doc.kind == "bank_csv"
    if same_file:
        doc = existing_doc
    else:
        rel = ledger.store_file(data, filename, sha)
        doc = Document(
            workspace_id=workspace_id,
            kind="bank_csv",
            channel="web",
            filename=filename,
            media_type="text/csv",
            file_path=rel,
            sha256=sha,
            extracted_json={
                "account_name": statement.account_name,
                "rows": len(statement.lines),
                "period_start": statement.period_start.isoformat() if statement.period_start else None,
                "period_end": statement.period_end.isoformat() if statement.period_end else None,
            },
            confidence=1.0,
        )
        if at is not None:
            doc.created_at = at
        session.add(doc)
        await session.flush()
    assert doc is not None

    new, dup, money_in, money_out = await insert_lines(session, statement, document_id=doc.id, workspace_id=workspace_id)
    start, end = statement.period_start, statement.period_end
    result = ImportResult(
        document_id=doc.id,
        filename=filename,
        account_name=statement.account_name,
        total_rows=len(statement.lines),
        new_lines=new,
        duplicate_lines=dup,
        period_start=start.isoformat() if start else None,
        period_end=end.isoformat() if end else None,
        money_in_sen=money_in,
        money_out_sen=money_out,
        warnings=statement.warnings,
        same_file_before=same_file,
    )
    period = f"{start:%-d %b} – {end:%-d %b %Y}" if start and end else ""
    await record_step(
        session,
        actor_type="channel",
        actor_name="Bank statement",
        step_title="Imported a bank statement",
        summary=(
            f"{filename} · {new} new line{'s' if new != 1 else ''}"
            + (f", {dup} already imported" if dup else "")
            + (f" · {period}" if period else "")
        ),
        details=result.to_dict(),
        at=at,
        workspace_id=workspace_id,
        publish=publish,
    )
    return result
