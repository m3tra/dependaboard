"""FastAPI app: snapshot cache, routes and server-rendered templates."""

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import (
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, PackageLoader
from starlette.middleware.trustedhost import TrustedHostMiddleware

from dependaboard.github import Fetcher, FetchError, Progress
from dependaboard.models import RepoStatus, Snapshot, safe_repo_settings_url
from dependaboard.view import (
    SortKey,
    affected_repo_count,
    age_days,
    bar_cells,
    chart_data,
    coverage,
    filter_alerts,
    parse_view_params,
    severity_counts,
    severity_href,
    sort_alerts,
    sort_href,
)

LOCAL_IP = "127.0.0.1"
ALLOWED_HOSTS = [LOCAL_IP, "localhost"]
_DEFAULT_HTTP_PORT = 80
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
        "base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
GENERIC_ERROR = "Something went wrong. Check the server logs."
log = logging.getLogger("dependaboard")
http_log = logging.getLogger("dependaboard.http")
STATIC_DIR = Path(__file__).parent / "static"
AUTH_HINT = (
    "Check GITHUB_TOKEN (fine-grained, Dependabot alerts: read) "
    "or run `gh auth refresh -s security_events`"
)
_PROBLEM_STATUSES = (
    RepoStatus.FORBIDDEN,
    RepoStatus.RATE_LIMITED,
    RepoStatus.ERROR,
)


@dataclass(frozen=True)
class Settings:
    port: int

    @property
    def allowed_origins(self) -> frozenset[str]:
        # Browsers omit the port from the Origin header when it is the default.
        suffix = "" if self.port == _DEFAULT_HTTP_PORT else f":{self.port}"
        return frozenset(f"http://{host}{suffix}" for host in ALLOWED_HOSTS)


def _origin_of(url: str) -> str | None:
    """Return scheme://host:port for a URL, or None if it cannot be parsed."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not parts.scheme or not host:
        return None
    default = _DEFAULT_HTTP_PORT if parts.scheme == "http" else None
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != default else "")


def is_same_origin(request: Request, settings: Settings) -> bool:
    """CSRF guard: Origin, else Sec-Fetch-Site, else Referer; never raises."""
    origin = request.headers.get("origin")
    # Browsers send "Origin: null" on same-origin POSTs under Referrer-Policy:
    # no-referrer, so a null origin defers to Sec-Fetch-Site (set by the browser,
    # not forgeable by pages), which is "cross-site" for a sandboxed attacker page.
    if origin is not None and origin != "null":
        return origin in settings.allowed_origins
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None:
        return fetch_site == "same-origin"
    referer = request.headers.get("referer")
    if referer is None:
        return False
    return _origin_of(referer) in settings.allowed_origins


class SnapshotCache:
    """Holds the latest snapshot; concurrent refreshes collapse into one fetch."""

    def __init__(self, fetcher: Fetcher, progress: Progress | None = None) -> None:
        self._fetcher = fetcher
        self._snapshot: Snapshot | None = None
        self._inflight: asyncio.Task[Snapshot] | None = None
        self._task: asyncio.Task[None] | None = None
        self.progress = progress if progress is not None else Progress()
        self.state = "idle"
        self.message = ""

    async def get(self) -> Snapshot:
        if self._snapshot is not None:
            return self._snapshot
        return await self.refresh()

    def _fetching(self) -> bool:
        return self._inflight is not None and not self._inflight.done()

    async def _fetch(self) -> Snapshot:
        self._snapshot = await self._fetcher()
        return self._snapshot

    async def refresh(self) -> Snapshot:
        """Fetch once; callers that arrive mid-fetch share its result or error."""
        task = self._inflight
        if task is None or task.done():
            task = asyncio.create_task(self._fetch())
            # Mark the error retrieved even if every waiter was cancelled.
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self._inflight = task
        # shield: cancelling one waiter must not cancel the fetch the others share.
        return await asyncio.shield(task)

    def start_refresh(self) -> None:
        """Run refresh() in the background; a running refresh is not restarted."""
        if self._task is not None and not self._task.done():
            return
        self.state = "running"
        self.message = ""
        if not self._fetching():
            self.progress.reset(0)
        self._task = asyncio.create_task(self._run_refresh())

    async def _run_refresh(self) -> None:
        try:
            await self.refresh()
        except FetchError as err:
            log.warning("Background refresh failed: %s", err.status.value)
            self.state, self.message = "error", err.message
        except Exception:
            log.exception("Background refresh crashed")
            self.state, self.message = "error", GENERIC_ERROR
        else:
            self.state = "done"

    async def aclose(self) -> None:
        """Cancel a running background refresh (app shutdown)."""
        pending = [
            t for t in (self._task, self._inflight) if t is not None and not t.done()
        ]
        for task in pending:
            task.cancel()
        for task in pending:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    def status(self) -> dict[str, object]:
        return {
            "state": self.state,
            "done": self.progress.done,
            "total": self.progress.total,
            "message": self.message,
        }


def _index_context(
    snapshot: Snapshot, request: Request, now: datetime
) -> dict[str, object]:
    alerts = snapshot.alerts
    cov = coverage(snapshot.results)
    repos = sorted({a.repo for a in alerts} | {r.repo for r in snapshot.results})
    ecosystems = sorted({a.ecosystem for a in alerts})
    params = parse_view_params(request.query_params, repos, ecosystems)
    shown = sort_alerts(filter_alerts(alerts, params), params.sort, params.desc)
    return {
        "alerts": shown,
        "params": params,
        "repos": repos,
        "ecosystems": ecosystems,
        "coverage": cov,
        "bar": bar_cells(cov),
        "settings_url": safe_repo_settings_url,
        "problems": [r for r in snapshot.results if r.status in _PROBLEM_STATUSES],
        "fetched_at": snapshot.fetched_at.astimezone(UTC),
        "now": now,
        "charts": chart_data(shown, now),
        "age_days": age_days,
        "total_repos": len(snapshot.results),
        "overall_counts": severity_counts(alerts),
        "total_open": len(alerts),
        "affected_repos": affected_repo_count(alerts),
        "severity_href": severity_href,
        "sort_href": sort_href,
        "sort_keys": list(SortKey),
        "filtered": any((params.severity, params.repo, params.ecosystem)),
    }


def _log_request(request: Request, status: int, start: float) -> None:
    # %r escapes control characters in the attacker-controlled path.
    http_log.info(
        "%s %r -> %d (%.0f ms)",
        request.method,
        request.url.path,
        status,
        (time.perf_counter() - start) * 1000,
    )


Handler = Callable[[Request], Awaitable[Response]]


async def log_requests(request: Request, call_next: Handler) -> Response:
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        _log_request(request, HTTPStatus.INTERNAL_SERVER_ERROR, start)
        raise
    _log_request(request, response.status_code, start)
    return response


async def add_security_headers(request: Request, call_next: Handler) -> Response:
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    return response


def _add_progress_routes(app: FastAPI, settings: Settings) -> None:
    @app.post("/refresh/start")
    async def refresh_start(request: Request) -> Response:
        if not is_same_origin(request, settings):
            log.warning("Rejected cross-origin POST %r", request.url.path)
            return PlainTextResponse("Forbidden", status_code=HTTPStatus.FORBIDDEN)
        app.state.cache.start_refresh()
        return JSONResponse(app.state.cache.status(), status_code=HTTPStatus.ACCEPTED)

    @app.get("/refresh/status")
    async def refresh_status() -> Response:
        return JSONResponse(app.state.cache.status())


def create_app(
    fetcher: Fetcher,
    settings: Settings,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    progress: Progress | None = None,
) -> FastAPI:
    cache = SnapshotCache(fetcher, progress)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        yield
        await cache.aclose()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.cache = cache
    app.state.settings = settings
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    env = Environment(
        loader=PackageLoader("dependaboard", "templates"), autoescape=True
    )
    templates = Jinja2Templates(env=env)

    def error_page(request: Request, err: FetchError) -> Response:
        hint = AUTH_HINT if err.status is RepoStatus.FORBIDDEN else ""
        return templates.TemplateResponse(
            request,
            "error.html",
            {"message": err.message, "hint": hint},
            status_code=HTTPStatus.BAD_GATEWAY,
        )

    @app.get("/")
    async def index(request: Request) -> Response:
        try:
            snapshot = await app.state.cache.get()
        except FetchError as err:
            return error_page(request, err)
        return templates.TemplateResponse(
            request, "index.html", _index_context(snapshot, request, clock())
        )

    @app.post("/refresh")
    async def refresh(request: Request) -> Response:
        if not is_same_origin(request, settings):
            log.warning("Rejected cross-origin POST %r", request.url.path)
            return PlainTextResponse("Forbidden", status_code=HTTPStatus.FORBIDDEN)
        try:
            await app.state.cache.refresh()
        except FetchError as err:
            return error_page(request, err)
        return RedirectResponse("/", status_code=HTTPStatus.SEE_OTHER)

    _add_progress_routes(app, settings)

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception) -> Response:
        log.exception("Unhandled error", exc_info=exc)
        response = templates.TemplateResponse(
            request,
            "error.html",
            {"message": GENERIC_ERROR, "hint": ""},
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
        )
        response.headers.update(SECURITY_HEADERS)
        return response

    # Last added is outermost: headers wrap logging, which wraps the host check.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    app.middleware("http")(log_requests)
    app.middleware("http")(add_security_headers)

    return app
