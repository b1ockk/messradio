"""Follow new blocks on one or more websockets and emit text messages."""

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from typing import Protocol, TextIO

from messradio.client import ChainClient
from messradio.config import ChainConfig
from messradio.format import format_message
from messradio.models import OnChainMessage, TransactionView
from messradio.strategies import Detector

logger = logging.getLogger(__name__)

ReadyCallback = Callable[[str, int], None]
Clock = Callable[[], float]
HEIGHT_LOG_INTERVAL = 10.0


class HeightGate:
    """Log one chain height, then ignore that chain until the interval elapses.

    The next new block after the quiet period is the one that is printed.
    """

    def __init__(self, interval: float = HEIGHT_LOG_INTERVAL, clock: Clock | None = None) -> None:
        self._interval = interval
        self._clock = time.monotonic if clock is None else clock
        self._ready_at: dict[str, float] = {}

    def observe(self, chain: str, height: int) -> None:
        """Log ``height`` when this chain is out of cooldown."""
        now = self._clock()
        if now < self._ready_at.get(chain, 0.0):
            return
        self._ready_at[chain] = now + self._interval
        logger.info("chain %s block %s", chain, height)


class MessageSink(Protocol):
    """Where a detected message is delivered."""

    async def emit(self, message: OnChainMessage) -> None:
        """Deliver one message."""
        ...


class FanoutSink:
    """Deliver one memo to every child sink, in order."""

    def __init__(self, sinks: list[MessageSink]) -> None:
        self._sinks = list(sinks)

    async def emit(self, message: OnChainMessage) -> None:
        """Emit to each sink. The first failure stops the rest."""
        for sink in self._sinks:
            await sink.emit(message)


