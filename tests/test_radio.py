"""Tests for the multi-chain follower."""

import asyncio
import logging

from eth_abi.abi import encode

from messradio.radio import Radio
from messradio.strategies import build_detector
from tests.support import POLICY, RECIPIENT, FakeChain, ListSink, chain, make_tx, wait_until


def _radio(bindings, sink, *, requires_eoa: bool = True, reconnect: float = 0.05) -> Radio:
    return Radio(
        bindings,
        build_detector(("plaintext", "abi_string"), POLICY),
        sink,
        reconnect_seconds=reconnect,
        plaintext_requires_eoa=requires_eoa,
    )


def test_consume_keeps_plaintext_and_abi_but_not_normal_calls() -> None:
    async def scenario() -> None:
        client = FakeChain()
        sink = ListSink()
        radio = _radio([(chain(), client)], sink)
        plain = make_tx("gm from b1ockk messradio".encode(), tx_hash="0x" + "01" * 32, block_number=1)
        transfer = make_tx(
            bytes.fromhex("a9059cbb") + encode(["address", "uint256"], [RECIPIENT, 1]),
            tx_hash="0x" + "02" * 32,
            block_number=1,
        )
        empty = make_tx(b"", tx_hash="0x" + "03" * 32, block_number=1)
        abi = make_tx(
            b"\x11\x22\x33\x44" + encode(["string"], ["hello abi from b1ockk messradio"]),
            tx_hash="0x" + "04" * 32,
            block_number=1,
        )
        client.blocks[1] = (plain, transfer, empty, abi)
        client.head = 1

        cursor = await radio.consume_new_blocks(chain(), client, cursor=0)

        assert cursor == 1
        assert [(item.kind, item.text) for item in sink.items] == [
            ("plaintext", "gm from b1ockk messradio"),
            ("abi_string", "hello abi from b1ockk messradio"),
        ]

    asyncio.run(scenario())


def test_plaintext_to_contract_is_dropped_until_the_gate_is_off() -> None:
    async def scenario() -> None:
        client = FakeChain()
        client.code.add(RECIPIENT.lower())
        client.blocks[1] = (
            make_tx("gm from b1ockk messradio".encode(), tx_hash="0x" + "11" * 32),
            make_tx(
                b"\x11\x22\x33\x44" + encode(["string"], ["board message from messradio"]),
                tx_hash="0x" + "22" * 32,
            ),
        )
        client.head = 1
        gated = ListSink()
        radio = _radio([(chain(), client)], gated, requires_eoa=True)
        await radio.consume_new_blocks(chain(), client, cursor=0)
        assert [(item.kind, item.text) for item in gated.items] == [("abi_string", "board message from messradio")]

        opened = ListSink()
        radio_open = _radio([(chain(), client)], opened, requires_eoa=False)
        await radio_open.consume_new_blocks(chain(), client, cursor=0)
        assert [item.kind for item in opened.items] == ["plaintext", "abi_string"]

    asyncio.run(scenario())


def test_reorg_does_not_print_the_same_hash_twice() -> None:
    async def scenario() -> None:
        client = FakeChain()
        sink = ListSink()
        radio = _radio([(chain(), client)], sink)
        client.blocks[1] = (make_tx("gm from b1ockk messradio".encode(), tx_hash="0x" + "33" * 32),)
        client.head = 1
        cursor = await radio.consume_new_blocks(chain(), client, cursor=0)
        client.head = 0
        cursor = await radio.consume_new_blocks(chain(), client, cursor)
        client.head = 1
        cursor = await radio.consume_new_blocks(chain(), client, cursor)
        assert cursor == 1
        assert [item.text for item in sink.items] == ["gm from b1ockk messradio"]

    asyncio.run(scenario())


def test_start_block_skips_earlier_blocks() -> None:
    async def scenario() -> None:
        client = FakeChain()
        sink = ListSink()
        selected = chain(start_block=2)
        radio = _radio([(selected, client)], sink)
        client.head = 2
        client.blocks[1] = (
            make_tx("old memo from b1ockk radio".encode(), tx_hash="0x" + "44" * 32, block_number=1),
        )
        client.blocks[2] = (
            make_tx("new memo from b1ockk radio".encode(), tx_hash="0x" + "55" * 32, block_number=2),
        )
        cursor = await radio.opening_cursor(selected, client)
        cursor = await radio.consume_new_blocks(selected, client, cursor)
        assert cursor == 2
        assert [item.text for item in sink.items] == ["new memo from b1ockk radio"]

    asyncio.run(scenario())


