"""Tests for TOML loading and CLI config errors."""

from pathlib import Path

import pytest

from messradio.cli import main
from messradio.config import ChainConfig, load_config
from messradio.text import TextPolicy

ROOT = Path(__file__).resolve().parents[1]


def test_example_config_loads() -> None:
    config = load_config(ROOT / "config.example.toml")
    assert config.reconnect_seconds == 1.0
    assert config.plaintext_requires_eoa is True
    assert config.strategies == ("plaintext", "abi_string")
    assert config.policy == TextPolicy()
    assert config.chains == (ChainConfig("anvil", "ws://127.0.0.1:8545"),)


def test_start_block_and_duplicate_names(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        """
reconnect_seconds = 1
[[chains]]
name = "a"
rpc_url = "wss://rpc.example"
start_block = 10
[[chains]]
name = "a"
rpc_url = "ws://127.0.0.1:8545"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unique"):
        load_config(path)


def test_rejects_http_url_and_empty_strategies(tmp_path: Path) -> None:
    http = tmp_path / "http.toml"
    http.write_text(
        """
[[chains]]
name = "anvil"
rpc_url = "http://127.0.0.1:8545"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="ws://"):
        load_config(http)

    empty = tmp_path / "empty.toml"
    empty.write_text(
        """
strategies = []
[[chains]]
name = "anvil"
rpc_url = "ws://127.0.0.1:8545"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="strategies"):
        load_config(empty)


def test_main_exits_on_bad_config(tmp_path: Path) -> None:
    path = tmp_path / "bad.toml"
    path.write_text(
        """
reconnect_seconds = 0
[[chains]]
name = "anvil"
rpc_url = "ws://127.0.0.1:8545"
""",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as caught:
        main(["--config", str(path)])
    assert caught.value.code == 2
