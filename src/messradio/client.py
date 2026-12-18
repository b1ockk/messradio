"""Websocket access used by the block follower."""

import asyncio
import logging
from collections.abc import Mapping
from typing import Any, Protocol, cast

from web3 import AsyncWeb3, Web3, WebSocketProvider
from web3.middleware import ExtraDataToPOAMiddleware
from web3.utils.subscriptions import NewHeadsSubscription

from messradio.models import TransactionView

logger = logging.getLogger(__name__)

# websockets defaults to 1 MiB. A full Ethereum block can be larger than that.
WS_MAX_MESSAGE_BYTES = 32 * 1024 * 1024


class ChainClient(Protocol):
    """The websocket calls the follower needs from one chain."""

    async def latest_block(self) -> int:
        """Return the current head height."""
        ...

    async def get_block(self, number: int) -> tuple[TransactionView, ...]:
        """Return every transaction in block ``number``."""
        ...

    async def has_code(self, address: str) -> bool:
        """Return True when ``address`` has contract code."""
        ...

    async def subscribe_new_heads(self) -> None:
        """Open the socket and subscribe to ``newHeads``."""
        ...

    async def next_head(self) -> int:
        """Wait for the next subscribed block number."""
        ...

    async def aclose(self) -> None:
        """Close the websocket."""
        ...


