"""Command-line entry point: parse args, resolve the token, run the server."""

import argparse
import logging
import threading
import webbrowser
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from dependaboard.app import Settings, create_app
from dependaboard.auth import AuthError, resolve_token
from dependaboard.github import Progress, make_fetcher
from dependaboard.logging_setup import configure_logging

HOST = "127.0.0.1"
DEFAULT_PORT = 8000
MIN_PORT = 1024
MAX_PORT = 65535
BROWSER_DELAY_SECONDS = 1.0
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

    if not args.no_browser:
        timer = threading.Timer(
            BROWSER_DELAY_SECONDS,
            webbrowser.open,
            args=[f"http://{HOST}:{args.port}/"],
        )
        timer.daemon = True
        timer.start()

    # access_log off: uvicorn logs the full request line (query string included);
    # the dependaboard.http middleware logs the path only.
    uvicorn.run(
        app,
        host=HOST,
        port=args.port,
        log_config=None,
        server_header=False,
        access_log=False,
    )
    return 0
