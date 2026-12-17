"""Load watcher settings from a TOML file."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from messradio.strategies import STRATEGY_TYPES
from messradio.text import TextPolicy


@dataclass(frozen=True, slots=True)
class ChainConfig:
    """One EVM chain to follow."""

    name: str
    rpc_url: str
    start_block: int | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("chain name is empty")
        if not self.rpc_url.startswith(("ws://", "wss://")):
            raise ValueError(f"{self.name} rpc_url must start with ws:// or wss://")
        if self.start_block is not None and self.start_block < 0:
            raise ValueError(f"{self.name} start_block must be >= 0")


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Process-wide watcher settings."""

    chains: tuple[ChainConfig, ...]
    policy: TextPolicy
    reconnect_seconds: float = 1.0
    plaintext_requires_eoa: bool = True
    strategies: tuple[str, ...] = ("plaintext", "abi_string")

    def __post_init__(self) -> None:
        if self.reconnect_seconds <= 0:
            raise ValueError("reconnect_seconds must be > 0")
        if not self.chains:
            raise ValueError("at least 1 chain is required")
        names = [chain.name for chain in self.chains]
        if len(set(names)) != len(names):
            raise ValueError("chain names must be unique")
        if not self.strategies:
            raise ValueError("strategies must not be empty")
        unknown = [name for name in self.strategies if name not in STRATEGY_TYPES]
        if unknown:
            known = ", ".join(sorted(STRATEGY_TYPES))
            raise ValueError(f"unknown strategies: {', '.join(unknown)}; known: {known}")


def load_config(path: Path) -> AppConfig:
    """Read ``path`` and return a validated config.

    The file needs at least one ``[[chains]]`` table.
    """
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("config root must be a table")

    # Chain tables are required. Every other key has a default.
    chains = _chains(data.get("chains"))
    policy = TextPolicy(
        min_chars=_as_int(data, "min_chars", 21),
        min_letters=_as_int(data, "min_letters", 1),
        max_chars=_as_int(data, "max_chars", 32768),
        printable_ratio=_as_float(data, "printable_ratio", 0.98),
    )
    return AppConfig(
        chains=chains,
        policy=policy,
        reconnect_seconds=_as_float(data, "reconnect_seconds", 1.0),
        plaintext_requires_eoa=_as_bool(data, "plaintext_requires_eoa", True),
        strategies=_strategies(data.get("strategies", ["plaintext", "abi_string"])),
    )


def _chains(raw: object) -> tuple[ChainConfig, ...]:
    """Parse the ``[[chains]]`` array."""
    if not isinstance(raw, list) or not raw:
        raise ValueError("config needs at least 1 [[chains]] table")

    chains: list[ChainConfig] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each chain must be a table")
        name = item.get("name")
        rpc_url = item.get("rpc_url")
        if not isinstance(name, str) or not isinstance(rpc_url, str):
            raise ValueError("each chain needs string name and rpc_url")
        start_block = item.get("start_block")
        if start_block is not None and (isinstance(start_block, bool) or not isinstance(start_block, int)):
            raise ValueError(f"{name} start_block must be an integer")
        chains.append(ChainConfig(name=name, rpc_url=rpc_url, start_block=start_block))
    return tuple(chains)


def _strategies(raw: object) -> tuple[str, ...]:
    """Parse the strategy name list."""
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError("strategies must be an array of strings")
    return tuple(raw)


def _as_bool(data: dict[str, object], key: str, default: bool) -> bool:
    if key not in data:
        return default
    value = data[key]
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be a boolean")
    return value


def _as_int(data: dict[str, object], key: str, default: int) -> int:
    if key not in data:
        return default
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    return value


def _as_float(data: dict[str, object], key: str, default: float) -> float:
    if key not in data:
        return default
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be a number")
    return float(value)
