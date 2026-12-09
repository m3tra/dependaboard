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
from starlette.types import Receive, Scope, Send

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
    fix_unknown_repo_count,
    parse_view_params,
    rate_limit_banner,
    severity_counts,
    severity_href,
    sort_alerts,
    sort_href,
)

LOCAL_IP = "127.0.0.1"
ALLOWED_HOSTS = [LOCAL_IP, "localhost"]
_DEFAULT_HTTP_PORT = 80
FIRST_LOAD_WAIT_SECONDS = 1.0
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


class RefreshCancelled(Exception):
    """The shared fetch was cancelled by the user while a caller waited on it."""


class SnapshotCache:
    """Holds the latest snapshot; concurrent refreshes collapse into one fetch."""

    def __init__(self, fetcher: Fetcher, progress: Progress | None = None) -> None:
        self._fetcher = fetcher
        self._snapshot: Snapshot | None = None
        self._inflight: asyncio.Task[Snapshot] | None = None
        # Outcome of a fetch nobody was waiting on (loading page, background
        # refresh); shown once on the next page load, then forgotten.
        self._failure: Exception | None = None
        self.progress = progress if progress is not None else Progress()
        self.state = "idle"
        self.message = ""

    @property
    def snapshot(self) -> Snapshot | None:
        return self._snapshot

    async def get(self) -> Snapshot:
        if self._snapshot is not None:
            return self._snapshot
        return await self.refresh()

    async def get_within(self, seconds: float) -> Snapshot | None:
        """Snapshot if it is ready (or arrives within `seconds`), else None.

        Giving up waiting does not stop the fetch; it keeps running in the background.
        """
        if self._snapshot is not None:
            return self._snapshot
        try:
            return await asyncio.wait_for(self.refresh(), seconds)
        except TimeoutError:
            return None

    def take_failure(self) -> Exception | None:
        """Return and forget the stored outcome of an unwatched failed fetch."""
        failure, self._failure = self._failure, None
        return failure

    async def _fetch(self) -> Snapshot:
        """The one real fetch; every caller path goes through here."""
        try:
            self._snapshot = await self._fetcher()
        except FetchError as err:
            log.warning("Refresh failed: %s", err.status.value)
            self.state, self.message = "error", err.message
            self._failure = err
            raise
        except asyncio.CancelledError:
            # A newer fetch may already own the state; only the current one reports.
            if asyncio.current_task() is self._inflight:
                self.state, self.message = "cancelled", ""
            raise
        except Exception as exc:
            log.exception("Refresh crashed")
            _mark_traceback_logged(exc)  # the 500 handler must not log it again
            self.state, self.message = "error", GENERIC_ERROR
            self._failure = FetchError(RepoStatus.ERROR, GENERIC_ERROR)
            raise
        self.state = "done"
        return self._snapshot

    def _ensure_fetch(self) -> asyncio.Task[Snapshot]:
        """Return the running fetch, starting one if none is running."""
        task = self._inflight
        if task is None or task.done():
            self.state, self.message = "running", ""
            self._failure = None
            self.progress.reset(0)
            task = asyncio.create_task(self._fetch())
            # Mark the error retrieved even if every waiter was cancelled.
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self._inflight = task
        return task

    async def refresh(self) -> Snapshot:
        """Fetch once; callers that arrive mid-fetch share its result or error."""
        task = self._ensure_fetch()
        try:
            # shield: cancelling one waiter must not cancel the shared fetch.
            return await asyncio.shield(task)
        except Exception:
            self._failure = None  # delivered to this caller; nothing to show later
            raise
        except asyncio.CancelledError:
            # Fetch cancelled under a live waiter: report it. A cancelled waiter
            # (its own task is being cancelled) must keep propagating.
            current = asyncio.current_task()
            if task.cancelled() and not (current and current.cancelling()):
                self._failure = None
                raise RefreshCancelled from None
            raise

    def start_refresh(self) -> None:
        """Start a fetch in the background; a running one is not restarted."""
        self._ensure_fetch()

    def cancel(self) -> bool:
        """Cancel the running fetch, if any; the previous snapshot is kept."""
        task = self._inflight
        if task is None or task.done():
            return False
        self.state, self.message = "cancelled", ""
        self._failure = RefreshCancelled()
        task.cancel()
        # Detach now so a refresh started right away gets a fresh fetch instead of
        # joining this dying one.
        self._inflight = None
        return True

    async def aclose(self) -> None:
        """Cancel a running fetch (app shutdown)."""
        task = self._inflight
        if task is None or task.done():
            return
        task.cancel()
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
        "charts": chart_data(shown, now, filter_alerts(snapshot.closed, params)),
        "rate_limit_banner": rate_limit_banner(snapshot.rate_limits, now),
        "closed_unavailable": sum(
            1
            for r in snapshot.results
            if r.status is RepoStatus.OK
            and not r.closed_ok
            and (params.repo is None or r.repo == params.repo)
        ),
        "age_days": age_days,
        "total_repos": len(snapshot.results),
        "overall_counts": severity_counts(alerts),
        "total_open": len(alerts),
        "affected_repos": affected_repo_count(alerts),
        "fix_unknown_repos": fix_unknown_repo_count(alerts),
        "severity_href": severity_href,
        "sort_href": sort_href,
        "sort_keys": list(SortKey),
        "filtered": any(
            (
                params.severity,
                params.repo,
                params.ecosystem,
                not params.show_dev,
                not params.show_transitive,
            )
        ),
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

    @app.post("/refresh/cancel")
    async def refresh_cancel(request: Request) -> Response:
        if not is_same_origin(request, settings):
            log.warning("Rejected cross-origin POST %r", request.url.path)
            return PlainTextResponse("Forbidden", status_code=HTTPStatus.FORBIDDEN)
        app.state.cache.cancel()
        return JSONResponse(app.state.cache.status())

    @app.get("/refresh/status")
    async def refresh_status() -> Response:
        return JSONResponse(app.state.cache.status())


