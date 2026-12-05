"""Add one synthetic, unchased receivable to a local demo workspace."""

import asyncio

from sqlalchemy import select

from backend.core import clock
from backend.db import get_session_factory
from backend.models import DEFAULT_WORKSPACE_ID, Transaction, WorkspaceSettings
from backend.seed_followups import ArSeed, seed_customer_invoice
from backend.services.chaser import KL


async def main() -> None:
    example = ArSeed("STUDIO-DEMO-001", "DEMO-AR-001", "Meranti Design Studio", "Meranti accounts",
                     "accounts@meranti.example.test", 100_000, 45, (0, 0), [("Coffee service", "1,000.00")])
    async with get_session_factory()() as session, session.begin():
        workspace = await session.get(WorkspaceSettings, DEFAULT_WORKSPACE_ID, with_for_update=True)
        if workspace is None:
            raise SystemExit("Start the local API once to initialize the demo workspace.")
        existing = await session.scalar(select(Transaction.id).where(Transaction.record_code == example.code))
        if existing is None:
            await seed_customer_invoice(session, example, clock.now().astimezone(KL))
    print("Studio example DEMO-AR-001 is available.")


if __name__ == "__main__":
    asyncio.run(main())
