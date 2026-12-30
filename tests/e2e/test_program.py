"""The program the browser tests use: starts, answers, stops, and says why not."""

import socket
import time
from collections.abc import Callable

import httpx
import pytest

from tests.e2e.conftest import Program, StartFailed

LOAD_SECONDS = 15


def alerts_page(program: Program) -> str:
    """The page once the first fetch is over."""
    deadline = time.monotonic() + LOAD_SECONDS
    while time.monotonic() < deadline:
        text = httpx.get(program.url).text
        if "open-heading" in text:
            return text
    pytest.fail(program.log.read_text(encoding="utf-8"))


def test_start_page_without_a_sign_in(start: Callable[..., Program]) -> None:
    program = start()
    assert "Sign in to see your Dependabot alerts" in httpx.get(program.url).text


def test_signed_in_program_shows_the_made_up_alerts(
    start: Callable[..., Program],
) -> None:
    program = start(signed_in=True)
    assert "4 open alerts" in alerts_page(program)
    # The app asked only for what the made-up GitHub knows.
    assert "not mocked" not in program.log.read_text(encoding="utf-8")


def test_stop_ends_the_program(start: Callable[..., Program]) -> None:
    program = start()
    program.stop()
    with pytest.raises(httpx.ConnectError):
        httpx.get(program.url)


def test_taken_port_shows_the_log(start_on: Callable[..., Program]) -> None:
    with (
        socket.create_server(("127.0.0.1", 0)) as taken,
        pytest.raises(StartFailed, match="address"),
    ):
        start_on(taken.getsockname()[1])