class Web3ChainClient:
    """``ChainClient`` backed by a web3.py websocket.

    ``newHeads`` carries the block header only.
    Transaction input is loaded with ``eth_getBlockByNumber`` on the same socket.
    """

    def __init__(self, rpc_url: str) -> None:
        self._rpc_url = rpc_url
        self._w3: AsyncWeb3[WebSocketProvider] | None = None
        self._provider: WebSocketProvider | None = None
        self._handler_task: asyncio.Task[None] | None = None
        self._heads: asyncio.Queue[int] = asyncio.Queue()
        self._code: dict[str, bool] = {}

    @classmethod
    def connect(cls, rpc_url: str) -> "Web3ChainClient":
        """Build a client. The socket opens in ``subscribe_new_heads``."""
        return cls(rpc_url)

    def _provider_for_url(self) -> WebSocketProvider:
        """Build the provider. The socket stays closed until connect."""
        return WebSocketProvider(
            self._rpc_url,
            websocket_kwargs={"max_size": WS_MAX_MESSAGE_BYTES},
            max_connection_retries=1,
            request_timeout=30,
        )

    async def subscribe_new_heads(self) -> None:
        """Connect, then subscribe to ``newHeads``.

        A previous socket is closed first.
        Heads that belonged to that socket are dropped.
        """
        await self._reset_session()
        _drain_queue(self._heads)

        # The handler only enqueues the height. Block reads happen outside it.
        subscription = NewHeadsSubscription(
            label="messradio-new-heads",
            handler=self._on_head,
            parallelize=False,
        )
        await self._w3_or_raise().subscription_manager.subscribe(subscription)
        self._handler_task = asyncio.create_task(
            self._w3_or_raise().subscription_manager.handle_subscriptions(run_forever=True),
            name="messradio-new-heads",
        )

    async def next_head(self) -> int:
        """Return the next ``newHeads`` block number.

        A stopped listener raises ``ConnectionError``.
        """
        if self._handler_task is None:
            raise ConnectionError("websocket subscription is not started")

        head_task = asyncio.create_task(self._heads.get())
        try:
            done, _pending = await asyncio.wait(
                {head_task, self._handler_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
        except asyncio.CancelledError:
            head_task.cancel()
            raise

        # Keep a queued height even when the listener stops at the same time.
        if head_task in done:
            return head_task.result()

        head_task.cancel()
        error = self._handler_task.exception()
        raise ConnectionError("websocket subscription stopped") from error

    async def latest_block(self) -> int:
        """Return the current head height."""
        return int(await self._w3_or_raise().eth.block_number)

    async def get_block(self, number: int) -> tuple[TransactionView, ...]:
        """Return full transactions for one block."""
        block = await self._w3_or_raise().eth.get_block(number, full_transactions=True)

        # Header fields are optional in the type stubs.
        # full_transactions=True still returns tx objects at runtime.
        raw_number = block.get("number")
        raw_txs = block.get("transactions")
        if raw_number is None or raw_txs is None:
            raise RuntimeError(f"block {number} has no transaction list")

        block_number = int(raw_number)
        views: list[TransactionView] = []
        for tx in raw_txs:
            if isinstance(tx, (bytes, bytearray)):
                continue
            views.append(transaction_from_rpc(cast(Mapping[str, Any], tx), block_number))
        return tuple(views)

    async def has_code(self, address: str) -> bool:
        """Return True when ``address`` has code. Results are cached."""
        key = address.lower()
        cached = self._code.get(key)
        if cached is not None:
            return cached

        code = await self._w3_or_raise().eth.get_code(Web3.to_checksum_address(address))
        has_code = len(code) > 0
        self._code[key] = has_code
        return has_code

    async def aclose(self) -> None:
        """Stop the listener and close the socket."""
        await self._stop_handler()
        provider = self._provider
        self._provider = None
        self._w3 = None
        if provider is None:
            return
        try:
            await provider.disconnect()
        except Exception:
            logger.debug("websocket close failed", exc_info=True)

    async def _on_head(self, context: Any) -> None:
        """Queue one subscribed block height."""
        await self._heads.put(block_number_from_head(context.result))

    async def _reset_session(self) -> None:
        """Replace the socket with a new connection."""
        await self._stop_handler()
        if self._provider is not None:
            try:
                await self._provider.disconnect()
            except Exception:
                logger.debug("websocket close failed", exc_info=True)
            self._provider = None
            self._w3 = None

        # One attempt here. The follower owns the longer reconnect delay.
        provider = self._provider_for_url()
        w3 = AsyncWeb3(provider)
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
        await provider.connect()
        self._provider = provider
        self._w3 = w3
        self._code.clear()

    async def _stop_handler(self) -> None:
        """Cancel the subscription handler task."""
        task = self._handler_task
        self._handler_task = None
        if task is None:
            return
        if not task.done():
            task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            return

    def _w3_or_raise(self) -> AsyncWeb3[WebSocketProvider]:
        if self._w3 is None:
            raise ConnectionError("websocket is not connected")
        return self._w3


def block_number_from_head(header: Mapping[str, Any]) -> int:
    """Return the block height from a ``newHeads`` header."""
    number = header["number"]
    if isinstance(number, bool) or number is None:
        raise TypeError("block number is missing")
    if isinstance(number, int):
        return number
    if isinstance(number, str):
        base = 16 if number.startswith(("0x", "0X")) else 10
        return int(number, base)
    if isinstance(number, (bytes, bytearray)):
        return int.from_bytes(number, "big")
    raise TypeError("block number is missing")


def transaction_from_rpc(raw: Mapping[str, Any], block_number: int) -> TransactionView:
    """Normalize one RPC transaction object."""
    sender = Web3.to_checksum_address(raw["from"])
    recipient = _address_or_none(raw.get("to"))
    return TransactionView(
        tx_hash=_as_hex(raw["hash"]),
        sender=sender,
        to=recipient,
        input=_as_bytes(raw.get("input", raw.get("data", b""))),
        block_number=block_number,
    )


def _drain_queue(queue: asyncio.Queue[int]) -> None:
    """Remove heights left from an older socket."""
    while True:
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            return


def _address_or_none(value: object) -> str | None:
    """Return a checksum address, or None for contract creation."""
    if value in (None, "", "0x"):
        return None
    if not isinstance(value, str):
        raise TypeError("transaction to must be a string or null")
    return Web3.to_checksum_address(value)


def _as_bytes(value: object) -> bytes:
    """Accept hex text or bytes-like RPC input."""
    if isinstance(value, str):
        return bytes.fromhex(value.removeprefix("0x"))
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    raise TypeError("transaction input must be hex or bytes")


def _as_hex(value: object) -> str:
    """Return a 0x-prefixed hex string."""
    if isinstance(value, str):
        return value if value.startswith("0x") else "0x" + value
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex()
    raise TypeError("transaction hash must be hex or bytes")
