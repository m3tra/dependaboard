"""FastAPI app: snapshot cache, routes and server-rendered templates."""

import contextlib
import logging
import time
from collections import Counter
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, tzinfo
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import Any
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

from dependaboard.cache import (
    GENERIC_ERROR,
    RefreshCancelled,
    RefreshLimited,
    SnapshotCache,
    traceback_logged,
)
from dependaboard.fix_command import (
    fix_command,
    fix_folder,
    fix_note,
    fix_version,
    shared_command,
    shared_notes,
)
from dependaboard.github import (
    Access,
    Fetcher,
    FetchError,
    Progress,
    Setup,
    SetupNeeded,
)
from dependaboard.github_login import INSTALL_URL, REVOKE_URL, VERIFY_URL
from dependaboard.login_flow import LoginFlow, LoginState
from dependaboard.models import (
    Alert,
    RepoStatus,
    Severity,
    Snapshot,
    safe_repo_settings_url,
    safe_repo_url,
)
from dependaboard.sbom import search_sboms
from dependaboard.sbom_cache import SbomCache
from dependaboard.seen import Seen, gone_count, new_alerts
from dependaboard.store import SeenStore, SnapshotStore
from dependaboard.view import (
    MAX_SEARCH,
    TOP_REPOS,
    TREND_RANGES,
    Grouping,
    SortKey,
    Step,
    ViewParams,
    age_days,
    alert_groups,
    alerts_off_warning,
    bar_shares,
    checks_view,
    clear_href,
    config_missing,
    coverage,
    dev_sections,
    filter_alerts,
    fix_unknown_repo_count,
    group_href,
    is_filtered,
    matching,
    new_href,
    next_action,
    package_groups,
    parse_view_params,
    rate_limit_banner,
    repo_bars,
    repo_href,
    repo_names,
    seen_href,
    severity_counts,
    severity_href,
    sort_alerts,
    sort_href,
    step,
    step_counts,
    step_href,
    step_label,
    step_phrase,
    to_query,
    trend_data,
    trend_ignores,
    unfixed_href,
)
from dependaboard.wording import (
    counted,
    installed,
    installed_all,
    likely,
    odds,
    section_title,
    trend_note,
    watch_title,
    when,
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
log = logging.getLogger("dependaboard")
http_log = logging.getLogger("dependaboard.http")
STATIC_DIR = Path(__file__).parent / "static"
AUTH_HINT = (
    "Check GITHUB_TOKEN. A fine-grained token needs Dependabot alerts: read, "
    "a classic one security_events."
)
SIGN_IN_HINT = "Sign out and sign in again."
# Ecosystems with a drawing in static/vendor/logos.svg.
LOGOS = frozenset(
    {
        "actions",
        "composer",
        "erlang",
        "go",
        "maven",
        "npm",
        "nuget",
        "pip",
        "pub",
        "rubygems",
        "rust",
        "swift",
    }
)
# What templates call that depends on no request.
TEMPLATE_HELPERS: dict[str, Any] = {
    "age_days": age_days,
    "checks_view": checks_view,
    "clear_href": clear_href,
    "counted": counted,
    "dev_sections": dev_sections,
    "fix_command": fix_command,
    "fix_folder": fix_folder,
    "fix_note": fix_note,
    "fix_version": fix_version,
    "group_href": group_href,
    "groupings": list(Grouping),
    "install_url": INSTALL_URL,
    "installed": installed,
    "installed_all": installed_all,
    "likely": likely,
    "logos": LOGOS,
    "new_href": new_href,
    "next_action": next_action,
    "odds": odds,
    "repo_href": repo_href,
    "repo_url": safe_repo_url,
    "revoke_url": REVOKE_URL,
    "section_title": section_title,
    "settings_url": safe_repo_settings_url,
    "severity_href": severity_href,
    "unfixed_href": unfixed_href,
    "shared_command": shared_command,
    "shared_notes": shared_notes,
    "sort_href": sort_href,
    "sort_keys": list(SortKey),
    "step": step,
    "step_href": step_href,
    "step_label": step_label,
    "step_phrase": step_phrase,
    "verify_url": VERIFY_URL,
}


@dataclass(frozen=True)
class Settings:
    port: int
    first_load_wait: float = FIRST_LOAD_WAIT_SECONDS
    tz: tzinfo | None = None  # None is the zone of this computer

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


def _refuse_other_origin(request: Request, settings: Settings) -> Response | None:
    if is_same_origin(request, settings):
        return None
    log.warning("Rejected cross-origin POST %r", request.url.path)
    return PlainTextResponse("Forbidden", status_code=HTTPStatus.FORBIDDEN)


def _known_values(snapshot: Snapshot) -> tuple[list[str], list[str]]:
    """Repos and ecosystems a request may filter by."""
    alerts = snapshot.alerts
    repos = {a.repo for a in alerts} | {r.repo for r in snapshot.results}
    return sorted(repos), sorted({a.ecosystem for a in alerts})


def _sbom_context(
    sboms: SbomCache | None, snapshot: Snapshot, context: dict[str, object]
) -> dict[str, object]:
    """SBOM matches for the search, if there is one."""
    params = context["params"]
    if sboms is None or not isinstance(params, ViewParams) or not params.search:
        return {"sbom": None}
    repos = [r.repo for r in snapshot.results]
    found = search_sboms(sboms.sboms, repos, snapshot.alerts, params)
    return {"sbom": found}


def _heading_context(
    snapshot: Snapshot, params: ViewParams, pool: list[Alert], seen: Seen
) -> dict[str, object]:
    """The total, the severity bar and what changed since the last mark."""
    alerts = snapshot.alerts
    counts = severity_counts(matching(pool, replace(params, severity=None)))
    if params.severity is not Severity.UNKNOWN and not any(
        a.severity is Severity.UNKNOWN for a in alerts
    ):
        del counts[Severity.UNKNOWN]
    return {
        "total_open": len(alerts),
        "severity_counts": counts,
        "bar_shares": bar_shares(counts),
        "seen_at": seen.at,
        "new_total": len(new_alerts(alerts, seen)),
        "closed_total": gone_count(snapshot.results, seen),
        "seen_href": seen_href(params, snapshot.fetched_at),
    }


def _filter_context(
    snapshot: Snapshot, params: ViewParams, pool: list[Alert], shown: list[Alert]
) -> dict[str, object]:
    """The tabs, the filter row and how much of the list is shown."""
    alerts = snapshot.alerts
    repos, ecosystems = _known_values(snapshot)
    # Alerts without a fix are counted on their tab also while they are hidden.
    counts = step_counts(
        matching(pool, replace(params, action=None, show_unfixed=True))
    )
    unfixed = counts[Step.NO_FIX]
    in_use = {step(a) for a in alerts} | {params.action}
    per_ecosystem = Counter(
        a.ecosystem for a in matching(pool, replace(params, ecosystem=None))
    )
    grouped = params.group is Grouping.PACKAGE
    groups = package_groups(shown) if grouped else alert_groups(shown)
    return {
        "step_total": sum(counts.values()) - (0 if params.show_unfixed else unfixed),
        "step_counts": {s: n for s, n in counts.items() if s in in_use},
        "names": repo_names(repos),
        "ecosystems": {name: per_ecosystem[name] for name in ecosystems},
        "groups": groups,
        "noun": "package" if grouped else "alert",
        "shown_count": len(groups) if grouped else len(shown),
        "all_count": len(package_groups(alerts)) if grouped else len(alerts),
        # Showing them fills only the "All" tab.
        "hidden_unfixed": 0 if params.show_unfixed or params.action else unfixed,
        "filtered": is_filtered(params),
    }


def _watch_context(snapshot: Snapshot) -> dict[str, object]:
    """Repositories without alerts or version updates, and unreadable ones."""
    off = alerts_off_warning(snapshot.results)
    unread = coverage(snapshot.results).unknown
    total = sum(not r.archived for r in snapshot.results)
    return {
        "watch_title": watch_title(len(off), len(unread), total),
        "alerts_off": off,
        "no_config": config_missing(snapshot.results),
        "unread": unread,
    }


def _trend_context(
    snapshot: Snapshot, params: ViewParams, now: datetime
) -> dict[str, object]:
    # Closed alerts lack the data for the other filters, see `trend_ignores`.
    trend = trend_data(
        filter_alerts(snapshot.alerts, params),
        filter_alerts(snapshot.closed, params),
        now,
    )
    return {
        "trend": trend,
        "trend_notes": {
            days: trend_note(trend["labels"], trend["all"], days)
            for days in TREND_RANGES
        },
        "trend_ignores": trend_ignores(
            params, unfixed=any(step(a) is Step.NO_FIX for a in snapshot.alerts)
        ),
        "closed_unavailable": sum(
            1
            for r in snapshot.results
            if r.status is RepoStatus.OK
            and not r.closed_ok
            and (params.repo is None or r.repo == params.repo)
        ),
    }


def _repo_context(
    snapshot: Snapshot, params: ViewParams, pool: list[Alert]
) -> dict[str, object]:
    watched = coverage(snapshot.results).on
    bars = repo_bars(matching(pool, replace(params, repo=None)), params.repo)
    # The selected one stays in sight: a click on it clears it.
    folded = [bar for bar in bars[TOP_REPOS:] if bar.repo != params.repo]
    return {
        "repo_bars": [bar for bar in bars if bar not in folded],
        "folded_bars": folded,
        "quiet_repos": [r for r in watched if not r.alerts],
    }


def _index_context(
    snapshot: Snapshot, request: Request, now: datetime, seen: Seen, tz: tzinfo | None
) -> dict[str, object]:
    alerts = snapshot.alerts
    repos, ecosystems = _known_values(snapshot)
    params = parse_view_params(request.query_params, repos, ecosystems)
    # Numbers beside a filter count what the other filters leave over.
    pool = new_alerts(alerts, seen) if params.new_only else alerts
    shown = sort_alerts(matching(pool, params), params.sort, params.desc)
    page = {
        "params": params,
        "max_search": MAX_SEARCH,
        "new_count": lambda some: len(new_alerts(some, seen)),
        "fetched_at": snapshot.fetched_at.astimezone(UTC),
        "now": now,
        "when": partial(when, now=now, tz=tz),
        "rate_limit_banner": rate_limit_banner(snapshot.rate_limits, now),
        "fix_unknown_repos": fix_unknown_repo_count(alerts),
    }
    return (
        page
        | _heading_context(snapshot, params, pool, seen)
        | _filter_context(snapshot, params, pool, shown)
        | _watch_context(snapshot)
        | _trend_context(snapshot, params, now)
        | _repo_context(snapshot, params, pool)
    )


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


def _retry_headers(limited: RefreshLimited) -> dict[str, str]:
    return {"Retry-After": str(limited.retry_after)}


def _add_progress_routes(app: FastAPI, settings: Settings) -> None:
    @app.post("/refresh/start")
    async def refresh_start(request: Request) -> Response:
        if refused := _refuse_other_origin(request, settings):
            return refused
        try:
            app.state.cache.start_refresh()
        except RefreshLimited as limited:
            return JSONResponse(
                {"retry_after": limited.retry_after},
                status_code=HTTPStatus.TOO_MANY_REQUESTS,
                headers=_retry_headers(limited),
            )
        return JSONResponse(app.state.cache.status(), status_code=HTTPStatus.ACCEPTED)

    @app.post("/refresh/cancel")
    async def refresh_cancel(request: Request) -> Response:
        if refused := _refuse_other_origin(request, settings):
            return refused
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
    login = request.app.state.login
    if isinstance(failure, SetupNeeded) and login is not None:
        return _setup_page(templates, request, failure.setup, login)
    if isinstance(failure, RefreshCancelled):
        return templates.TemplateResponse(
            request,
            "error.html",
            {"message": "Refresh cancelled. Retry to load the alerts.", "hint": ""},
            status_code=HTTPStatus.SERVICE_UNAVAILABLE,
        )
    hint = ""
    if failure.status is RepoStatus.FORBIDDEN:
        hint = AUTH_HINT if login is None else SIGN_IN_HINT
    return templates.TemplateResponse(
        request,
        "error.html",
        {"message": failure.message, "hint": hint},
        status_code=HTTPStatus.BAD_GATEWAY,
    )


_FAILED_TRIES = (LoginState.EXPIRED, LoginState.DENIED, LoginState.FAILED)


def _setup_page(
    templates: Jinja2Templates,
    request: Request,
    setup: Setup,
    login: LoginFlow,
) -> Response:
    """Sign in, enter the code, or choose repositories."""
    context: dict[str, object] = {"view": "start", "notice": ""}
    if setup is Setup.CHOOSE_REPOS:
        context["view"] = "choose"
    elif login.state is LoginState.WAITING:
        context |= {"view": "code", "user_code": login.user_code}
    elif login.state in _FAILED_TRIES:
        context["notice"] = login.state.value
    elif setup is Setup.ENDED:
        context["notice"] = "ended"
    elif login.state is LoginState.SIGNED_OUT:
        context["notice"] = "signed_out"
    return templates.TemplateResponse(request, "signin.html", context)


def _limited_page(
    templates: Jinja2Templates, request: Request, limited: RefreshLimited
) -> Response:
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "heading": "Refreshed a moment ago",
            "message": (
                "Refresh is limited to once a minute. "
                f"Try again in {limited.retry_after} s."
            ),
            "hint": "",
            "back": True,
        },
        status_code=HTTPStatus.TOO_MANY_REQUESTS,
        headers=_retry_headers(limited),
    )


