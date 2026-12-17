"""Pluggable classifiers that pull text out of transaction input."""

from dataclasses import dataclass
from typing import Protocol

from eth_abi.abi import decode
from eth_abi.exceptions import DecodingError

from messradio.models import TransactionView
from messradio.text import TextPolicy, is_human_text


class MessageStrategy(Protocol):
    """One way to recognize an on-chain message."""

    name: str

    def extract(self, tx: TransactionView) -> str | None:
        """Return the memo text, or None when this strategy does not match."""
        ...


@dataclass(frozen=True, slots=True)
class Detection:
    """The first strategy that matched a transaction."""

    kind: str
    text: str


class PlaintextStrategy:
    """Match calldata that is itself a UTF-8 memo.

    This is the Input Data Message shape.
    The whole input is the text. There is no function selector.
    """

    name = "plaintext"

    def __init__(self, policy: TextPolicy) -> None:
        self._policy = policy

    def extract(self, tx: TransactionView) -> str | None:
        """Return the calldata text when the whole input is a memo."""
        # Contract creation and empty calls are not memos.
        if tx.to is None or not tx.input:
            return None

        # ABI payloads contain NUL padding and fail this decode-or-policy check.
        try:
            text = tx.input.decode("utf-8")
        except UnicodeDecodeError:
            return None
        if not is_human_text(text, self._policy):
            return None
        return text


class AbiStringStrategy:
    """Match calldata that is a selector plus one ABI string.

    ``post(string)`` matches.
    ``transfer(address,uint256)`` and ``foo(string,uint256)`` do not.
    """

    name = "abi_string"

    def __init__(self, policy: TextPolicy) -> None:
        self._policy = policy

    def extract(self, tx: TransactionView) -> str | None:
        """Return the single string argument when the body has no other args."""
        # Need a recipient, a 4-byte selector, and at least two ABI words.
        if tx.to is None or len(tx.input) < 68:
            return None

        text = _single_string(tx.input[4:])
        if text is None or not is_human_text(text, self._policy):
            return None
        return text


class Detector:
    """Run strategies in order and keep the first match."""

    def __init__(self, strategies: list[MessageStrategy]) -> None:
        self._strategies = list(strategies)

    def detect(self, tx: TransactionView) -> Detection | None:
        """Return the first matching memo, or None."""
        for strategy in self._strategies:
            text = strategy.extract(tx)
            if text:
                return Detection(kind=strategy.name, text=text)
        return None


STRATEGY_TYPES: dict[str, type[PlaintextStrategy] | type[AbiStringStrategy]] = {
    "plaintext": PlaintextStrategy,
    "abi_string": AbiStringStrategy,
}


def build_detector(names: list[str] | tuple[str, ...], policy: TextPolicy) -> Detector:
    """Build a detector from strategy names.

    Unknown names raise ``ValueError``.
    Order is the match order.
    """
    strategies: list[MessageStrategy] = []
    for name in names:
        cls = STRATEGY_TYPES.get(name)
        if cls is None:
            known = ", ".join(sorted(STRATEGY_TYPES))
            raise ValueError(f"unknown strategy {name}; known: {known}")
        strategies.append(cls(policy))
    return Detector(strategies)


def _single_string(body: bytes) -> str | None:
    """Decode ``body`` when it is exactly one ABI string and nothing else."""
    # A dynamic string uses an offset word, a length word, and padded bytes.
    if len(body) < 64 or len(body) % 32 != 0:
        return None

    try:
        decoded = decode(["string"], body)
    except (DecodingError, OverflowError, ValueError):
        return None

    text = decoded[0]
    if not isinstance(text, str):
        return None

    # Reject bodies that still have arguments after the first string.
    raw = text.encode("utf-8")
    padded = ((len(raw) + 31) // 32) * 32
    if len(body) != 64 + padded:
        return None
    return text
