"""ASCII banner printed once at startup."""

import sys
from typing import TextIO

import pyfiglet
from rich.console import Console

_SUBTITLE = "on-chain message radio"


def startup_banner() -> str:
    """Return the startup banner, including the subtitle line."""
    art = pyfiglet.figlet_format("MESSRADIO", font="standard")
    return f"{art}{_SUBTITLE}\n"


def print_banner(stream: TextIO | None = None) -> None:
    """Print the banner. Color is applied when the stream is a terminal."""
    console = Console(
        file=stream or sys.stdout,
        highlight=False,
        soft_wrap=True,
        width=120,
    )
    console.print(startup_banner(), style="bold cyan", end="")
