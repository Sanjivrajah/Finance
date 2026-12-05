"""Telegram Bot API clients: a deterministic in-memory fake and the real Bot API (long-polling only).

``TELEGRAM_PROVIDER=fake`` (default, tests) keeps an in-memory outbox / inbox so everything runs offline.
``TELEGRAM_PROVIDER=telegram`` talks to ``https://api.telegram.org`` with ``TELEGRAM_BOT_TOKEN``.

The bot token is part of every Bot API URL, so it must never reach a log line or an error message:
httpx request logging is silenced for this module and every error is scrubbed before it is raised.
"""

from __future__ import annotations

import itertools
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx

from backend.tenancy import current_workspace
from backend.config import get_settings

log = logging.getLogger("finance.telegram")
# httpx logs full request URLs (which contain the bot token) at INFO.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

API_BASE = "https://api.telegram.org"


class TelegramError(RuntimeError):
    """A Telegram call failed. The message never contains the bot token."""


Button = tuple[str, str]  # (label, callback_data)


class TelegramClient(Protocol):
    name: str

    async def send_message(self, chat_id: str, text: str, buttons: list[list[Button]] | None = None) -> str: ...

    async def answer_callback(self, callback_id: str, text: str) -> None: ...

    async def clear_buttons(self, chat_id: str, message_id: str) -> None: ...

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]: ...

    async def download_file(self, file_id: str) -> bytes: ...


@dataclass
class SentMessage:
    chat_id: str
    text: str
    message_id: str
    buttons: list[list[Button]] = field(default_factory=list)
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {"chat_id": self.chat_id, "text": self.text, "message_id": self.message_id, "buttons": self.buttons, "at": self.at}


class FakeTelegram:
    """In-memory Telegram: an outbox of sent messages, an inbox of updates and a file store."""

    name = "fake"

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.outbox: list[SentMessage] = []
        self.callback_answers: list[tuple[str, str]] = []
        self.cleared: list[tuple[str, str]] = []
        self.inbox: deque[dict[str, Any]] = deque()
        self.files: dict[str, bytes] = {}
        self._ids = itertools.count(1)
        self._update_ids = itertools.count(1)
        self.fail_next: str | None = None  # tests: make the next send fail with this message

    # ---- outbound
    async def send_message(self, chat_id: str, text: str, buttons: list[list[Button]] | None = None) -> str:
        if self.fail_next:
            msg, self.fail_next = self.fail_next, None
            raise TelegramError(msg)
        message = SentMessage(str(chat_id), text, f"fake-{next(self._ids)}", buttons or [])
        self.outbox.append(message)
        return message.message_id

    async def answer_callback(self, callback_id: str, text: str) -> None:
        self.callback_answers.append((callback_id, text))

    async def clear_buttons(self, chat_id: str, message_id: str) -> None:
        self.cleared.append((str(chat_id), str(message_id)))

    # ---- inbound
    def add_file(self, data: bytes, file_id: str | None = None) -> str:
        fid = file_id or f"file-{len(self.files) + 1}"
        self.files[fid] = data
        return fid

    def next_update_id(self) -> int:
        return next(self._update_ids)

    def inject(self, update: dict[str, Any]) -> None:
        self.inbox.append(update)

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        out = list(self.inbox)
        self.inbox.clear()
        return out

    async def download_file(self, file_id: str) -> bytes:
        if file_id not in self.files:
            raise TelegramError("That file is no longer available.")
        return self.files[file_id]