def _add_page_routes(
    app: FastAPI,
    settings: Settings,
    templates: Jinja2Templates,
    clock: Callable[[], datetime],
) -> None:
    @app.get("/")
    async def index(request: Request) -> Response:
        try:
            snapshot = await _first_snapshot(app.state.cache, settings.first_load_wait)
        except (FetchError, RefreshCancelled) as failure:
            return _failure_page(templates, request, failure)
        if snapshot is None:
            return templates.TemplateResponse(request, "loading.html", {})
        cache, sboms = app.state.cache, app.state.sboms
        if sboms is not None and cache.state != "running":
            sboms.ensure([r.repo for r in snapshot.results])
        context = _index_context(
            snapshot, request, clock(), app.state.seen.since(snapshot), settings.tz
        )
        context |= _sbom_context(sboms, snapshot, context) | {
            "refreshing": cache.state == "running",
            "refresh_error": cache.message if cache.state == "error" else "",
        }
        return templates.TemplateResponse(request, "index.html", context)


def _add_refresh_route(
    app: FastAPI, settings: Settings, templates: Jinja2Templates
) -> None:
    @app.post("/refresh")
    async def refresh(request: Request) -> Response:
        if refused := _refuse_other_origin(request, settings):
            return refused
        try:
            await app.state.cache.refresh()
        except SetupNeeded as needed:
            app.state.cache.show_later(needed)
        except FetchError as err:
            return _failure_page(templates, request, err)
        except RefreshLimited as limited:
            return _limited_page(templates, request, limited)
        except RefreshCancelled:
            pass  # cancelled by the user: just go back to the page
        return RedirectResponse("/", status_code=HTTPStatus.SEE_OTHER)


