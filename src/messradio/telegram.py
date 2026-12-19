"""Send detected memos to one Telegram forum topic."""

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from telegram import Bot
from telegram.constants import ParseMode

from messradio.models import OnChainMessage

logger = logging.getLogger(__name__)

TOKEN_ENV = "TELEGRAM_NOTIFIER_BOT_TOKEN"
CHAT_ENV = "TELEGRAM_CHAT_ID"
THREAD_ENV = "TELEGRAM_MESSAGE_THREAD_ID"
TELEGRAM_TEXT_LIMIT = 4000
_HEADER = "💬 *Onchain message:*\n\n"
_URL_ONLY = re.compile(r"https?://\S+", re.IGNORECASE)
_ZH_SENTENCE_PUNCT = set("。，；")
_SCAM_PHRASE = "we never ask for keys"
_KEYWORD_NOISE = (
    "foundforyou.eth",
    "foundinthepocket",
    "foundinpocket",
    "notice6428",
    "airdrop",
)
_FENCE = 8
_MD_SPECIAL = set("_*[]()~`>#+-=|{}.!")

# Chain name -> explorer origin. Local test chains are absent on purpose.
_EXPLORERS: dict[str, str] = {
    "ethereum": "https://etherscan.io",
    "eth": "https://etherscan.io",
    "sepolia": "https://sepolia.etherscan.io",
    "holesky": "https://holesky.etherscan.io",
    "arbitrum": "https://arbiscan.io",
    "arb": "https://arbiscan.io",
    "arbitrum-sepolia": "https://sepolia.arbiscan.io",
    "base": "https://basescan.org",
    "base-sepolia": "https://sepolia.basescan.org",
    "optimism": "https://optimistic.etherscan.io",
    "op": "https://optimistic.etherscan.io",
    "optimism-sepolia": "https://sepolia-optimism.etherscan.io",
    "polygon": "https://polygonscan.com",
    "bsc": "https://bscscan.com",
    "bnb": "https://bscscan.com",
    "avalanche": "https://snowscan.xyz",
    "avax": "https://snowscan.xyz",
    "pulsechain": "https://scan.pulsechain.com",
    "pulse": "https://scan.pulsechain.com",
    "linea": "https://lineascan.build",
    "scroll": "https://scrollscan.com",
    "zksync": "https://explorer.zksync.io",
    "gnosis": "https://gnosisscan.io",
}


@dataclass(frozen=True, slots=True)
class TelegramSettings:
    """Notifier bot, supergroup, and optional forum topic."""

    token: str
    chat_id: int
    message_thread_id: int | None


class TelegramSender(Protocol):
    """One delivery call to Telegram."""

    async def send(self, text: str) -> None:
        """Send one text chunk."""

    async def aclose(self) -> None:
        """Close the underlying HTTP session."""


class TelegramSink:
    """Format a memo and hand it to a sender.

    A send failure is logged. The watcher keeps running.
    """

    def __init__(self, sender: TelegramSender) -> None:
        self._sender = sender

    async def emit(self, message: OnChainMessage) -> None:
        """Send the formatted memo, split at the Telegram size limit.

        Noise stays on the local printer and is not sent.
        """
        if is_telegram_noise(message.text):
            return
        try:
            for part in format_telegram_parts(message):
                await self._sender.send(part)
        except Exception:
            logger.exception("telegram send failed tx=%s", message.tx_hash)


class PtbTelegramSender:
    """``python-telegram-bot`` sender for one chat or forum topic."""

    def __init__(self, bot: Bot, chat_id: int, message_thread_id: int | None) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._message_thread_id = message_thread_id
        self._ready = False

    @classmethod
    def from_token(cls, settings: TelegramSettings) -> "PtbTelegramSender":
        """Build a sender from notifier settings."""
        return cls(Bot(settings.token), settings.chat_id, settings.message_thread_id)

    async def send(self, text: str) -> None:
        """Send ``text`` into the configured topic."""
        if not self._ready:
            await self._bot.initialize()
            self._ready = True
        # Omit the topic id to post in the group's general chat.
        if self._message_thread_id is None:
            await self._bot.send_message(
                chat_id=self._chat_id,
                text=text,
                parse_mode=ParseMode.MARKDOWN_V2,
                disable_web_page_preview=True,
            )
            return
        await self._bot.send_message(
            chat_id=self._chat_id,
            text=text,
            message_thread_id=self._message_thread_id,
            parse_mode=ParseMode.MARKDOWN_V2,
            disable_web_page_preview=True,
        )

    async def aclose(self) -> None:
        """Shut down the bot HTTP client."""
        if not self._ready:
            return
        await self._bot.shutdown()
        self._ready = False


def telegram_settings_from_env(env: Mapping[str, str]) -> TelegramSettings | None:
    """Read notifier settings from the environment.

    All values empty means Telegram is off.
    Token and chat id must be set together. Topic id is optional.
    """
    token = env.get(TOKEN_ENV, "").strip()
    chat = env.get(CHAT_ENV, "").strip()
    thread = env.get(THREAD_ENV, "").strip()
    if not token and not chat and not thread:
        return None
    if not token or not chat:
        raise ValueError("set TELEGRAM_NOTIFIER_BOT_TOKEN and TELEGRAM_CHAT_ID together")

    # Chat ids for supergroups are negative integers.
    try:
        chat_id = int(chat)
    except ValueError as exc:
        raise ValueError("TELEGRAM_CHAT_ID must be an integer") from exc
    return TelegramSettings(
        token=token,
        chat_id=chat_id,
        message_thread_id=_thread_from_env(thread),
    )


