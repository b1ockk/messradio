"""Anvil acceptance test.

The test starts anvil, runs the CLI, and sends four cast transactions.
Only the plaintext memo and the single ABI string may be printed.
"""

import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tests.support import RECIPIENT, SENDER

ROOT = Path(__file__).resolve().parents[1]
ANVIL_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"


def test_cli_prints_cast_messages_and_ignores_normal_transactions() -> None:
    port = _free_port()
    rpc = f"http://127.0.0.1:{port}"
    anvil_log = tempfile.TemporaryFile()
    anvil = _popen(
        ["anvil", "--host", "127.0.0.1", "--port", str(port), "--quiet"],
        stdout=subprocess.DEVNULL,
        stderr=anvil_log,
    )
    app: subprocess.Popen[str] | None = None
    try:
        _wait_rpc(rpc)
        config = _write_config(port)
        stdout: list[str] = []
        stderr: list[str] = []
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["TELEGRAM_NOTIFIER_BOT_TOKEN"] = ""
        env["TELEGRAM_CHAT_ID"] = ""
        env["TELEGRAM_MESSAGE_THREAD_ID"] = ""
        app = _popen(
            [sys.executable, "-m", "messradio", "--config", str(config)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert app.stdout is not None and app.stderr is not None
        threading.Thread(target=_pump, args=(app.stdout, stdout), daemon=True).start()
        threading.Thread(target=_pump, args=(app.stderr, stderr), daemon=True).start()
        _wait_for(lambda: "chain anvil caught up at block" in "".join(stderr), 10, stderr, stdout)

        data = subprocess.check_output(["cast", "from-utf8", "gm from b1ockk messradio"], text=True).strip()
        _cast(rpc, SENDER, "--data", data)
        _cast(rpc, RECIPIENT, "--value", "1ether")
        _cast(rpc, RECIPIENT, "transfer(address,uint256)", RECIPIENT, "1")
        _cast(rpc, RECIPIENT, "post(string)", "hello abi from b1ockk messradio")

        _wait_for(lambda: "".join(stdout).count("kind=") >= 2, 20, stderr, stdout)
        time.sleep(0.6)
        printed = "".join(stdout)
        assert printed.count("kind=") == 2, printed
        assert "kind=plaintext" in printed
        assert "gm from b1ockk messradio" in printed
        assert "kind=abi_string" in printed
        assert "hello abi from b1ockk messradio" in printed
        assert f"from={SENDER}" in printed
    finally:
        _stop(app)
        _stop(anvil)
        anvil_log.close()


def _write_config(port: int) -> Path:
    path = Path(tempfile.mkdtemp()) / "config.toml"
    path.write_text(
        f"""
reconnect_seconds = 0.2
plaintext_requires_eoa = true
strategies = ["plaintext", "abi_string"]

[[chains]]
name = "anvil"
rpc_url = "ws://127.0.0.1:{port}"
""",
        encoding="utf-8",
    )
    return path


def _cast(rpc: str, to: str, *args: str) -> None:
    result = subprocess.run(
        ["cast", "send", to, *args, "--private-key", ANVIL_KEY, "--rpc-url", rpc],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)


def _wait_rpc(url: str) -> None:
    payload = b'{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}'
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        request = urllib.request.Request(
            url,
            data=payload,
            headers={"content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=0.5):
                return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.1)
    raise AssertionError(f"anvil did not answer at {url}")


def _wait_for(predicate, timeout: float, stderr: list[str], stdout: list[str]) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError(f"timeout\nstdout={''.join(stdout)}\nstderr={''.join(stderr)}")


def _pump(stream, sink: list[str]) -> None:
    for line in stream:
        sink.append(line)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _popen(args: list[str], **kwargs: Any) -> subprocess.Popen[str]:
    return subprocess.Popen(args, start_new_session=True, **kwargs)


def _stop(proc: subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