def _add_seen_route(app: FastAPI, settings: Settings) -> None:
    @app.post("/seen")
    async def seen(request: Request) -> Response:
        if refused := _refuse_other_origin(request, settings):
            return refused
        snapshot = app.state.cache.snapshot
        if snapshot is None:
            return RedirectResponse("/", status_code=HTTPStatus.SEE_OTHER)
        # Newer data may have arrived that the user has not looked at yet.
        if request.query_params.get("at") == snapshot.fetched_at.isoformat():
            app.state.seen.mark(snapshot)
        params = parse_view_params(request.query_params, *_known_values(snapshot))
        view = to_query(replace(params, new_only=False))
        return RedirectResponse(f"{view}#changes", status_code=HTTPStatus.SEE_OTHER)


def _add_login_routes(
    app: FastAPI, settings: Settings, templates: Jinja2Templates, login: LoginFlow
) -> None:
    home = partial(RedirectResponse, "/", status_code=HTTPStatus.SEE_OTHER)

    @app.post("/login/start")
    async def login_start(request: Request) -> Response:
        if refused := _refuse_other_origin(request, settings):
            return refused
        await login.start()
        return home()

    @app.post("/login/cancel")
    async def login_cancel(request: Request) -> Response:
        if refused := _refuse_other_origin(request, settings):
            return refused
        login.cancel()
        return home()

    @app.get("/login/status")
    async def login_status() -> Response:
        return JSONResponse({"state": login.state.value})

    @app.post("/login/sign-out")
    async def sign_out(request: Request) -> Response:
        if refused := _refuse_other_origin(request, settings):
            return refused
        left = _forget_everything(app, login)
        if not left:
            return home()
        return templates.TemplateResponse(
            request,
            "error.html",
            {
                "heading": "Not everything was deleted",
                "message": "These files are still here. Delete them yourself:",
                "items": left,
                "back": True,
            },
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
        )


