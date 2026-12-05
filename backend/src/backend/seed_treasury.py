"""Slice 4 demo data: Kopi & Co's recurring commitments, and the Treasury Sentinel's morning check.

Payroll (RM 28,000 for 9 staff on the 4th) is what drops cash below the RM 30,000 buffer — like the
Mission Control and Treasury mockups. Shop rent falls on the 1st and EPF / SOCSO on the 15th. The check at
the end runs the real Sentinel (fake reasoner) so Agent activity shows the same "Heads up" a live run raises.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.services import treasury

COMMITMENTS: tuple[dict[str, Any], ...] = (
    {"name": "Payroll", "direction": "out", "amount_sen": 2_800_000, "due_day": 4, "category": "payroll", "note": "9 staff"},
    {"name": "Shop rent", "direction": "out", "amount_sen": 650_000, "due_day": 1, "category": "rent", "note": "Unit 12, SS15 Courtyard"},
    {"name": "EPF / SOCSO", "direction": "out", "amount_sen": 418_000, "due_day": 15, "category": "statutory", "note": "for 9 staff"},
)


async def seed(session: AsyncSession, now: datetime) -> dict[str, Any]:
    from susunai_agents.treasury import FakeExplainer, TreasurySentinel  # lazy: backend never imports agents at load

    for data in COMMITMENTS:
        await treasury.create_commitment(session, dict(data), publish=False, actor="Susun AI setup")
    await session.flush()
    sentinel = TreasurySentinel(explainer=FakeExplainer())
    check = await sentinel.check(session, now=now, at=now - timedelta(minutes=35), publish=False, commit=False)
    return {"commitments": len(COMMITMENTS), "heads_up": check.raised}


__all__ = ["COMMITMENTS", "seed"]
