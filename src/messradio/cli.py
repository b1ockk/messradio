"""Command line entry point."""

import argparse
import asyncio
import logging
import os
import signal
import sys
import tomllib
from pathlib import Path

from dotenv import load_dotenv

from messradio.banner import print_banner
from messradio.client import Web3ChainClient
from messradio.config import AppConfig, load_config
from messradio.log import configure_logging, redact_secrets
from messradio.radio import FanoutSink, MessageSink, Radio, StreamSink
from messradio.revision import read_revision
from messradio.strategies import build_detector
from messradio.telegram import (
    PtbTelegramSender,
    TelegramSender,
    TelegramSettings,
    TelegramSink,
    format_started,
    format_stopped,
    telegram_settings_from_env,
)

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> None:
    """Load config, follow the configured chains, and print memos."""
    load_dotenv()
    args = _parse_args(argv)
    print_banner()
    configure_logging()
    try:
        config = load_config(args.config)
        telegram = telegram_settings_from_env(os.environ)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"config error: {redact_secrets(str(exc))}", file=sys.stderr)
        raise SystemExit(2) from exc

    try:
        asyncio.run(_run(config, telegram))
    except KeyboardInterrupt:
        return


async def _run(config: AppConfig, telegram: TelegramSettings | None) -> None:
    """Connect every chain and run until SIGINT or SIGTERM."""
    stop = asyncio.Event()
    _install_stop_signals(stop)

    clients: list[Web3ChainClient] = []
    sender: TelegramSender | None = None
    try:
        bindings = []
        for chain in config.chains:
            client = Web3ChainClient.connect(chain.rpc_url)
            clients.append(client)
            bindings.append((chain, client))
            logger.info("watching %s", chain.name)

        sinks: list[MessageSink] = [StreamSink(sys.stdout)]
        if telegram is None:
            logger.info("telegram topic disabled")
        else:
            sender = PtbTelegramSender.from_token(telegram)
            sinks.append(TelegramSink(sender))
            logger.info("telegram topic enabled")
            revision = read_revision()
            await _notify(
                sender,
                format_started(
                    revision.branch,
                    revision.commit,
                    revision.message,
                    [chain.name for chain, _client in bindings],
                ),
            )

        radio = Radio(
            bindings,
            build_detector(config.strategies, config.policy),
            FanoutSink(sinks),
            reconnect_seconds=config.reconnect_seconds,
            plaintext_requires_eoa=config.plaintext_requires_eoa,
        )
        await radio.run(stop, on_ready=_log_ready)
    finally:
        if sender is not None:
            await _notify(sender, format_stopped())
            await sender.aclose()
        for client in clients:
            try:
                await client.aclose()
            except Exception:
                logger.exception("failed to close rpc")


async def _notify(sender: TelegramSender, text: str) -> None:
    """Send a status note. A Telegram error does not stop the watcher."""
    try:
        await sender.send(text)
    except Exception:
        logger.exception("telegram status send failed")


def _log_ready(name: str, cursor: int) -> None:
    """Log the block boundary used for one chain."""
    logger.info("chain %s caught up at block %s", name, cursor)


def _install_stop_signals(stop: asyncio.Event) -> None:
    """Ask the loop to stop on SIGINT and SIGTERM."""
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            return


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="messradio",
        description="Print on-chain text messages from new EVM blocks.",
    )
    parser.add_argument("--config", "-c", required=True, type=Path)
    return parser.parse_args(argv)