def _thread_from_env(thread: str) -> int | None:
    """Return a topic id, or None when the env value is empty."""
    if not thread:
        return None
    try:
        return int(thread)
    except ValueError as exc:
        raise ValueError("TELEGRAM_MESSAGE_THREAD_ID must be an integer") from exc


def is_telegram_noise(text: str) -> bool:
    """Return True when a memo should stay off Telegram.

    A lone URL, an ``ipfs`` reference, the pocket keywords, the known scam sentence, and text
    with no sentence punctuation are noise. English text is noise only when
    every ``.``, ``,``, and ``;`` lacks a following space. One spaced mark
    is enough. Chinese punctuation needs no space.
    """
    stripped = text.strip()
    if not stripped:
        return True
    if _is_only_url(stripped):
        return True
    folded = stripped.casefold()
    if "ipfs" in folded or _SCAM_PHRASE in folded or any(word in folded for word in _KEYWORD_NOISE):
        return True
    return not _has_sentence_punctuation(stripped)


def _is_only_url(text: str) -> bool:
    """Return True when the whole memo is one http(s) URL."""
    return _URL_ONLY.fullmatch(text.strip("\"'<>")) is not None


def _has_sentence_punctuation(text: str) -> bool:
    """Return True when the memo reads as a sentence.

    Chinese marks count on their own. English marks fail only when none of
    them is followed by a space.
    """
    for index, char in enumerate(text):
        if char in _ZH_SENTENCE_PUNCT:
            return True
        if char not in ".,;":
            continue
        following = text[index + 1] if index + 1 < len(text) else ""
        if following == " ":
            return True
    return False


def format_started(branch: str, commit: str, message: str, chains: Sequence[str]) -> str:
    """Markdown notice sent when the watcher starts."""
    body = message.strip() or "unknown"
    if len(body) > 500:
        body = body[:500] + "..."
    chain_lines = "\n".join(f"• `{_escape_code(name)}`" for name in chains)
    return (
        "🚀 *messradio started*\n\n"
        f"Branch: `{_escape_code(branch)}`\n"
        f"Commit: `{_escape_code(commit)}`\n"
        f"```\n{_escape_code(body)}\n```\n\n"
        f"Chains:\n{chain_lines}"
    )


def format_stopped() -> str:
    """Markdown notice sent when the watcher stops."""
    return "🛑 *messradio stopped*"


def format_telegram_parts(message: OnChainMessage, limit: int = TELEGRAM_TEXT_LIMIT) -> tuple[str, ...]:
    """Render one memo as MarkdownV2 messages.

    The memo text sits in a code block.
    On a public chain, from, to, and tx are explorer links.
    """
    if limit < 1:
        raise ValueError("limit must be >= 1")
    meta = _meta(message)
    first_overhead = len(_HEADER) + _FENCE + 2 + len(meta)
    if first_overhead >= limit or _FENCE >= limit:
        raise ValueError("limit is too small for the telegram template")

    parts: list[str] = []
    rest = message.text
    first = True
    while first or rest:
        budget = limit - first_overhead if first else limit - _FENCE
        chunk, rest = _take(rest, budget)
        block = f"```\n{_escape_code(chunk)}\n```"
        if first:
            parts.append(f"{_HEADER}{block}\n\n{meta}")
            first = False
            continue
        parts.append(block)
    return tuple(parts)


def _meta(message: OnChainMessage) -> str:
    """From, to, network, and tx. Public chains link each value."""
    base = _EXPLORERS.get(message.chain.casefold())
    recipient = message.to if message.to else "none"
    return "\n".join(
        (
            f"📤 From: {_value(message.sender, _address_url(base, message.sender))}",
            f"📥 To: {_value(recipient, _address_url(base, message.to))}",
            f"🌐 Network: {_escape_md(message.chain)}",
            f"🔗 Tx: {_value(message.tx_hash, _tx_url(base, message.tx_hash))}",
        )
    )


def _address_url(base: str | None, address: str | None) -> str | None:
    """Address page for a public chain. Local chains and empty recipients have none."""
    if base is None or not address:
        return None
    return f"{base}/address/{address}"


def _tx_url(base: str | None, tx_hash: str) -> str | None:
    """Transaction page for a public chain."""
    if base is None:
        return None
    return f"{base}/tx/{tx_hash}"


def _value(label: str, url: str | None) -> str:
    """Plain text on a test chain, a Markdown link on a public chain."""
    if url is None:
        return _escape_md(label)
    safe_url = url.replace("\\", "\\\\").replace(")", "\\)")
    return f"[{_escape_md(label)}]({safe_url})"


def _escape_md(text: str) -> str:
    """Escape MarkdownV2 characters outside code spans."""
    return "".join(f"\\{char}" if char in _MD_SPECIAL else char for char in text)


def _escape_code(text: str) -> str:
    """Escape the two characters Telegram still reads inside a code span."""
    return text.replace("\\", "\\\\").replace("`", "\\`")


def _take(text: str, budget: int) -> tuple[str, str]:
    """Take a prefix whose escaped form fits in ``budget`` characters."""
    size = min(len(text), budget)
    while size > 0 and len(_escape_code(text[:size])) > budget:
        size -= 1
    if text and size == 0:
        raise ValueError("limit is too small for the telegram template")
    return text[:size], text[size:]
