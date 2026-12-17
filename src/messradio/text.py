"""Rules that decide whether a string is a human message."""

import json
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TextPolicy:
    """Numeric limits for human-readable calldata.

    ``min_chars`` defaults to 21, so a memo of 20 characters or fewer is skipped.
    ``printable_ratio`` defaults to 0.98.
    ``max_chars`` defaults to 32768.
    """

    min_chars: int = 21
    min_letters: int = 1
    max_chars: int = 32768
    printable_ratio: float = 0.98

    def __post_init__(self) -> None:
        if self.min_chars < 1:
            raise ValueError("min_chars must be >= 1")
        if self.min_letters < 1:
            raise ValueError("min_letters must be >= 1")
        if self.max_chars < self.min_chars:
            raise ValueError("max_chars must be >= min_chars")
        if isinstance(self.printable_ratio, bool) or not isinstance(self.printable_ratio, (int, float)):
            raise ValueError("printable_ratio must be a number")
        if not 0 < float(self.printable_ratio) <= 1:
            raise ValueError("printable_ratio must be in (0, 1]")


def is_human_text(text: str, policy: TextPolicy) -> bool:
    """Return True when ``text`` matches ``policy``.

    NUL, C0, DEL, C1, and bidi overrides always fail.
    Private-use characters do not count as printable.
    ``data:,`` inscriptions and JSON objects are protocol data, not memos.
    """
    # Drop empty and oversized payloads before the character scan.
    if not text or len(text) > policy.max_chars:
        return False
    stripped = text.strip()
    if len(stripped) < policy.min_chars:
        return False
    if _is_protocol_payload(stripped):
        return False

    letters = 0
    printable = 0
    for char in text:
        # These controls can hide or reverse a plain-text memo.
        if _is_forbidden(char):
            return False
        if char.isalpha():
            letters += 1
        if _is_printable(char):
            printable += 1

    # Require real letters and a printable share at or above the policy.
    if letters < policy.min_letters:
        return False
    return printable / len(text) >= policy.printable_ratio


def _is_protocol_payload(text: str) -> bool:
    """Return True for inscription URIs and JSON protocol blobs."""
    if text.lower().startswith("data:,"):
        return True
    if text[:1] not in "{[":
        return False
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return False
    return isinstance(value, (dict, list))


def _is_forbidden(char: str) -> bool:
    """Return True for controls that cannot appear in a memo."""
    code = ord(char)
    if char in "\n\r\t":
        return False
    if code < 32 or code == 127:
        return True
    if 0x80 <= code <= 0x9F:
        return True
    if 0x202A <= code <= 0x202E or 0x2066 <= code <= 0x2069:
        return True
    return False


def _is_printable(char: str) -> bool:
    """Return True when ``char`` counts toward the printable ratio."""
    if _is_forbidden(char):
        return False
    # Co, Cn, and Cs are not message text. Format marks such as ZWJ stay allowed.
    return unicodedata.category(char) not in {"Co", "Cn", "Cs"}
