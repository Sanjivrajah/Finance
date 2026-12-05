"""Shared offline test harness for ``backend/tests`` and ``agents/tests``.

Tests run against a dedicated ``finance_receipt_test`` database (never your dev data) on the local
Postgres from ``deploy/docker-compose.yml``. If Postgres isn't reachable, DB tests are skipped.
No API keys or network access are needed: ``MODEL_PROVIDER=fake``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DEV_URL = "postgresql+asyncpg://finance:finance@127.0.0.1:5432/finance"


def resolve_test_database_url() -> str:
    if os.environ.get("TEST_DATABASE_URL"):
        return os.environ["TEST_DATABASE_URL"]
    base = os.environ.get("DATABASE_URL", DEFAULT_DEV_URL)
    return base.rsplit("/", 1)[0] + "/finance_receipt_test"


def configure_test_env() -> str:
    """Point settings at the test DB/uploads. Must run before ``backend.config.get_settings()``."""
    url = resolve_test_database_url()
    os.environ["DATABASE_URL"] = url
    os.environ["DB_NULL_POOL"] = "true"
    os.environ["MODEL_PROVIDER"] = "fake"
    os.environ["OPENAI_API_KEY"] = ""
    os.environ["AUTO_SEED_DEMO"] = "false"
    # Auth integration tests opt in with synthetic settings and a deterministic token exchange.
    os.environ["WEB_AUTH_ENABLED"] = "false"
    os.environ["SUPABASE_PUBLISHABLE_KEY"] = ""
    # Telegram & Email are always deterministic in-memory fakes in tests (never send real messages).
    os.environ["TELEGRAM_PROVIDER"] = "fake"
    os.environ["TELEGRAM_BOT_TOKEN"] = ""
    os.environ["TELEGRAM_OWNER_CHAT_ID"] = ""
    os.environ["TELEGRAM_STAFF_CHAT_IDS"] = ""
    os.environ["MAIL_PROVIDER"] = "fake"
    os.environ["MAIL_INBOUND_PROVIDER"] = "fake"
    os.environ["MAIL_FROM"] = ""
    os.environ["MAIL_REPLY_TO"] = ""
    os.environ["MAIL_REDIRECT_TO"] = ""
    os.environ["MAIL_REDIRECT_MODE"] = "demo_only"
    os.environ["SMTP_HOST"] = ""
    os.environ["SMTP_USER"] = ""
    os.environ["SMTP_PASSWORD"] = ""
    os.environ["RESEND_API_KEY"] = ""
    os.environ["IMAP_HOST"] = ""
    os.environ["IMAP_USER"] = ""
    os.environ["IMAP_PASSWORD"] = ""
    os.environ["CHASER_LOOP_ENABLED"] = "false"
    # Company Brain: deterministic hashing embeddings, default learning threshold.
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    os.environ["MEMORY_MIN_EVIDENCE"] = "2"
    os.environ["LEARNER_ENABLED"] = "true"
    os.environ.setdefault("UPLOAD_DIR", tempfile.mkdtemp(prefix="finance-test-uploads-"))
    return url


async def _ensure_database(url: str) -> None:
    import asyncpg

    plain = url.replace("postgresql+asyncpg://", "postgresql://")
    server, db_name = plain.rsplit("/", 1)
    conn = await asyncpg.connect(f"{server}/postgres", timeout=3)
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", db_name)
        if not exists:
            await conn.execute(f'CREATE DATABASE "{db_name}"')
    finally:
        await conn.close()


def prepare_test_database() -> str | None:
    """Create + migrate the test DB. Returns ``None`` on success, else a skip reason."""
    url = resolve_test_database_url()
    try:
        asyncio.run(_ensure_database(url))
    except Exception as exc:  # pragma: no cover - depends on local docker
        # CI sets FINANCE_REQUIRE_DB=1 so a missing Postgres fails loudly instead of silently skipping DB tests.
        require_db = os.environ.get("FINANCE_REQUIRE_DB", os.environ.get("SUSUNAI_REQUIRE_DB", ""))
        if require_db.lower() in {"1", "true", "yes"}:
            raise RuntimeError(f"Postgres not reachable at {url} ({exc}) and FINANCE_REQUIRE_DB is set") from exc
        return f"Postgres not reachable ({exc}). Run: docker compose -f deploy/docker-compose.yml up -d"
    env = {**os.environ, "DATABASE_URL": url}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:  # pragma: no cover
        raise RuntimeError(f"alembic upgrade failed:\n{result.stderr}")
    return None


@contextlib.contextmanager
def use_engine(engine: str) -> Iterator[str]:
    """Run with ``ORCHESTRATOR_ENGINE=engine`` (Slice 6c parity gate) and a fresh in-memory checkpointer."""
    from backend.config import get_settings

    def reset_threads() -> None:
        with contextlib.suppress(ImportError):
            from finance_agents.graphs import checkpoint

            checkpoint.reset_checkpointer()

    old = os.environ.get("ORCHESTRATOR_ENGINE")
    os.environ["ORCHESTRATOR_ENGINE"] = engine
    get_settings.cache_clear()
    reset_threads()
    try:
        yield engine
    finally:
        if old is None:
            os.environ.pop("ORCHESTRATOR_ENGINE", None)
        else:
            os.environ["ORCHESTRATOR_ENGINE"] = old
        get_settings.cache_clear()
        reset_threads()


def graph_fallbacks(records: list[Any]) -> list[str]:
    """Warnings from the follow-up graph saying it bypassed its checkpoint (the parity gate wants none)."""
    return [r.getMessage() for r in records if r.name == "finance.graphs" and r.levelno >= logging.WARNING]


def sample_pdf(key: str) -> tuple[str, bytes, str]:
    """(filename, bytes, media_type) for a named demo document from ``backend.demo_docs``."""
    from backend.demo_docs import demo_documents, render_pdf

    spec = demo_documents()[key]
    return spec.filename, render_pdf(spec), "application/pdf"


def ledger_pdf(key: str) -> tuple[str, bytes, str]:
    """(filename, bytes, media_type) for a Slice 2 quotation / invoice from ``backend.demo_docs.ledger_documents``."""
    from backend.demo_docs import ledger_documents, render_pdf

    spec = ledger_documents()[key]
    return spec.filename, render_pdf(spec), "application/pdf"
