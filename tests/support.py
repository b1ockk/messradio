"""Shared fixtures for watcher tests."""

import asyncio

from messradio.config import ChainConfig
from messradio.models import OnChainMessage, TransactionView
from messradio.text import TextPolicy

SENDER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
RECIPIENT = "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
POLICY = TextPolicy()


def make_tx(
    data: bytes,
    *,
    to: str | None = RECIPIENT,
    tx_hash: str = "0x" + "ab" * 32,
    block_number: int = 1,
    sender: str = SENDER,
) -> TransactionView:
    """Build a transaction view with anvil's default sender."""
    return TransactionView(
        tx_hash=tx_hash,
        sender=sender,
        to=to,
        input=data,
        block_number=block_number,
    )


class ListSink:
    """Collect emitted messages in memory."""

    def __init__(self) -> None:
        self.items: list[OnChainMessage] = []

    async def emit(self, message: OnChainMessage) -> None:
        self.items.append(message)


class FakeChain:
    """In-memory chain client with a fake ``newHeads`` queue."""

    def __init__(self) -> None:
        self.head = 0
        self.blocks: dict[int, tuple[TransactionView, ...]] = {}
        self.code: set[str] = set()
        self.subscribed = False
        self._heads: asyncio.Queue[int] = asyncio.Queue()

    async def latest_block(self) -> int:
        return self.head

    async def get_block(self, number: int) -> tuple[TransactionView, ...]:
        return self.blocks[number]

    async def has_code(self, address: str) -> bool:
        return address.lower() in self.code

    async def subscribe_new_heads(self) -> None:
        """Mark the fake subscription as active."""
        self.subscribed = True

    async def next_head(self) -> int:
        """Wait for a height pushed by ``push_head``."""
        return await self._heads.get()

    def push_head(self, number: int) -> None:
        """Deliver one ``newHeads`` height without moving ``latest_block``."""
        self._heads.put_nowait(number)

    async def aclose(self) -> None:
        return None


def chain(name: str = "anvil", start_block: int | None = None) -> ChainConfig:
    """Build a chain config that is not dialed."""
    return ChainConfig(name=name, rpc_url="ws://127.0.0.1:8545", start_block=start_block)


async def wait_until(predicate, timeout: float = 2.0) -> None:
    """Poll ``predicate`` until it returns true or ``timeout`` seconds pass."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was not met")