def test_run_skips_history_and_prints_only_new_blocks() -> None:
    async def scenario() -> None:
        client = FakeChain()
        sink = ListSink()
        radio = _radio([(chain(), client)], sink, reconnect=0.05)
        client.head = 1
        client.blocks[1] = (
            make_tx("old memo from b1ockk radio".encode(), tx_hash="0x" + "66" * 32, block_number=1),
        )
        stop = asyncio.Event()
        ready = asyncio.Event()
        task = asyncio.create_task(radio.run(stop, on_ready=lambda _name, _head: ready.set()))
        await asyncio.wait_for(ready.wait(), 2)
        await asyncio.sleep(0.2)
        assert client.subscribed
        assert sink.items == []

        client.blocks[2] = (
            make_tx("new memo from b1ockk radio".encode(), tx_hash="0x" + "77" * 32, block_number=2),
        )
        client.push_head(2)
        await wait_until(lambda: len(sink.items) == 1)
        stop.set()
        await task
        assert [item.text for item in sink.items] == ["new memo from b1ockk radio"]

    asyncio.run(scenario())


def test_failed_emit_is_retried_on_the_next_pass() -> None:
    async def scenario() -> None:
        client = FakeChain()
        sink = _FlakySink()
        radio = _radio([(chain(), client)], sink)
        client.blocks[1] = (make_tx("gm from b1ockk messradio".encode(), tx_hash="0x" + "99" * 32),)
        client.head = 1
        try:
            await radio.consume_new_blocks(chain(), client, 0)
        except RuntimeError as exc:
            assert str(exc) == "disk"
        else:
            raise AssertionError("expected the first emit to fail")

        await radio.consume_new_blocks(chain(), client, 0)
        assert [item.text for item in sink.items] == ["gm from b1ockk messradio"]

    asyncio.run(scenario())


def test_one_chain_error_does_not_stop_the_other() -> None:
    async def scenario() -> None:
        good = FakeChain()
        bad = _BoomChain()
        sink = ListSink()
        radio = _radio([(chain("good"), good), (chain("bad"), bad)], sink, reconnect=0.05)
        stop = asyncio.Event()
        ready = asyncio.Event()

        def on_ready(name: str, _head: int) -> None:
            if name == "good":
                ready.set()

        task = asyncio.create_task(radio.run(stop, on_ready=on_ready))
        await asyncio.wait_for(ready.wait(), 2)
        good.blocks[1] = (make_tx("alive message from messradio".encode(), tx_hash="0x" + "88" * 32),)
        good.push_head(1)
        await wait_until(lambda: [item.text for item in sink.items] == ["alive message from messradio"])
        stop.set()
        await task

    log = logging.getLogger("messradio.radio")
    previous = log.level
    log.setLevel(logging.CRITICAL)
    try:
        asyncio.run(scenario())
    finally:
        log.setLevel(previous)


def test_block_height_is_logged_once_per_cooldown(caplog) -> None:
    async def scenario() -> None:
        client = FakeChain()
        sink = ListSink()
        now = {"t": 0.0}
        radio = Radio(
            [(chain(), client)],
            build_detector(("plaintext",), POLICY),
            sink,
            reconnect_seconds=0.05,
            plaintext_requires_eoa=False,
            height_interval=10,
            clock=lambda: now["t"],
        )
        client.blocks[1] = (make_tx(b"one message from messradio", tx_hash="0x" + "01" * 32, block_number=1),)
        client.blocks[2] = (make_tx(b"two message from messradio", tx_hash="0x" + "02" * 32, block_number=2),)
        client.blocks[3] = (make_tx(b"three message from messradio", tx_hash="0x" + "03" * 32, block_number=3),)
        with caplog.at_level(logging.INFO, logger="messradio.radio"):
            await radio.advance_to(chain(), client, 0, 1)
            await radio.advance_to(chain(), client, 1, 2)
            now["t"] = 10
            await radio.advance_to(chain(), client, 2, 3)
        assert [item.text for item in sink.items] == [
            "one message from messradio",
            "two message from messradio",
            "three message from messradio",
        ]

    asyncio.run(scenario())
    heights = [record.message for record in caplog.records if record.message.startswith("chain anvil block ")]
    assert heights == ["chain anvil block 1", "chain anvil block 3"]


class _BoomChain(FakeChain):
    """RPC client whose head lookup always fails."""

    async def latest_block(self) -> int:
        raise RuntimeError("rpc down")


class _FlakySink(ListSink):
    """Fail the first emit, then record messages."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    async def emit(self, message) -> None:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("disk")
        await super().emit(message)
