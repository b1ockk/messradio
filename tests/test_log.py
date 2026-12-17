"""Tests for colored logging setup."""

import logging

import pytest
from rich.logging import RichHandler

from messradio.log import configure_logging, redact_secrets


def test_configure_logging_installs_a_rich_handler() -> None:
    root = logging.getLogger()
    previous_handlers = list(root.handlers)
    previous_level = root.level
    previous_httpx = logging.getLogger("httpx").level
    try:
        configure_logging()
        assert any(isinstance(handler, RichHandler) for handler in root.handlers)
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("web3").level == logging.WARNING
    finally:
        root.handlers.clear()
        root.handlers.extend(previous_handlers)
        root.setLevel(previous_level)
        logging.getLogger("httpx").setLevel(previous_httpx)
        logging.getLogger("web3").setLevel(logging.NOTSET)


def test_redact_secrets_hides_tokens_query_keys_and_url_paths() -> None:
    text = (
        "POST https://api.telegram.org/bot123456789:AAH123456789012345678901234567890/sendMessage "
        "wss://rpc.example/v2/secret-key?api_key=abc"
    )
    redacted = redact_secrets(text)
    assert "AAH123456789012345678901234567890" not in redacted
    assert "secret-key" not in redacted
    assert "abc" not in redacted
    assert "https://api.telegram.org/***" in redacted
    assert "wss://rpc.example/***" in redacted


def test_log_line_and_traceback_are_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    root = logging.getLogger()
    previous_handlers = list(root.handlers)
    previous_level = root.level
    try:
        configure_logging()
        token = "123456789:AAH123456789012345678901234567890"
        try:
            raise RuntimeError(f"post https://api.telegram.org/bot{token}/sendMessage")
        except RuntimeError:
            logging.getLogger("messradio.test").exception("send failed token=%s", token)
        err = capsys.readouterr().err
        assert token not in err
        assert "send failed" in err
    finally:
        root.handlers.clear()
        root.handlers.extend(previous_handlers)
        root.setLevel(previous_level)
