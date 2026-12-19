"""Tests for Telegram topic delivery."""

import asyncio
import logging

import pytest

from messradio.models import OnChainMessage
from messradio.radio import FanoutSink
from telegram.constants import ParseMode

from messradio.telegram import (
    PtbTelegramSender,
    TelegramSink,
    format_started,
    is_telegram_noise,
    format_stopped,
    format_telegram_parts,
    telegram_settings_from_env,
)
from tests.support import SENDER


def test_empty_env_disables_telegram() -> None:
    assert telegram_settings_from_env({}) is None


def test_partial_env_is_rejected() -> None:
    with pytest.raises(ValueError, match="together"):
        telegram_settings_from_env({"TELEGRAM_NOTIFIER_BOT_TOKEN": "token"})


def test_chat_must_be_an_integer() -> None:
    with pytest.raises(ValueError, match="TELEGRAM_CHAT_ID"):
        telegram_settings_from_env(
            {
                "TELEGRAM_NOTIFIER_BOT_TOKEN": "token",
                "TELEGRAM_CHAT_ID": "group",
            }
        )


def test_settings_read_chat_and_topic() -> None:
    settings = telegram_settings_from_env(
        {
            "TELEGRAM_NOTIFIER_BOT_TOKEN": " token ",
            "TELEGRAM_CHAT_ID": "-100123",
            "TELEGRAM_MESSAGE_THREAD_ID": "42",
        }
    )
    assert settings is not None
    assert settings.token == "token"
    assert settings.chat_id == -100123
    assert settings.message_thread_id == 42


def test_empty_topic_sends_to_the_general_chat() -> None:
    settings = telegram_settings_from_env(
        {
            "TELEGRAM_NOTIFIER_BOT_TOKEN": "token",
            "TELEGRAM_CHAT_ID": "-100123",
        }
    )
    assert settings is not None
    assert settings.message_thread_id is None


def test_started_notice_lists_revision_and_chains() -> None:
    text = format_started("main", "abc123", "fix. radio", ("ethereum", "arbitrum-sepolia"))
    assert text.startswith("🚀 *messradio started*")
    assert "Branch: `main`" in text
    assert "Commit: `abc123`" in text
    assert "```\nfix. radio\n```" in text
    assert "• `ethereum`" in text
    assert "• `arbitrum-sepolia`" in text


def test_stopped_notice_is_a_short_line() -> None:
    assert format_stopped() == "🛑 *messradio stopped*"


def test_telegram_markdown_puts_the_memo_in_a_code_block() -> None:
    text = format_telegram_parts(_message("gm from b1ockk messradio"))[0]
    assert text.startswith("💬 *Onchain message:*\n\n```\ngm from b1ockk messradio\n```\n\n")
    assert f"📤 From: {SENDER}" in text
    assert f"📥 To: {SENDER}" in text
    assert "🌐 Network: anvil" in text
    assert "🔗 Tx: 0xabc" in text
    assert "](http" not in text
    assert "kind=" not in text


def test_telegram_markdown_keeps_punctuation_inside_the_code_block() -> None:
    text = format_telegram_parts(_message("a.b_c*d `e\\f"))[0]
    assert "```\na.b_c*d \\`e\\\\f\n```" in text


def test_known_chain_links_the_transaction() -> None:
    message = _message("hello")
    message = OnChainMessage(
        chain="arbitrum",
        block_number=message.block_number,
        tx_hash=message.tx_hash,
        sender=message.sender,
        to=message.to,
        text=message.text,
        kind=message.kind,
    )
    text = format_telegram_parts(message)[0]
    assert f"📤 From: [{SENDER}](https://arbiscan.io/address/{SENDER})" in text
    assert f"📥 To: [{SENDER}](https://arbiscan.io/address/{SENDER})" in text
    assert "🔗 Tx: [0xabc](https://arbiscan.io/tx/0xabc)" in text


def test_long_memo_is_split_without_breaking_markdown() -> None:
    body = "a.b_" * 200
    limit = 280
    parts = format_telegram_parts(_message(body), limit=limit)
    assert len(parts) > 1
    assert all(len(part) <= limit for part in parts)
    assert parts[0].startswith("💬 *Onchain message:*")
    assert "Onchain message" not in parts[1]
    recovered = "".join(part.split("```")[1].strip("\n") for part in parts)
    assert recovered == body


