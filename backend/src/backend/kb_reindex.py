"""Re-embed the company knowledge base and memories after changing ``EMBEDDING_PROVIDER`` / ``OPENAI_EMBEDDING_MODEL``.

    uv run python -m backend.kb_reindex          # only what another model embedded (or nothing did)
    uv run python -m backend.kb_reindex --all    # every active document and memory
"""

from __future__ import annotations

import argparse
import asyncio

from backend.db import get_session_factory
from backend.services import knowledge
from backend.services.audit import commit_and_publish


async def _main(everything: bool) -> None:
    async with get_session_factory()() as session:
        result = await knowledge.reindex(session, everything=everything)
        await commit_and_publish(session)
    print(
        f"Checked {result['checked']} documents with {result['model']}: rebuilt {len(result['documents'])} "
        f"({result['chunks']} sections) and {len(result['memories'])} memories."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--all", action="store_true", help="rebuild every active document, not just stale ones")
    asyncio.run(_main(parser.parse_args().all))


if __name__ == "__main__":
    main()
