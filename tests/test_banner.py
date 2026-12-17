"""Tests for the startup banner."""

from io import StringIO

from messradio.banner import print_banner, startup_banner


def test_startup_banner_names_the_program() -> None:
    banner = startup_banner()
    assert "on-chain message radio" in banner
    assert len(banner.splitlines()) >= 5


def test_print_banner_writes_the_subtitle() -> None:
    stream = StringIO()
    print_banner(stream)
    assert "on-chain message radio" in stream.getvalue()
