"""Command-line entry point: parse args, resolve the token, run the server."""

import argparse
import logging
import threading
import time
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import uvicorn

from dependaboard.app import LOCAL_IP, Settings, create_app
from dependaboard.auth import AuthError, resolve_token
from dependaboard.github import Progress, make_fetcher
from dependaboard.logging_setup import configure_logging
from dependaboard.server import GracefulServer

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


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    redactor = configure_logging(args.log_level)

    try:
        token = resolve_token(env_file=args.env_file)
    except AuthError as err:
        log.error(str(err))  # noqa: TRY400  # message is already user-facing
        return EXIT_AUTH_ERROR
    redactor.add_secret(token)

    log.info(
        "Starting on port %d (forks=%s, archived=%s, env file=%s)",
        args.port,
        args.include_forks,
        args.include_archived,
        args.env_file,
    )
    progress = Progress()
    fetcher = make_fetcher(token, args.include_forks, args.include_archived, progress)
    app = create_app(fetcher, Settings(port=args.port), progress=progress)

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
    try:
        server.run()
    except KeyboardInterrupt:
        # After a clean shutdown uvicorn re-raises the Ctrl+C that triggered it.
        log.info("Stopped")
    return 0