def test_sink_sends_the_memo_text() -> None:
    async def scenario() -> None:
        sender = _RecordingSender()
        sink = TelegramSink(sender)
        await sink.emit(_message("gm from b1ockk, messradio."))
        assert len(sender.texts) == 1
        assert "```\ngm from b1ockk, messradio.\n```" in sender.texts[0]
        assert "kind=" not in sender.texts[0]

    asyncio.run(scenario())


def test_sink_skips_noise_and_still_sends_a_sentence() -> None:
    samples = (
        "https://signalbound.art/.well-known/agents/4243.json",
        "0052cbc39678c3c2b2e05d25e4866ac820e4c815af68c58290471240f6b32a5112ca12122084b08bec8499a07b6e77e1f6f68130b93adce566ea1aadba1478544c67aba010",
        "=:THOR.RUJI:thor16xdvlzdp07hnsl4jd420arpnj0cyjs8d3x9c7c:168197799241/0/1:w1:20",
        "ipfs://bafybeicb5qcn7ekk6pungdvno57fz7cgu7knkaojyfadaheaw5uw242n6i",
        "We never ask for keys",
        "Please read this. We never ask for keys.",
        "Hello, visit FoundForYou.eth today.",
        "Hello, foundinthepocket today.",
        "Hello, Foundinpocket today.",
        "Hello, notice6428 today.",
        "Hello, Airdrop today.",
    )
    assert all(is_telegram_noise(sample) for sample in samples)
    assert is_telegram_noise("Hello,world")
    assert is_telegram_noise("See you.Later")
    assert is_telegram_noise("Done.")
    assert not is_telegram_noise("Hello, this is a real chain memo.")
    assert not is_telegram_noise("See you. Later")
    assert not is_telegram_noise("Hello,world. See the file.json later.")
    assert not is_telegram_noise("这是一条链上消息，请查收。")

    async def scenario() -> None:
        sender = _RecordingSender()
        sink = TelegramSink(sender)
        for sample in samples:
            await sink.emit(_message(sample))
        await sink.emit(_message("Hello, this is a real chain memo."))
        assert len(sender.texts) == 1
        assert "Hello, this is a real chain memo." in sender.texts[0]

    asyncio.run(scenario())


def test_sink_logs_and_does_not_raise_when_send_fails() -> None:
    async def scenario() -> None:
        sink = TelegramSink(_BoomSender())
        await sink.emit(_message("Hello, chain."))

    logging.getLogger("messradio.telegram").setLevel(logging.CRITICAL)
    asyncio.run(scenario())


def test_ptb_sender_targets_the_topic() -> None:
    async def scenario() -> None:
        bot = _RecordingBot()
        sender = PtbTelegramSender(bot, chat_id=-100123, message_thread_id=42)  # type: ignore[arg-type]
        await sender.send("hello topic")
        await sender.aclose()
        assert bot.calls == [
            {
                "chat_id": -100123,
                "text": "hello topic",
                "message_thread_id": 42,
                "parse_mode": ParseMode.MARKDOWN_V2,
                "disable_web_page_preview": True,
            }
        ]
        assert bot.initialized == 1
        assert bot.shutdowns == 1

    asyncio.run(scenario())


def test_fanout_delivers_to_each_sink() -> None:
    async def scenario() -> None:
        first = _RecordingSender()
        second = _RecordingSender()
        sink = FanoutSink([TelegramSink(first), TelegramSink(second)])
        await sink.emit(_message("Hello, chain."))
        assert first.texts and second.texts

    asyncio.run(scenario())


def _message(text: str) -> OnChainMessage:
    return OnChainMessage(
        chain="anvil",
        block_number=1,
        tx_hash="0xabc",
        sender=SENDER,
        to=SENDER,
        text=text,
        kind="plaintext",
    )


class _RecordingSender:
    def __init__(self) -> None:
        self.texts: list[str] = []

    async def send(self, text: str) -> None:
        self.texts.append(text)

    async def aclose(self) -> None:
        return None


class _BoomSender:
    async def send(self, text: str) -> None:
        raise RuntimeError("telegram down")

    async def aclose(self) -> None:
        return None


class _RecordingBot:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.initialized = 0
        self.shutdowns = 0

    async def initialize(self) -> None:
        self.initialized += 1

    async def shutdown(self) -> None:
        self.shutdowns += 1

    async def send_message(self, **kwargs: object) -> None:
        self.calls.append(kwargs)
