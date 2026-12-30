"""Command-line entry point: parse args, resolve the token, run the server."""

import argparse
import logging
import threading
import time
import webbrowser
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import uvicorn
from fastapi import FastAPI

from dependaboard.access import FixedAccess, LoginAccess
from dependaboard.app import LOCAL_IP, Settings, create_app
from dependaboard.auth import AuthError, resolve_token
from dependaboard.cache import SnapshotCache
from dependaboard.github import Access, Fetcher, Progress, fetch_account, make_fetcher
from dependaboard.github_login import GitHubLogin
from dependaboard.logging_setup import configure_logging
from dependaboard.login_flow import LoginFlow
from dependaboard.mcp_server import create_mcp_server
from dependaboard.sbom_cache import SbomCache
from dependaboard.sbom_fetch import make_sbom_fetcher
from dependaboard.server import GracefulServer
from dependaboard.store import (
    SnapshotStore,
    make_login_store,
    make_sbom_store,
    make_seen_store,
    make_store,
)

HOST = LOCAL_IP
DEFAULT_PORT = 8000
MIN_PORT = 1024
MAX_PORT = 65535
BROWSER_WAIT_SECONDS = 10.0
BROWSER_POLL_SECONDS = 0.1
# Ceiling for open connections after Ctrl+C; the running refresh is cancelled first.
SHUTDOWN_TIMEOUT_SECONDS = 10
EXIT_AUTH_ERROR = 2
_MSG_BAD_PORT = f"port must be an integer between {MIN_PORT} and {MAX_PORT}"
COMMAND_SERVE = "serve"
COMMAND_MCP = "mcp"
COMMANDS = (COMMAND_SERVE, COMMAND_MCP)
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

log = logging.getLogger(__name__)


def port_type(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(_MSG_BAD_PORT) from None
    if not MIN_PORT <= port <= MAX_PORT:
        raise argparse.ArgumentTypeError(_MSG_BAD_PORT)
    return port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dependaboard",
        description="Local read-only dashboard of Dependabot alerts.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=COMMANDS,
        default=COMMAND_SERVE,
        help="serve: web dashboard (default); mcp: MCP server on stdio for agents",
    )
    parser.add_argument("--port", type=port_type, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--include-forks", action="store_true")
    parser.add_argument("--include-archived", action="store_true")
    parser.add_argument("--log-level", choices=LOG_LEVELS, default="INFO")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    return parser


class _ServerState(Protocol):
    """The two uvicorn.Server flags the browser opener reads."""

    @property
    def started(self) -> bool: ...

    @property
    def should_exit(self) -> bool: ...


def _open_when_started(
    server: _ServerState,
    url: str,
    timeout: float = BROWSER_WAIT_SECONDS,
    interval: float = BROWSER_POLL_SECONDS,
) -> None:
    """Open the browser once the server is bound, not on a fixed delay.

    If the server fails to bind it never sets `started`, so nothing opens.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not server.should_exit:
        if server.started:
            webbrowser.open(url)
            return
        time.sleep(interval)
    if not server.should_exit:
        log.warning("Server did not start within %.0fs; browser not opened", timeout)


def _run_mcp(
    fetcher: Fetcher, progress: Progress, store: SnapshotStore | None, access: Access
) -> None:
    """Serve MCP on stdin/stdout; logs go to stderr, so stdout stays protocol-only."""
    log.info("Starting MCP server on stdio")
    cache = SnapshotCache(fetcher, progress, store=store, owner=access.key)
    create_mcp_server(cache, access=access).run("stdio")


def _run_web(args: argparse.Namespace, app: FastAPI) -> None:
    log.info(
        "Starting on port %d (forks=%s, archived=%s, env file=%s)",
        args.port,
        args.include_forks,
        args.include_archived,
        args.env_file,
    )
    # access_log off: uvicorn logs the full request line (query string included);
    # the dependaboard.http middleware logs the path only.
    config = uvicorn.Config(
        app,
        host=HOST,
        port=args.port,
        log_config=None,
        server_header=False,
        access_log=False,
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT_SECONDS,
    )
    server = GracefulServer(config, app.state.cache)
    if not args.no_browser:
        threading.Thread(
            target=_open_when_started,
            args=(server, f"http://{HOST}:{args.port}/"),
            daemon=True,
        ).start()
    server.run()


def _now() -> datetime:
    return datetime.now(UTC)


def _make_access(
    token: str | None, on_secret: Callable[[str], None]
) -> tuple[Access, LoginFlow | None]:
    """The token the user set, else the sign-in and a way to sign in."""
    if token is not None:
        on_secret(token)
        return FixedAccess(token), None
    logins, github = make_login_store(), GitHubLogin(on_secret)
    access = LoginAccess(logins, github, _now, on_secret)
    return access, LoginFlow(github, logins, fetch_account, _now)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    redactor = configure_logging(args.log_level)

    try:
        token = resolve_token(env_file=args.env_file)
    except AuthError as err:
        log.error(str(err))  # noqa: TRY400  # message is already user-facing
        return EXIT_AUTH_ERROR
    access, login = _make_access(token, redactor.add_secret)

    progress = Progress()
    fetcher = make_fetcher(access, args.include_forks, args.include_archived, progress)
    store = make_store(access.key, args.include_forks, args.include_archived)
    try:
        if args.command == COMMAND_MCP:
            _run_mcp(fetcher, progress, store, access)
        else:
            sbom_store = make_sbom_store(
                access.key, args.include_forks, args.include_archived
            )
            sboms = SbomCache(make_sbom_fetcher(access), sbom_store, owner=access.key)
            app = create_app(
                fetcher,
                Settings(port=args.port),
                progress=progress,
                store=store,
                seen=make_seen_store(),
                sboms=sboms,
                login=login,
                access=access,
            )
            _run_web(args, app)
    except KeyboardInterrupt:
        # After a clean shutdown uvicorn re-raises the Ctrl+C that triggered it.
        log.info("Stopped")
    return 0
