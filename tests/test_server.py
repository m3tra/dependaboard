import asyncio
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import uvicorn

from dependaboard.app import Settings, create_app
from dependaboard.models import Snapshot
from dependaboard.server import GracefulServer

START_TIMEOUT = 5.0
EXIT_BUDGET = 5.0  # far below the 30 s the blocked fetch would otherwise take


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def _slow_fetch() -> Snapshot:
    await asyncio.sleep(30)
    return Snapshot((), datetime.now(UTC))


@contextmanager
def running_server(port: int):
    app = create_app(_slow_fetch, Settings(port=port))
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = GracefulServer(config, app.state.cache)
    thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
    thread.start()
    deadline = time.monotonic() + START_TIMEOUT
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started
    try:
        yield server, thread
    finally:
        server.should_exit = True
        thread.join(timeout=EXIT_BUDGET)


def _wait_until_refresh_running(base: str) -> None:
    deadline = time.monotonic() + START_TIMEOUT
    while time.monotonic() < deadline:
        if httpx.get(f"{base}/refresh/status").json()["state"] == "running":
            return
        time.sleep(0.02)
    pytest.fail("refresh never started")


def test_shutdown_does_not_wait_for_a_blocked_legacy_refresh():
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    answers: list[httpx.Response] = []

    def blocked_post() -> None:
        with httpx.Client(timeout=20) as client:
            answers.append(client.post(f"{base}/refresh", headers={"Origin": base}))

    with running_server(port) as (server, thread):
        poster = threading.Thread(target=blocked_post, daemon=True)
        poster.start()
        _wait_until_refresh_running(base)
        started = time.monotonic()
        server.should_exit = True
        thread.join(timeout=EXIT_BUDGET)
        elapsed = time.monotonic() - started
        poster.join(timeout=EXIT_BUDGET)
    assert not thread.is_alive()
    assert elapsed < EXIT_BUDGET
    # The waiting request was released with the normal "cancelled" redirect.
    assert [r.status_code for r in answers] == [303]
    assert answers[0].headers["location"] == "/"


def test_idle_server_shuts_down_at_once():
    with running_server(_free_port()) as (server, thread):
        started = time.monotonic()
        server.should_exit = True
        thread.join(timeout=EXIT_BUDGET)
    assert not thread.is_alive()
    assert time.monotonic() - started < 2


class _Cache:
    def __init__(self, running: bool, events: list[str]) -> None:
        self.running = running
        self.events = events

    def cancel(self) -> bool:
        self.events.append("cancel")
        return self.running


def _server(running: bool, events: list[str]) -> GracefulServer:
    cache: Any = _Cache(running, events)
    return GracefulServer(uvicorn.Config(lambda: None), cache)


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []

    async def fake_shutdown(self, sockets=None):
        seen.append("uvicorn.shutdown")

    monkeypatch.setattr(uvicorn.Server, "shutdown", fake_shutdown)
    return seen


@pytest.mark.parametrize("running", [True, False])
async def test_fetch_is_cancelled_before_uvicorn_waits_for_requests(events, running):
    server = _server(running, events)
    await server.shutdown()
    assert events == ["cancel", "uvicorn.shutdown"]


@pytest.mark.parametrize(("running", "logged"), [(True, True), (False, False)])
async def test_shutdown_logs_only_when_a_refresh_was_cancelled(
    events, caplog, running, logged
):
    server = _server(running, events)
    with caplog.at_level(logging.INFO, logger="dependaboard"):
        await server.shutdown()
    assert (
        any("cancelled the running refresh" in r.getMessage() for r in caplog.records)
        is logged
    )


_CHILD = """
import signal, socket, sys, threading, time
from dependaboard.cli import main

port = int(sys.argv[1])

def interrupt_once_listening():
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    signal.raise_signal(signal.SIGINT)

threading.Thread(target=interrupt_once_listening, daemon=True).start()
raise SystemExit(main(["--no-browser", "--port", str(port), "--log-level", "INFO"]))
"""


def test_ctrl_c_stops_the_real_server_cleanly(tmp_path):
    env = {**os.environ, "GITHUB_TOKEN": "ghp_not_a_real_token_for_tests"}
    result = subprocess.run(  # noqa: S603  # fixed argv built in this file
        [sys.executable, "-c", _CHILD, str(_free_port())],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=tmp_path,  # no .env in sight
        check=False,
    )
    output = result.stdout + result.stderr
    assert "Traceback" not in output
    assert "KeyboardInterrupt" not in output
    assert "Finished server process" in output
    assert result.returncode == 0
