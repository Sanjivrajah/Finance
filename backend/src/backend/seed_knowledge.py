"""Slice 6b seed: Kopi & Co's company knowledge — the profile, agreed supplier / customer terms and one SOP.

The figures agree with the rest of the seed: quotation ``PO-118`` (ayam kampung RM 60.00/kg, the Ayam Segar
invoice ``INV-552`` bills RM 71.00), ``PO-121`` (paper cups RM 0.18 each, ``INV-3307`` bills RM 0.22), Kedai Maju's
house blend at RM 350.00 a bag on 14-day terms, payroll RM 28,000 on the 4th and the RM 30,000 safety buffer.
Seeded documents are fixtures (``source='seed'``), indexed through the same service as an owner's edit.

Add them to an existing workspace without a demo reset (skips documents that are already there)::

    uv run python -m backend.seed_knowledge
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import clock
from backend.models import DEFAULT_WORKSPACE_ID, KbDocument
from backend.services import knowledge


@dataclass(frozen=True)
class SeedDoc:
    kind: str
    title: str
    body: str
    counterparty: str | None = None
    days_ago: int = 20


PROFILE = """\
# Kopi & Co Sdn Bhd

Kopi & Co is a Malaysian kopitiam-style café owned by Chuan Zhe. We roast our own house blend and also sell beans
wholesale to other cafés and kedai runcit.

## Outlets
- Bangsar (main outlet and the roastery counter), open 7 am to 10 pm daily.
- SS15 Subang Jaya (takeaway kiosk), open 7 am to 6 pm, closed on Mondays.

## What we sell
- Kopi, teh tarik, kaya toast, nasi lemak and ayam goreng at both outlets.
- Wholesale: house blend beans in 5 kg bags and single-origin Arabica in 1 kg bags.
- Catering trays of kuih for events.

## People
- Chuan Zhe — owner; approves payments and anything sent to customers or suppliers.
- Aisyah — outlet supervisor at Bangsar; buys small supplies and sends the receipts.
- Ali — barista; buys ice and milk on the way in and claims it back.
- 9 staff in total on payroll.

## Bank and cash
- Operating account: Maybank 5123 4567 8901 (DuitNow QR on every invoice).
- Payroll is RM 28,000 on the 4th; shop rent RM 6,500 on the 1st; EPF / SOCSO RM 4,180 on the 15th.
- We keep a RM 30,000 safety buffer — about one month of payroll — so wages never depend on a customer paying on time.
"""

AYAM_SEGAR = """\
# Ayam Segar supplier terms

Ayam Segar supplies the ayam kampung (whole chicken) for our nasi lemak and ayam goreng. Deliveries on Monday,
Wednesday and Friday before 8 am.

## Agreed price
- Quotation PO-118: ayam kampung at RM 60.00 per kg, 20 kg per order (RM 1,200.00 per delivery). This is the agreed
  price for November and December 2026 deliveries.
- A price change needs 14 days' written notice before it applies.

## Payment terms
- 30-day terms from the invoice date, paid by DuitNow transfer.
- Every invoice must quote the PO number it belongs to.

## Credit notes
- Credit-note requests go to Puan Mei Ling at accounts@ayamsegar.my. They issue credit notes within 7 working days.
"""

SRI_MURNI = """\
# Sri Murni Packaging supplier terms

Sri Murni Packaging supplies our paper cups, lids and takeaway bags.

## Agreed price
- Quotation PO-121: 12oz paper cups at RM 0.18 per cup, in cartons of 5,000 (RM 900.00). Price held until
  31 March 2027.
- 12oz lids at RM 0.07 per lid.

## Payment terms
- 14-day terms from delivery. Minimum order RM 500.00.

## Credit notes
- Email billing@srimurni.my (Encik Hafiz) with the invoice number.
"""

RECEIPTS_SOP = """\
# Staff claims need a receipt within 48 hours

## The rule
- Staff send a photo of the receipt within 48 hours for anything bought with company money or claimed back.
  Send it to the Susun AI Telegram bot.
- A lost receipt: ask the shop for a copy. Claims without any receipt are not paid back.

## Who collects them
- Aisyah collects receipts from the Bangsar team at the end of each shift.
"""

KEDAI_MAJU = """\
# Kedai Maju customer terms

Kedai Maju (Encik Ali, ali@kedaimaju.my) buys our house blend and single-origin beans wholesale for their shop.

## Payment terms
- 14-day terms from the invoice date, by DuitNow or transfer to Maybank 5123 4567 8901.
- Reminders go to Encik Ali by email, in English.

## Agreed prices
- House blend beans: RM 350.00 per 5 kg bag, usually 8 bags a month.
- Arabica single origin: RM 140.00 per 1 kg bag.
"""

DOCS: tuple[SeedDoc, ...] = (
    SeedDoc("company_profile", "Kopi & Co profile", PROFILE, days_ago=30),
    SeedDoc("supplier_terms", "Ayam Segar supplier terms", AYAM_SEGAR, "Ayam Segar", 24),
    SeedDoc("supplier_terms", "Sri Murni Packaging supplier terms", SRI_MURNI, "Sri Murni Packaging", 22),
    SeedDoc("sop", "Receipts within 48 h", RECEIPTS_SOP, days_ago=28),
    SeedDoc("customer_terms", "Kedai Maju customer terms", KEDAI_MAJU, "Kedai Maju", 26),
)


def _unwrap(md: str) -> str:
    """Join the soft-wrapped lines above (kept short for this file) so the stored text reads naturally."""
    out: list[str] = []
    for line in md.split("\n"):
        s = line.strip()
        joinable = out and out[-1].strip() and not out[-1].lstrip().startswith("#")
        if s and joinable and not s.startswith(("#", "- ")):
            out[-1] = f"{out[-1].rstrip()} {s}"
        else:
            out.append(line)
    return "\n".join(out)


async def seed(session: AsyncSession, now: datetime, *, only_missing: bool = False) -> dict[str, int]:
    """Create the seed documents. ``only_missing`` skips any that already exist (same kind + title, or an existing
    company profile) — for adding the knowledge to a workspace without a demo reset."""
    ids = []
    for d in DOCS:
        if only_missing and await _exists(session, d):
            continue
        doc = await knowledge.create_document(
            session, title=d.title, kind=d.kind, body=_unwrap(d.body), counterparty_name=d.counterparty, source="seed",
            by="Chuan Zhe", audit=False, at=now - timedelta(days=d.days_ago),
        )  # fmt: skip
        ids.append(doc.id)
    return {"kb_documents": len(ids), "kb_chunks": sum((await knowledge.chunk_counts(session, ids)).values())}


async def _exists(session: AsyncSession, d: SeedDoc) -> bool:
    if d.kind == "company_profile":
        return await knowledge.get_profile(session) is not None
    stmt = select(KbDocument.id).where(
        KbDocument.workspace_id == DEFAULT_WORKSPACE_ID, KbDocument.kind == d.kind, KbDocument.title == d.title
    )
    return (await session.execute(stmt.limit(1))).scalar_one_or_none() is not None


async def _main() -> None:
    from backend.db import get_session_factory
    from backend.services.audit import commit_and_publish

    async with get_session_factory()() as session:
        result = await seed(session, clock.now(), only_missing=True)
        await commit_and_publish(session)
    print(f"Company knowledge: added {result['kb_documents']} documents ({result['kb_chunks']} sections); existing ones were kept.")


if __name__ == "__main__":
    asyncio.run(_main())