class StreamSink:
    """Write each message to a text stream and flush it."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    async def emit(self, message: OnChainMessage) -> None:
        """Write the two-line message format."""
        self._stream.write(format_message(message))
        self._stream.flush()


class Radio:
    """Subscribe to ``newHeads`` and print memos from those blocks.

    The opening cursor is the head after the subscription starts.
    Blocks at or below that cursor are skipped.
    Set ``ChainConfig.start_block`` to replay from an inclusive height.
    A lower head rewinds the cursor. Seen transaction hashes are not printed twice.
    """

    def __init__(
        self,
        bindings: Sequence[tuple[ChainConfig, ChainClient]],
        detector: Detector,
        sink: MessageSink,
        *,
        reconnect_seconds: float,
        plaintext_requires_eoa: bool,
        seen_limit: int = 10_000,
        height_interval: float = HEIGHT_LOG_INTERVAL,
        clock: Clock | None = None,
    ) -> None:
        self._bindings = list(bindings)
        self._detector = detector
        self._sink = sink
        self._reconnect_seconds = reconnect_seconds
        self._plaintext_requires_eoa = plaintext_requires_eoa
        self._seen_limit = seen_limit
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._heights = HeightGate(interval=height_interval, clock=clock)

    async def run(self, stop: asyncio.Event, on_ready: ReadyCallback | None = None) -> None:
        """Follow every chain until ``stop`` is set.

        One chain's websocket error is logged and retried.
        The other chains keep running.
        """
        async with asyncio.TaskGroup() as group:
            for chain, client in self._bindings:
                group.create_task(self._run_chain(chain, client, stop, on_ready))

    async def opening_cursor(self, chain: ChainConfig, client: ChainClient) -> int:
        """Return the last block that should not be scanned.

        The next consumed block is this value plus 1.
        """
        if chain.start_block is None:
            return await client.latest_block()
        return chain.start_block - 1

    async def consume_new_blocks(
        self,
        chain: ChainConfig,
        client: ChainClient,
        cursor: int,
        stop: asyncio.Event | None = None,
    ) -> int:
        """Read the head once and scan blocks above ``cursor``.

        When the head is below ``cursor``, the canonical chain moved back.
        The cursor is rewound to that head.
        """
        if stop is not None and stop.is_set():
            return cursor
        head = await client.latest_block()
        return await self.advance_to(chain, client, cursor, head, stop)

    async def advance_to(
        self,
        chain: ChainConfig,
        client: ChainClient,
        cursor: int,
        head: int,
        stop: asyncio.Event | None = None,
    ) -> int:
        """Scan every block from ``cursor + 1`` through ``head``.

        A lower ``head`` rewinds the cursor and does not scan backward.
        The next higher head scans the new canonical blocks.
        """
        if stop is not None and stop.is_set():
            return cursor

        # A lower head is a reorg. Replay starts on the next higher notification.
        if head < cursor:
            return head

        opened = cursor
        while cursor < head and (stop is None or not stop.is_set()):
            number = cursor + 1
            transactions = await client.get_block(number)
            for tx in transactions:
                await self._emit_if_message(chain, client, tx)
            cursor = number
        if cursor > opened:
            self._heights.observe(chain.name, cursor)
        return cursor

    async def _run_chain(
        self,
        chain: ChainConfig,
        client: ChainClient,
        stop: asyncio.Event,
        on_ready: ReadyCallback | None,
    ) -> None:
        """Listen to ``newHeads`` until ``stop`` is set."""
        cursor: int | None = None
        announced = False
        while not stop.is_set():
            try:
                # Subscribe before reading the head so a block mined after that read is queued.
                await client.subscribe_new_heads()
                if cursor is None:
                    cursor = await self.opening_cursor(chain, client)
                    if on_ready is not None and not announced:
                        on_ready(chain.name, cursor)
                        announced = True
                else:
                    cursor = await self.consume_new_blocks(chain, client, cursor, stop)

                while not stop.is_set():
                    head = await self._wait_head(client, stop)
                    if head is None:
                        return
                    cursor = await self.advance_to(chain, client, cursor, head, stop)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("chain %s websocket failed", chain.name)
                await self._sleep(stop)

    async def _wait_head(self, client: ChainClient, stop: asyncio.Event) -> int | None:
        """Return the next head, or None when ``stop`` is set."""
        if stop.is_set():
            return None

        head_task = asyncio.create_task(client.next_head())
        stop_task = asyncio.create_task(stop.wait())
        await asyncio.wait({head_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)

        # A height that already arrived is processed before shutdown.
        if head_task.done() and not head_task.cancelled():
            if not stop_task.done():
                stop_task.cancel()
            return head_task.result()

        head_task.cancel()
        try:
            await head_task
        except (asyncio.CancelledError, Exception):
            return None
        return None

    async def _emit_if_message(
        self,
        chain: ChainConfig,
        client: ChainClient,
        tx: TransactionView,
    ) -> None:
        """Classify one transaction and emit the first matching memo."""
        found = self._detector.detect(tx)
        if found is None:
            return

        # Plaintext memos are sent to accounts with no code.
        if found.kind == "plaintext" and self._plaintext_requires_eoa:
            if tx.to is None or await client.has_code(tx.to):
                return

        message = OnChainMessage(
            chain=chain.name,
            block_number=tx.block_number,
            tx_hash=tx.tx_hash,
            sender=tx.sender,
            to=tx.to,
            text=found.text,
            kind=found.kind,
        )
        key = f"{chain.name}:{tx.tx_hash}"

        # Claim first so a replayed block does not print the same hash twice.
        if not self._claim(key):
            return
        try:
            await self._sink.emit(message)
        except Exception:
            self._forget(key)
            raise

    async def _sleep(self, stop: asyncio.Event) -> None:
        """Wait before reconnecting, or return early when ``stop`` is set."""
        try:
            await asyncio.wait_for(stop.wait(), self._reconnect_seconds)
        except TimeoutError:
            return

    def _claim(self, key: str) -> bool:
        """Return False when ``key`` was already emitted."""
        if key in self._seen:
            return False
        self._seen[key] = None
        while len(self._seen) > self._seen_limit:
            self._seen.popitem(last=False)
        return True

    def _forget(self, key: str) -> None:
        """Allow a failed emit to be tried again."""
        self._seen.pop(key, None)
