"""Command line entry point."""

import argparse
import asyncio
import logging
import signal
import sys
import tomllib
from pathlib import Path

from messradio.client import Web3ChainClient
from messradio.config import AppConfig, load_config
from messradio.radio import Radio, StreamSink
from messradio.strategies import build_detector

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> None:
    """Load config, follow the configured chains, and print memos."""
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    try:
        config = load_config(args.config)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    try:
        asyncio.run(_run(config))
    except KeyboardInterrupt:
        return


async def _run(config: AppConfig) -> None:
    """Connect every chain and run until SIGINT or SIGTERM."""
    stop = asyncio.Event()
    _install_stop_signals(stop)

    clients: list[Web3ChainClient] = []
    try:
        bindings = []
        for chain in config.chains:
            client = Web3ChainClient.connect(chain.rpc_url)
            clients.append(client)
            bindings.append((chain, client))
            logger.info("watching %s at %s", chain.name, chain.rpc_url)

        radio = Radio(
            bindings,
            build_detector(config.strategies, config.policy),
            StreamSink(sys.stdout),
            reconnect_seconds=config.reconnect_seconds,
            plaintext_requires_eoa=config.plaintext_requires_eoa,
        )
        await radio.run(stop, on_ready=_log_ready)
    finally:
        for client in clients:
            try:
                await client.aclose()
            except Exception:
                logger.exception("failed to close rpc")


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