def _forget_everything(app: FastAPI, login: LoginFlow) -> list[str]:
    """Delete the sign-in and all it fetched; what could not be deleted."""
    state = app.state
    steps = [
        (login.sign_out, login.path),
        (state.cache.forget, state.cache.path),
        (state.seen.clear, state.seen.path),
    ]
    if state.sboms is not None:
        steps.append((state.sboms.forget, state.sboms.path))
    # Every step runs, even after one that failed.
    return [str(path) for remove, path in steps if not remove()]


_LOGGED_KEY = "dependaboard.logged"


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


def create_app(  # noqa: PLR0913, PLR0917  # optional collaborators
    fetcher: Fetcher,
    settings: Settings,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    progress: Progress | None = None,
    store: SnapshotStore | None = None,
    seen: SeenStore | None = None,
    sboms: SbomCache | None = None,
    login: LoginFlow | None = None,
    access: Access | None = None,
) -> FastAPI:
    """`login` is only there when no token is set; `access` says who is signed in."""
    owner = (lambda: "") if access is None else access.key
    cache = SnapshotCache(fetcher, progress, clock, store=store, owner=owner)

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        yield
        if login is not None:
            await login.aclose()
        if sboms is not None:
            await sboms.aclose()
        await cache.aclose()
        if access is not None:
            await access.aclose()

    app = _App(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.cache = cache
    app.state.sboms = sboms
    app.state.login = login
    app.state.seen = seen or SeenStore(None)
    app.state.settings = settings
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    env = Environment(
        loader=PackageLoader("dependaboard", "templates"), autoescape=True
    )
    env.globals.update(TEMPLATE_HELPERS)
    templates = Jinja2Templates(
        env=env,
        context_processors=[
            lambda _request: {"account": None if access is None else access.account}
        ],
    )

    _add_page_routes(app, settings, templates, clock)
    _add_refresh_route(app, settings, templates)
    _add_seen_route(app, settings)
    _add_progress_routes(app, settings)
    if login is not None:
        _add_login_routes(app, settings, templates, login)

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception) -> Response:
        if not traceback_logged(exc):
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
