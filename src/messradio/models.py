"""Shared values passed between the watcher and the classifiers."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TransactionView:
    """One transaction, reduced to the fields a classifier needs."""

    tx_hash: str
    sender: str
    to: str | None
    input: bytes
    block_number: int


@dataclass(frozen=True, slots=True)
class OnChainMessage:
    """A transaction that carries human-readable text."""

    chain: str
    block_number: int
    tx_hash: str
    sender: str
    to: str | None
    text: str
    kind: str