class BotApiTelegram:
    """Real Telegram Bot API over HTTPS (getUpdates long-polling — no webhook)."""

    name = "telegram"

    def __init__(self, token: str, max_file_bytes: int) -> None:
        if not token:
            raise TelegramError("TELEGRAM_PROVIDER=telegram but TELEGRAM_BOT_TOKEN is empty (set it in backend/.env).")
        self._token = token
        self._max = max_file_bytes
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=40.0))

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "<bot-token>")

    async def _call(self, method: str, payload: dict[str, Any], *, read_timeout: float | None = None) -> Any:
        url = f"{API_BASE}/bot{self._token}/{method}"
        try:
            kwargs: dict[str, Any] = {"json": payload}
            if read_timeout is not None:
                kwargs["timeout"] = httpx.Timeout(10.0, read=read_timeout)
            res = await self._http.post(url, **kwargs)
            body = res.json()
        except Exception as exc:  # network / JSON errors carry the URL → scrub
            raise TelegramError(self._scrub(f"Telegram {method} failed: {exc.__class__.__name__}: {exc}")) from None
        if not body.get("ok"):
            raise TelegramError(self._scrub(f"Telegram {method} failed: {body.get('description', res.status_code)}"))
        return body.get("result")

    async def get_me(self) -> dict[str, Any]:
        return await self._call("getMe", {})

    async def send_message(self, chat_id: str, text: str, buttons: list[list[Button]] | None = None) -> str:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True}
        if buttons:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": label, "callback_data": data} for label, data in row] for row in buttons]
            }
        result = await self._call("sendMessage", payload)
        return str(result.get("message_id"))

    async def answer_callback(self, callback_id: str, text: str) -> None:
        await self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})

    async def clear_buttons(self, chat_id: str, message_id: str) -> None:
        try:
            await self._call(
                "editMessageReplyMarkup",
                {"chat_id": chat_id, "message_id": int(message_id), "reply_markup": {"inline_keyboard": []}},
            )
        except (TelegramError, ValueError):
            pass  # cosmetic only

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        return list(await self._call("getUpdates", payload, read_timeout=timeout + 15) or [])

    async def download_file(self, file_id: str) -> bytes:
        info = await self._call("getFile", {"file_id": file_id})
        size = int(info.get("file_size") or 0)
        if size > self._max:
            raise TelegramError(f"That file is larger than {self._max // (1024 * 1024)} MB.")
        url = f"{API_BASE}/file/bot{self._token}/{info['file_path']}"
        try:
            res = await self._http.get(url)
            res.raise_for_status()
        except Exception as exc:
            raise TelegramError(self._scrub(f"Telegram download failed: {exc.__class__.__name__}")) from None
        if len(res.content) > self._max:
            raise TelegramError(f"That file is larger than {self._max // (1024 * 1024)} MB.")
        return res.content

    async def aclose(self) -> None:
        await self._http.aclose()


class DisabledTelegram:
    """Real provider selected but not usable (e.g. no token): every send fails with a clear reason."""

    name = "disabled"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def send_message(self, chat_id: str, text: str, buttons: list[list[Button]] | None = None) -> str:
        raise TelegramError(self.reason)

    async def answer_callback(self, callback_id: str, text: str) -> None:
        raise TelegramError(self.reason)

    async def clear_buttons(self, chat_id: str, message_id: str) -> None:
        return None

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        raise TelegramError(self.reason)

    async def download_file(self, file_id: str) -> bytes:
        raise TelegramError(self.reason)


_fake = FakeTelegram()
_client: TelegramClient | None = None


def fake_telegram() -> FakeTelegram:
    return _fake


def get_telegram() -> TelegramClient:
    global _client
    if _client is not None:
        return _client
    s = get_settings()
    if s.telegram_provider == "fake":
        _client = _fake
    elif not s.telegram_provider or s.telegram_provider == "disabled":
        _client = DisabledTelegram("Telegram delivery is not configured.")
    elif s.telegram_provider == "telegram":
        try:
            _client = BotApiTelegram(s.telegram_bot_token, s.max_upload_mb * 1024 * 1024)
        except TelegramError as exc:
            _client = DisabledTelegram(str(exc))
    else:
        _client = DisabledTelegram(f"Unknown TELEGRAM_PROVIDER '{s.telegram_provider}' (use 'fake' or 'telegram').")
    return _client


def set_telegram(client: TelegramClient | None) -> None:
    """Tests / shutdown: swap or forget the active client."""
    global _client
    _client = client


def is_fake() -> bool:
    settings = get_settings()
    return current_workspace() == 1 and settings.telegram_simulator_enabled and settings.telegram_provider == "fake"
