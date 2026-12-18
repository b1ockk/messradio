"""Tests for websocket client settings."""

from messradio.client import WS_MAX_MESSAGE_BYTES, Web3ChainClient


def test_websocket_accepts_a_block_larger_than_one_mebibyte() -> None:
    client = Web3ChainClient.connect("ws://127.0.0.1:8545")
    provider = client._provider_for_url()
    assert provider.websocket_kwargs["max_size"] == WS_MAX_MESSAGE_BYTES
    assert WS_MAX_MESSAGE_BYTES > 1024 * 1024
