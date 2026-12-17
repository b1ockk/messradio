"""Tests for plaintext and ABI-string classification."""

from eth_abi.abi import encode

from messradio.strategies import AbiStringStrategy, Detector, PlaintextStrategy, build_detector
from messradio.text import TextPolicy
from tests.support import POLICY, RECIPIENT, make_tx


def test_plaintext_memo_matches() -> None:
    tx = make_tx("gm from b1ockk messradio".encode())
    assert PlaintextStrategy(POLICY).extract(tx) == "gm from b1ockk messradio"


def test_plaintext_ignores_inscriptions() -> None:
    payload = 'data:,{"p":"edmt","op":"emt-mint","tick":"enat"}'
    assert PlaintextStrategy(POLICY).extract(make_tx(payload.encode())) is None


def test_plaintext_ignores_empty_creation_and_abi() -> None:
    strategy = PlaintextStrategy(POLICY)
    assert strategy.extract(make_tx(b"")) is None
    assert strategy.extract(make_tx(b"hello", to=None)) is None
    assert strategy.extract(make_tx(_transfer_calldata())) is None


def test_abi_string_matches_one_string_argument() -> None:
    tx = make_tx(b"\x11\x22\x33\x44" + encode(["string"], ["hello abi from b1ockk messradio"]))
    assert AbiStringStrategy(POLICY).extract(tx) == "hello abi from b1ockk messradio"


def test_abi_string_rejects_extra_arguments_and_token_transfers() -> None:
    strategy = AbiStringStrategy(POLICY)
    two_strings = b"\x11\x22\x33\x44" + encode(["string", "string"], ["hello", "world"])
    string_and_uint = b"\x11\x22\x33\x44" + encode(["string", "uint256"], ["hello", 1])
    uint_then_string = b"\x11\x22\x33\x44" + encode(["uint256", "string"], [1, "hello"])
    assert strategy.extract(make_tx(two_strings)) is None
    assert strategy.extract(make_tx(string_and_uint)) is None
    assert strategy.extract(make_tx(uint_then_string)) is None
    assert strategy.extract(make_tx(_transfer_calldata())) is None
    assert strategy.extract(make_tx(b"gm from b1ockk messradio")) is None


def test_detector_labels_the_matching_strategy() -> None:
    detector = build_detector(("plaintext", "abi_string"), POLICY)
    plain = detector.detect(make_tx("gm from b1ockk messradio".encode(), tx_hash="0x" + "01" * 32))
    abi = detector.detect(
        make_tx(
            b"\x11\x22\x33\x44" + encode(["string"], ["hello abi from b1ockk messradio"]),
            tx_hash="0x" + "02" * 32,
        )
    )
    normal = detector.detect(make_tx(_transfer_calldata(), tx_hash="0x" + "03" * 32))
    assert plain is not None and plain.kind == "plaintext" and plain.text == "gm from b1ockk messradio"
    assert abi is not None and abi.kind == "abi_string" and abi.text == "hello abi from b1ockk messradio"
    assert normal is None


def test_disabled_strategy_does_not_match() -> None:
    detector = build_detector(("abi_string",), TextPolicy())
    assert detector.detect(make_tx("gm from b1ockk messradio".encode())) is None


def test_unknown_strategy_raises() -> None:
    try:
        build_detector(("nope",), POLICY)
    except ValueError as exc:
        assert "nope" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_detector_can_take_an_explicit_list() -> None:
    detector = Detector([PlaintextStrategy(POLICY)])
    found = detector.detect(make_tx("gm from b1ockk messradio".encode()))
    assert found is not None and found.text == "gm from b1ockk messradio"


def _transfer_calldata() -> bytes:
    """ERC-20 transfer selector plus address and amount."""
    body = encode(["address", "uint256"], [RECIPIENT, 1])
    return bytes.fromhex("a9059cbb") + body
