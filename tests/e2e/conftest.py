"""Starts the real program with a made-up GitHub (see serve.py)."""

import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx
import pytest
from playwright.sync_api import (
    BrowserContext,
    ConsoleMessage,
    Page,
    Request,
    Response,
)

from dependaboard.store import Login, LoginStore
from tests.e2e.serve import ACCOUNT, ACCOUNT_ID

ROOT = Path(__file__).resolve().parents[2]
START_SECONDS = 15
STOP_SECONDS = 10
POLL_SECONDS = 0.05


class StartFailed(Exception):
    """The program did not come up; says why and holds its log."""

    def __init__(self, reason: str, log: str) -> None:
        super().__init__(f"{reason}\n{log}")


@dataclass(frozen=True)
class Program:
    url: str
    home: Path
    log: Path
    process: subprocess.Popen[bytes]

    def stop(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(STOP_SECONDS)

    def get(self, path: str = "", timeout: float = 10) -> httpx.Response:
        """Past any proxy of this computer."""
        return httpx.get(f"{self.url}{path}", timeout=timeout, trust_env=False)

    def read_log(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    def answers(self) -> bool:
        try:
            return self.get("static/favicon.svg", timeout=1).is_success
        except httpx.HTTPError:
            return False

    def wait_until_ready(self) -> None:
        deadline = time.monotonic() + START_SECONDS
        reason = f"no answer after {START_SECONDS} s"
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                reason = f"ended with code {self.process.returncode}"
                break
            if self.answers():
                return
            time.sleep(POLL_SECONDS)
        raise StartFailed(reason, self.read_log())


def _free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


def _save_sign_in(home: Path) -> None:
    expires = datetime.now(UTC) + timedelta(hours=8)
    login = Login(ACCOUNT_ID, ACCOUNT, "ghu_" + "a" * 36, expires, "ghr_" + "b" * 76)
    assert LoginStore(home / ".config" / "dependaboard" / "login.json").save(login)


@pytest.fixture
def start_on(tmp_path: Path) -> Iterator[Callable[..., Program]]:
    """Starts the program on a port; every call shares one home folder.

    `switches` are those of serve.py; `signed_in` saves a sign-in first.
    """
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k.upper() != "GITHUB_TOKEN"}
    env |= {"HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": str(ROOT)}
    programs: list[Program] = []

    def run(port: int, *switches: str, signed_in: bool = False) -> Program:
        if signed_in:
            _save_sign_in(home)
        args = [sys.executable, "-m", "tests.e2e.serve", str(port), *switches]
        log = tmp_path / f"program-{len(programs)}.log"
        with log.open("wb") as out:
            process = subprocess.Popen(  # noqa: S603  # fixed command
                args,
                stdout=out,
                stderr=subprocess.STDOUT,
                env=env,
                cwd=tmp_path,  # no .env in sight
            )
        program = Program(f"http://127.0.0.1:{port}/", home, log, process)
        programs.append(program)
        program.wait_until_ready()
        return program

    yield run
    for program in programs:
        program.stop()
        # pytest shows this only if the test fails.
        sys.stdout.write(f"--- {program.log.name}\n{program.read_log()}\n")
    for program in programs:
        # The app asked only for what the made-up GitHub knows.
        assert "not mocked" not in program.read_log()


@pytest.fixture
def start(start_on: Callable[..., Program]) -> Callable[..., Program]:
    """Like `start_on`, on a free port."""

    def run(*switches: str, signed_in: bool = False) -> Program:
        return start_on(_free_port(), *switches, signed_in=signed_in)

    return run


def watched_page(context: BrowserContext, program: Program) -> tuple[Page, list[str]]:
    """The program's page, and a list that fills with everything that goes wrong."""
    problems: list[str] = []

    def on_request(request: Request) -> None:
        if not request.url.startswith((program.url, "data:")):
            problems.append(f"asked another address: {request.url}")

    def on_failed(request: Request) -> None:
        # A reload cancels requests that are still running; that is no failure.
        if request.failure != "net::ERR_ABORTED":
            problems.append(f"failed: {request.url} ({request.failure})")

    def on_response(response: Response) -> None:
        if response.status >= HTTPStatus.BAD_REQUEST:
            problems.append(f"{response.status}: {response.url}")

    def on_console(message: ConsoleMessage) -> None:
        if message.type == "error":  # CSP violations too
            problems.append(message.text)

    context.on("request", on_request)
    context.on("requestfailed", on_failed)
    context.on("response", on_response)
    context.on("console", on_console)
    context.on("weberror", lambda error: problems.append(str(error.error)))
    page = context.new_page()
    page.goto(program.url)
    return page, problems


@pytest.fixture
def open_page(
    new_context: Callable[..., BrowserContext],
) -> Iterator[Callable[..., Page]]:
    """Opens the program's page; the test fails if anything goes wrong in it."""
    pages: list[Page] = []
    found: list[list[str]] = []

    def run(program: Program, **options: Any) -> Page:
        page, problems = watched_page(new_context(**options), program)
        pages.append(page)
        found.append(problems)
        return page

    yield run
    for page in pages:
        page.wait_for_load_state()  # or late errors would be missed
    assert [problem for problems in found for problem in problems] == []