async def _first_snapshot(cache: SnapshotCache, wait: float) -> Snapshot | None:
    """Snapshot for the index page, or None if the first fetch is still running.

    A fetch that failed or was cancelled while nobody was waiting (the loading
    page was showing) is raised here once, so the user sees it, and the next load
    starts a fresh attempt.
    """
    if cache.snapshot is None:
        failure = cache.take_failure()
        if failure is not None:
            raise failure
    return await cache.get_within(wait)


def _failure_page(
    templates: Jinja2Templates, request: Request, failure: FetchError | RefreshCancelled
) -> Response:
    if isinstance(failure, RefreshCancelled):
        return templates.TemplateResponse(
            request,
            "error.html",
            {"message": "Refresh cancelled. Retry to load the alerts.", "hint": ""},
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
        )
    hint = AUTH_HINT if failure.status is RepoStatus.FORBIDDEN else ""
    return templates.TemplateResponse(
        request,
        "error.html",
        {"message": failure.message, "hint": hint},
        status_code=HTTPStatus.BAD_GATEWAY,
    )


def _add_page_routes(
    app: FastAPI,
    settings: Settings,
    templates: Jinja2Templates,
    clock: Callable[[], datetime],
    first_load_wait: float,
) -> None:
    @app.get("/")
    async def index(request: Request) -> Response:
        try:
            snapshot = await _first_snapshot(app.state.cache, first_load_wait)
        except (FetchError, RefreshCancelled) as failure:
            return _failure_page(templates, request, failure)
        if snapshot is None:
            return templates.TemplateResponse(request, "loading.html", {})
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
            return _failure_page(templates, request, err)
        except RefreshCancelled:
            pass  # cancelled by the user: just go back to the page
        return RedirectResponse("/", status_code=HTTPStatus.SEE_OTHER)


_LOGGED_KEY = "dependaboard.logged"
_TRACEBACK_LOGGED = "_dependaboard_traceback_logged"


def _mark_traceback_logged(exc: BaseException) -> None:
    setattr(exc, _TRACEBACK_LOGGED, True)


def _traceback_logged(exc: BaseException) -> bool:
    return getattr(exc, _TRACEBACK_LOGGED, False) is True


class _App(FastAPI):
    """FastAPI that does not hand an already-logged error to the server again.

    Starlette's outermost layer re-raises every unhandled exception after the 500
    handler has answered, so uvicorn would log a second traceback for it.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        except Exception:
            if not scope.get(_LOGGED_KEY):
                raise


def create_app(
    fetcher: Fetcher,
    settings: Settings,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    progress: Progress | None = None,
    first_load_wait: float = FIRST_LOAD_WAIT_SECONDS,
) -> FastAPI:
    cache = SnapshotCache(fetcher, progress)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        yield
        await cache.aclose()

    app = _App(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.cache = cache
    app.state.settings = settings
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    env = Environment(
        loader=PackageLoader("dependaboard", "templates"), autoescape=True
    )
    templates = Jinja2Templates(env=env)

    _add_page_routes(app, settings, templates, clock, first_load_wait)
    _add_progress_routes(app, settings)

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception) -> Response:
        if not _traceback_logged(exc):
            log.exception("Unhandled error", exc_info=exc)
        request.scope[_LOGGED_KEY] = True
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
