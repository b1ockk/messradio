"""Tests for RPC transaction normalization."""

from hexbytes import HexBytes

from messradio.client import block_number_from_head, transaction_from_rpc
from messradio.format import format_message
from messradio.models import OnChainMessage
from tests.support import RECIPIENT, SENDER


def test_hexbytes_input_and_hash_gain_0x_prefix() -> None:
    raw = {
        "hash": HexBytes(bytes.fromhex("ab" * 32)),
        "from": SENDER.lower(),
        "to": RECIPIENT.lower(),
        "input": HexBytes(b"gm"),
    }
    tx = transaction_from_rpc(raw, 3)
    assert tx.input == b"gm"
    assert tx.tx_hash == "0x" + "ab" * 32
    assert tx.sender == SENDER
    assert tx.to == RECIPIENT
    assert tx.block_number == 3


def test_hex_string_input_and_missing_data() -> None:
    raw = {
        "hash": "0x" + "11" * 32,
        "from": SENDER,
        "to": None,
        "data": "0x676d",
    }
    tx = transaction_from_rpc(raw, 1)
    assert tx.input == b"gm"
    assert tx.to is None


def test_block_number_from_head_accepts_int_and_hex() -> None:
    assert block_number_from_head({"number": 16}) == 16
    assert block_number_from_head({"number": "0x10"}) == 16
    assert block_number_from_head({"number": b"\x00\x10"}) == 16


def test_format_message_uses_two_lines() -> None:
    message = OnChainMessage(
        chain="anvil",
        block_number=1,
        tx_hash="0xabc",
        sender=SENDER,
        to=SENDER,
        text="gm from b1ockk messradio",
        kind="plaintext",
    )
    assert format_message(message) == (
        "[anvil] block=1 kind=plaintext "
        f"from={SENDER} to={SENDER} tx=0xabc\n"
        "gm from b1ockk messradio\n"
    )
