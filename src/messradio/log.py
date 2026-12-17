"""Colored logging for the watcher process."""

import logging
import re

from rich.console import Console
from rich.logging import RichHandler

# Library loggers that print request URLs, bodies, or provider endpoints.
_QUIET_LOGGERS = (
    "httpx",
    "httpcore",
    "telegram",
    "telegram.ext",
    "urllib3",
    "websockets",
    "web3",
    "asyncio",
)

_BOT_TOKEN = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:api[_-]?key|apikey|token|secret|password|access[_-]?key)=)[^&\s\"']+"
)
_URL_PATH = re.compile(r"\b((?:wss?|https?)://[^/\s\"']+)(/[^\s\"']+)")


def configure_logging(level: int = logging.INFO) -> None:
    """Send log records to stderr with colored levels.

    ``force=True`` replaces handlers from an earlier call.
    Markup is off so chain text is not parsed as rich tags.
    HTTP client logs stay quiet so tokens and payloads are not printed.
    """
    console = Console(stderr=True, highlight=False, soft_wrap=True)
    handler = RichHandler(
        console=console,
        show_path=False,
        markup=False,
        rich_tracebacks=True,
    )
    handler.addFilter(_SecretFilter())
    logging.basicConfig(
        level=level,
        format="%(message)s",
        datefmt="%H:%M:%S",
        handlers=[handler],
        force=True,
    )
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def redact_secrets(text: str) -> str:
    """Remove bot tokens, query secrets, and URL paths from ``text``."""
    text = _BOT_TOKEN.sub("***", text)
    text = _QUERY_SECRET.sub(r"\1***", text)
    return _URL_PATH.sub(r"\1/***", text)


class _SecretFilter(logging.Filter):
    """Strip secrets from a log line and from its traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_secrets(record.getMessage())
        record.args = ()
        if record.exc_info and record.exc_info[1] is not None:
            _exc_type, exc, tb = record.exc_info
            redacted = _redact_exception(exc)
            record.exc_info = (type(redacted), redacted, tb)
        return True


def _redact_exception(exc: BaseException) -> BaseException:
    """Return ``exc`` with secret text removed from it and its cause chain."""
    redacted_text = redact_secrets(str(exc))
    if redacted_text == str(exc) and exc.__cause__ is None and exc.__context__ is None:
        return exc
    try:
        cloned: BaseException = type(exc)(redacted_text)
    except Exception:
        cloned = RuntimeError(redacted_text)
    if exc.__cause__ is not None:
        cloned.__cause__ = _redact_exception(exc.__cause__)
    if exc.__context__ is not None and exc.__context__ is not exc.__cause__:
        cloned.__context__ = _redact_exception(exc.__context__)
        cloned.__suppress_context__ = exc.__suppress_context__
    return cloned
