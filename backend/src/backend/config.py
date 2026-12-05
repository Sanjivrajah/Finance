"""Application configuration via environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/.env is found even when uvicorn is started from the repo root (a ./.env in the cwd still wins).
BACKEND_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
_env_file_override: Path | None = None


def get_env_file() -> Path:
    return _env_file_override if _env_file_override is not None else BACKEND_ENV_FILE


def set_env_file_override(path: Path | None) -> None:
    global _env_file_override
    _env_file_override = path
    get_settings.cache_clear()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(BACKEND_ENV_FILE, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    finance_auth_local_preview: bool = False
    supabase_url: str = "https://ralbpfqwxtuuiuryrcmw.supabase.co"
    supabase_publishable_key: str = "sb_publishable_sdIM1kHLhiziHOJvU_i1LQ_rLfjDIcg"
    finance_local_admin: bool = False
    auto_seed_demo: bool = False
    app_name: str = "let jer"
    database_url: str = "postgresql+asyncpg://finance:finance@127.0.0.1:5432/finance"
    upload_dir: Path = Path("uploads")
    cors_origins: str = "http://localhost:5173,https://frontend-pied-eight-38.vercel.app"
    # Use NullPool (no pooled connections) — set in tests so asyncpg never crosses event loops.
    db_null_pool: bool = False
    max_upload_mb: int = 15

    # AI / Voice providers: "fake" for deterministic offline tests, "openai" for live calls
    model_provider: str = "openai"
    openai_api_key: str = ""
    # Text + vision model for Collector, Auditor, Chaser and Treasury Sentinel. gpt-6-luna is OpenAI's
    # cost-efficient model ($0.10 / $0.50 per 1M tokens vs $0.40 / $1.60 for gpt-4.1-mini).
    openai_model_default: str = "gpt-6-luna"
    # Reasoning effort for reasoning models (none | minimal | low | medium | high | xhigh | max; empty = model default).
    # Not sent to gpt-4.x models, which don't support it.
    openai_reasoning_effort: str = "low"
    openai_transcribe_model: str = "gpt-4o-mini-transcribe"

    # Voice CFO (Slice 5) — OpenAI Realtime API (GA) over browser WebRTC with a short-lived client secret:
    # the backend mints it at POST /v1/realtime/client_secrets, the browser posts its SDP offer to
    # /v1/realtime/calls with it. The real API key never leaves the server. (The old OPENAI_REALTIME_MODEL /
    # gpt-4o-realtime-preview beta setting is no longer read.)
    #   VOICE_PROVIDER: "" = follow MODEL_PROVIDER | fake (simulated session, typed turns) | openai (Realtime)
    #                   | live (GPT-Live, below)
    voice_provider: str = ""
    openai_voice_model: str = "gpt-realtime-2.1"  # pinned; gpt-realtime-2.1-mini is ~3x cheaper per minute
    openai_voice: str = "marin"  # used by both Realtime and GPT-Live
    openai_voice_reasoning_effort: str = "low"  # only sent to reasoning Realtime models (gpt-realtime-2*)
    openai_voice_transcribe_model: str = "gpt-4o-mini-transcribe"  # the owner's words, for the audit trail
    voice_token_ttl_seconds: int = 60  # the client secret only has to start the call; the call itself continues
    voice_confirm_ttl_seconds: int = 180  # a confirmation card must be answered within this many seconds

    # Voice CFO on GPT-Live (VOICE_PROVIDER=live): a full-duplex voice model that only talks and *delegates* every
    # question about the books to a separate Responses backend model, which calls the same Voice CFO tools. The
    # browser sends its SDP offer to our backend, which creates the session at POST /v1/live/sessions — no
    # credential of any kind reaches the browser. Billed per second of voice + the backend model's tokens.
    openai_live_model: str = "gpt-live-1.1"
    openai_live_backend_model: str = "gpt-6-luna"  # reasons and picks the tools; gpt-6-sol for harder questions
    openai_live_backend_reasoning_effort: str = "low"  # none | minimal | low | medium | high | xhigh; empty = model default
    # "" = project default | auto | default | flex | priority ("priority" = Fast mode: lower latency, ~2x token price)
    openai_live_service_tier: str = ""

    # Telegram bot (Slice 3) — local long-polling only.
    #   fake     → deterministic in-memory outbox/inbox (tests, offline demos)
    #   telegram → real Bot API via getUpdates long-polling (needs TELEGRAM_BOT_TOKEN)
    telegram_provider: str = "disabled"
    telegram_simulator_enabled: bool = False
    telegram_bot_token: str = ""
    # Owner chat (also written into workspace_settings.telegram_chat_id on seed/startup).
    telegram_owner_chat_id: str = ""
    # Allow-listed staff chats: "123456789:Aisyah,987654321:Ravi" (name optional).
    telegram_staff_chat_ids: str = ""

    # Email (outbound + inbound replies) — works with Hostinger custom domain (SMTP+IMAP or Resend+IMAP)
    # Outbound MAIL_PROVIDER:
    #   fake   → recorded in local outbox + FakeMail in-memory store (tests, offline demos)
    #   smtp   → real SMTP (e.g. Hostinger smtp.hostinger.com:465 SSL or :587 STARTTLS)
    #   resend → real Resend HTTPS API (needs RESEND_API_KEY + verified domain)
    mail_provider: str = "disabled"
    mail_simulator_enabled: bool = False
    mail_from: str = ""
    mail_reply_to: str = ""
    # Demo safety net for seeded fake domains (*.my demo contacts):
    #   demo_only (default) → redirect fake demo addresses to MAIL_REDIRECT_TO; send real addresses as-is
    #   all                 → redirect every outbound email to MAIL_REDIRECT_TO
    #   off                 → never redirect
    mail_redirect_to: str = ""
    mail_redirect_mode: str = "demo_only"
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_use_ssl: bool = True
    resend_api_key: str = ""

    # Inbound MAIL_INBOUND_PROVIDER:
    #   fake → in-memory inbox + /api/mail/simulate/reply (tests, offline demos)
    #   imap → real IMAP4_SSL polling loop (e.g. Hostinger imap.hostinger.com:993)
    mail_inbound_provider: str = "disabled"
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_folder: str = "INBOX"
    mail_poll_seconds: int = 15
    # Unsolicited email intake: ingest invoices/receipts/quotations/bank CSVs emailed to the finance inbox
    mail_intake_enabled: bool = True
    mail_intake_text_enabled: bool = True

    # Chaser (Slice 3): seconds an approved message waits before it goes out (the Undo window),
    # and the in-process loop that dispatches due sends / runs the Chaser for due nudges.
    chaser_undo_seconds: int = 8
    studio_worker_enabled: bool = True
    chaser_loop_enabled: bool = True
    chaser_scan_seconds: int = 60

    # Company Brain (Slice 6a): memory embeddings + the Learner.
    #   EMBEDDING_PROVIDER: fake (deterministic hashing, offline) | openai (text-embedding-3-small)
    embedding_provider: str = "openai"
    openai_embedding_model: str = "text-embedding-3-small"
    # A learned memory is used once this many owner decisions agree (an owner-told fact is used at once).
    memory_min_evidence: int = 2
    learner_enabled: bool = True

    # Finance Controller engine (Slice 6c):
    #   langgraph → the capture graph + the follow-up graph whose owner approval is an interrupt() checkpointed in
    #               Postgres (AsyncPostgresSaver tables are created at startup), so a paused approval survives a restart
    #   python    → the original hard-coded Collector → Auditor → Chaser → Treasury chain
    # Both engines pass the same orchestrator / Chaser / Telegram / voice / demo-inject tests (the parity gate).
    orchestrator_engine: str = "langgraph"

    @property
    def capture_setup_error(self) -> str | None:
        if self.model_provider == "fake" and self.finance_local_admin:
            return None
        if self.model_provider != "openai":
            return "Set MODEL_PROVIDER=openai in backend/.env and restart the API."
        if not self.openai_api_key.strip():
            return "Set OPENAI_API_KEY in backend/.env and restart the API to enable capture."
        return None

    @property
    def engine(self) -> str:
        """The normalised orchestrator engine: anything other than ``langgraph`` runs the Python chain."""
        return "langgraph" if self.orchestrator_engine.strip().lower() == "langgraph" else "python"

    @property
    def voice_mode(self) -> str:
        return (self.voice_provider or self.model_provider).strip().lower()

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def telegram_staff(self) -> dict[str, str]:
        """Allow-listed staff chats as ``{chat_id: name}`` (fake mode falls back to a demo staff chat)."""
        out: dict[str, str] = {}
        for part in self.telegram_staff_chat_ids.split(","):
            chat, _, name = part.strip().partition(":")
            if chat.strip():
                out[chat.strip()] = name.strip() or "Staff"
        if not out and self.telegram_provider == "fake":
            out[FAKE_STAFF_CHAT_ID] = "Aisyah"
        return out

    @property
    def telegram_owner(self) -> str | None:
        if self.telegram_owner_chat_id.strip():
            return self.telegram_owner_chat_id.strip()
        return FAKE_OWNER_CHAT_ID if self.telegram_provider == "fake" else None


# Deterministic chat ids used by TELEGRAM_PROVIDER=fake (never real Telegram users).
FAKE_OWNER_CHAT_ID = "100001"
FAKE_STAFF_CHAT_ID = "200002"


@lru_cache
def get_settings() -> Settings:
    if _env_file_override is not None:
        return Settings(_env_file=_env_file_override)  # type: ignore[call-arg]
    return Settings()
