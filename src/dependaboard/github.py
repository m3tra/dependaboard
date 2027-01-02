"""Read-only GitHub client. `_get` and `_post_query` are the only API senders."""

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from http import HTTPStatus
from typing import Protocol, TypedDict, TypeGuard, Unpack
from urllib.parse import urlparse

import httpx

from dependaboard.fix_command import npm_lock_path
from dependaboard.models import (
    PULL_DENIED,
    ROLLUP_DENIED,
    Alert,
    ClosedAlert,
    FixFailure,
    FixStatus,
    OpenPr,
    RateLimit,
    RateLimitSource,
    Repo,
    RepoResult,
    RepoStatus,
    Snapshot,
    classify_pr_checks,
    make_fix_failure,
    parse_alert,
    parse_closed_alert,
    parse_repo,
    safe_github_url,
)
from dependaboard.npm_lock import check_update

logger = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
API_HOST = urlparse(API_BASE).hostname
API_VERSION = "2022-11-28"
MAX_PAGES = 50
CONCURRENCY = 8
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
PER_PAGE = 100
CLOSED_STATES = "fixed,dismissed,auto_dismissed"
CONFIG_FILES = ("dependabot.yml", "dependabot.yaml")
_HTTPS_PORT = 443
_MSG_UNEXPECTED = "Unexpected response from GitHub"
_MSG_REJECTED = "Token rejected (invalid or expired)"
_MSG_RATE_LIMITED = "GitHub rate limit reached"
_RATELIMIT_HEADER = "x-ratelimit-remaining"
_MS_PER_SECOND = 1000
GRAPHQL_PATH = "/graphql"
_RAW_FILE = {"Accept": "application/vnd.github.raw+json"}
SBOM_POLLS = 30
_LOGIN = re.compile(r"[A-Za-z0-9_-]{1,100}")
_SBOM_WAIT_MAX = 5
_SBOM_REPORT_PATH = re.compile(
    r"/repos/[^/]+/[^/]+/dependency-graph/sbom/fetch-report/[A-Za-z0-9-]+"
)
# The only GraphQL document this app sends. Read-only; variables carry all input.
FIX_QUERY = """query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    vulnerabilityAlerts(first: 100, states: [OPEN], after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        dependabotUpdate {
          pullRequest {
            url state isDraft mergeable mergeStateStatus
            statusCheckRollup { state }
          }
          error { title errorType } }
      }
    }
  }
}"""


class _Sent(TypedDict, total=False):
    params: Mapping[str, str | int] | None
    json: Mapping[str, object]
    headers: Mapping[str, str]


class FetchError(Exception):
    def __init__(self, status: RepoStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class TokenRejected(FetchError):
    """GitHub answered 401."""


class Setup(StrEnum):
    """What the user has to do before there can be alerts."""

    SIGN_IN = "sign_in"
    ENDED = "ended"
    CHOOSE_REPOS = "choose_repos"


_SETUP_MESSAGES = {
    Setup.SIGN_IN: "Not signed in",
    Setup.ENDED: "Your sign-in has ended",
    Setup.CHOOSE_REPOS: "No repositories chosen",
}


class SetupNeeded(FetchError):
    def __init__(self, setup: Setup) -> None:
        super().__init__(RepoStatus.FORBIDDEN, _SETUP_MESSAGES[setup])
        self.setup = setup


class Access(Protocol):
    """Hands out a token that works now."""

    @property
    def account(self) -> str | None:
        """Who is signed in; None for a token the user set."""

    async def token(self) -> str: ...

    def rejected(self, token: str) -> None:
        """GitHub answered 401 to this token."""

    def key(self) -> str:
        """Names whose alerts these are. Secret for a token the user set."""

    async def aclose(self) -> None:
        """Finish what must not be cut off (app shutdown)."""


def build_client(token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=API_BASE,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "dependaboard",
        },
        timeout=TIMEOUT,
        follow_redirects=False,
        limits=httpx.Limits(max_connections=CONCURRENCY),
    )


def is_allowed_next_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname == API_HOST
        and parsed.username is None
        and parsed.password is None
        and port in (None, _HTTPS_PORT)
    )


# Error path ends .../nodes/<i>/dependabotUpdate/pullRequest/statusCheckRollup.
_NODE_INDEX_FROM_END = -4
_PULL_FIELD = "pullRequest"
_NODE_INDEX_BEFORE_PULL = 2
_RESET_HEADER = "x-ratelimit-reset"
_RETRY_AFTER_HEADER = "retry-after"
_RESET_HORIZON = timedelta(hours=24)


def _digits(value: str | None) -> int | None:
    """Plain ASCII digits only; headers are untrusted."""
    if value is None or not (value.isascii() and value.isdigit()):
        return None
    try:
        return int(value)
    except ValueError:  # absurdly long digit strings
        return None


def _retry_after_reset(value: str | None, now: datetime) -> datetime | None:
    seconds = _digits(value)
    try:
        return None if seconds is None else now + timedelta(seconds=seconds)
    except OverflowError:
        return None


def _epoch_reset(value: str | None) -> datetime | None:
    epoch = _digits(value)
    try:
        return None if epoch is None else datetime.fromtimestamp(epoch, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def parse_reset(headers: Mapping[str, str], now: datetime) -> datetime | None:
    """First plausible reset (later than now, within 24 h); `retry-after` wins."""
    candidates = (
        _retry_after_reset(headers.get(_RETRY_AFTER_HEADER), now),
        _epoch_reset(headers.get(_RESET_HEADER)),
    )
    for reset in candidates:
        if reset is not None and now < reset <= now + _RESET_HORIZON:
            return reset
    return None


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    message = body.get("message")
    return message.lower() if isinstance(message, str) else ""


def classify_error(response: httpx.Response) -> FetchError:
    code = response.status_code
    message = _error_message(response) if code == HTTPStatus.FORBIDDEN else ""
    if (
        code == HTTPStatus.TOO_MANY_REQUESTS
        or (
            code == HTTPStatus.FORBIDDEN
            and response.headers.get(_RATELIMIT_HEADER) == "0"
        )
        or (code == HTTPStatus.FORBIDDEN and "retry-after" in response.headers)
        or "secondary rate limit" in message
    ):
        return FetchError(RepoStatus.RATE_LIMITED, _MSG_RATE_LIMITED)
    if code == HTTPStatus.UNAUTHORIZED:
        return TokenRejected(RepoStatus.FORBIDDEN, _MSG_REJECTED)
    if code == HTTPStatus.FORBIDDEN:
        if "disabled" in message or "not available" in message:
            return FetchError(RepoStatus.ALERTS_DISABLED, "Dependabot alerts are off")
        return FetchError(
            RepoStatus.FORBIDDEN, "Token lacks access (needs Dependabot alerts: read)"
        )
    return FetchError(RepoStatus.ERROR, f"GitHub returned HTTP {code}")


@dataclass
class Progress:
    """Mutable repo counter shared between the fetcher and the status endpoint."""

    total: int = 0
    done: int = 0

    def reset(self, total: int) -> None:
        self.total = total
        self.done = 0

    def advance(self) -> None:
        self.done += 1


def _only_pull_request_errors(errors: object) -> bool:
    """True when every error is an unreadable `pullRequest` field or one inside it.

    A token without pull-request access still gets the fix status back, so
    the data is usable; only the PR link is missing.
    """
    return (
        isinstance(errors, list)
        and bool(errors)
        and all(
            isinstance(e, dict)
            and isinstance(e.get("path"), list)
            and "pullRequest" in e["path"]
            for e in errors
        )
    )


def _denied_pull(
    data: dict[str, object], path: list[object]
) -> dict[str, object] | None:
    """The `pullRequest` dict an error path (`.../nodes/<i>/...`) points at."""
    connection = _as_dict(_as_dict(data.get("repository")).get("vulnerabilityAlerts"))
    nodes = connection.get("nodes")
    index = path[_NODE_INDEX_FROM_END]
    if not isinstance(nodes, list) or not isinstance(index, int):
        return None
    if not 0 <= index < len(nodes):
        return None
    update = _as_dict(_as_dict(nodes[index]).get("dependabotUpdate"))
    pull = update.get("pullRequest")
    return pull if isinstance(pull, dict) else None


def _as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _mark_denied_rollups(data: dict[str, object], errors: list[object]) -> None:
    """Flag each PR whose check results the token may not read.

    Without this a denied field looks the same as a PR that has no checks.
    """
    for error in errors:
        path = error.get("path") if isinstance(error, dict) else None
        if not isinstance(path, list) or path[-1:] != ["statusCheckRollup"]:
            continue
        if len(path) < -_NODE_INDEX_FROM_END:
            continue
        pull = _denied_pull(data, path)
        if pull is not None:
            pull["statusCheckRollup"] = {"state": ROLLUP_DENIED}


def _denied_update(data: dict[str, object], error: object) -> dict[str, object] | None:
    """The `dependabotUpdate` dict whose `pullRequest` this error is about."""
    path = error.get("path") if isinstance(error, dict) else None
    if not isinstance(path, list) or _PULL_FIELD not in path:
        return None
    position = path.index(_PULL_FIELD) - _NODE_INDEX_BEFORE_PULL
    index = path[position] if position >= 0 else None
    connection = _as_dict(_as_dict(data.get("repository")).get("vulnerabilityAlerts"))
    nodes = connection.get("nodes")
    if not isinstance(nodes, list):
        return None
    if not isinstance(index, int) or isinstance(index, bool):
        return None
    if not 0 <= index < len(nodes):
        return None
    update = _as_dict(nodes[index]).get("dependabotUpdate")
    return update if isinstance(update, dict) else None


def _mark_denied_pulls(data: dict[str, object], errors: list[object]) -> None:
    """Flag each alert whose pull request the token may not read.

    Without this an unreadable PR looks the same as no PR.
    """
    for error in errors:
        update = _denied_update(data, error)
        if update is not None and not isinstance(update.get(_PULL_FIELD), dict):
            update[_PULL_FIELD] = {"state": PULL_DENIED}


def _has_rate_limit_error(errors: object) -> bool:
    return isinstance(errors, list) and any(
        isinstance(e, dict) and e.get("type") == "RATE_LIMITED" for e in errors
    )


def _fix_node(node: object) -> tuple[int, FixFailure | None] | None:
    """Alert number and its fix failure (None when the update has no error)."""
    if not isinstance(node, dict):
        return None
    number = node.get("number")
    if not isinstance(number, int) or isinstance(number, bool):
        return None
    update = node.get("dependabotUpdate")
    error = update.get("error") if isinstance(update, dict) else None
    if not isinstance(error, dict):
        return number, None
    return number, make_fix_failure(error.get("title"))


def _open_pr(node: dict[str, object]) -> OpenPr | None:
    """The alert's Dependabot PR when it is still open and has a safe link."""
    update = node.get("dependabotUpdate")
    pull = update.get("pullRequest") if isinstance(update, dict) else None
    if not isinstance(pull, dict) or pull.get("state") != "OPEN":
        return None
    url = safe_github_url(pull.get("url"))
    return None if url is None else OpenPr(url, classify_pr_checks(pull))


def _pull_denied(node: dict[str, object]) -> bool:
    pull = _as_dict(_as_dict(node.get("dependabotUpdate")).get(_PULL_FIELD))
    return pull.get("state") == PULL_DENIED


def _read_fix_page(
    data: dict[str, object],
    failures: dict[int, FixFailure | None],
    pull_requests: dict[int, OpenPr | None],
) -> tuple[bool, str | None]:
    """Add one page to `failures` and `pull_requests`; return (has_next, cursor).

    In `pull_requests`, None means the token may not read the pull request."""
    repository = data.get("repository")
    connection = (
        repository.get("vulnerabilityAlerts") if isinstance(repository, dict) else None
    )
    if not isinstance(connection, dict) or not isinstance(
        connection.get("nodes"), list
    ):
        raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
    for node in connection["nodes"]:
        parsed = _fix_node(node)
        if parsed is None:
            continue
        number, failure = parsed
        open_pr = _open_pr(node)
        if open_pr is not None:
            pull_requests[number] = open_pr
        elif _pull_denied(node):
            pull_requests.setdefault(number, None)
        if failure is None and failures.get(number) is not None:
            continue  # a failure reported on any page wins for a repeated number
        failures[number] = failure
    page_info = connection.get("pageInfo")
    if not isinstance(page_info, dict) or page_info.get("hasNextPage") is not True:
        return False, None
    cursor = page_info.get("endCursor")
    return True, cursor if isinstance(cursor, str) and cursor else None


def _merge_fix_status(
    alerts: tuple[Alert, ...],
    failures: dict[int, FixFailure | None],
    pull_requests: dict[int, OpenPr | None],
) -> tuple[Alert, ...]:
    merged: list[Alert] = []
    for alert in alerts:
        if alert.number not in failures:
            merged.append(alert)
            continue
        failure = failures[alert.number]
        status = FixStatus.OK if failure is None else FixStatus.FAILED
        open_pr = pull_requests.get(alert.number)
        merged.append(
            replace(
                alert,
                fix_status=status,
                fix_failure=failure,
                pr_url=None if open_pr is None else open_pr.url,
                pr_checks=None if open_pr is None else open_pr.checks,
                pr_denied=open_pr is None and alert.number in pull_requests,
            )
        )
    return tuple(merged)


def _wanted(
    repos: list[Repo], include_forks: bool, include_archived: bool
) -> list[Repo]:
    return [
        repo
        for repo in repos
        if (include_forks or not repo.fork) and (include_archived or not repo.archived)
    ]


def _is_id(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _installation_ids(found: list[object], account: str) -> list[int]:
    """Installations worth asking: not suspended, nor on another account."""
    numbers: list[int] = []
    for entry in map(_as_dict, found):
        number = entry.get("id")
        login = _as_dict(entry.get("account")).get("login")
        other = isinstance(login, str) and login.casefold() != account.casefold()
        if _is_id(number) and not other and entry.get("suspended_at") is None:
            numbers.append(number)
    return numbers


def _limit_source(method: str, closed: bool) -> RateLimitSource:
    if closed:
        return RateLimitSource.CLOSED
    return RateLimitSource.GRAPHQL if method == "POST" else RateLimitSource.REST


def _sbom_report_url(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    url = body.get("sbom_url") if isinstance(body, dict) else None
    if (
        not isinstance(url, str)
        or not is_allowed_next_url(url)
        or not _SBOM_REPORT_PATH.fullmatch(urlparse(url).path)
    ):
        raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
    return url


class GitHubClient:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self.rate_limited = False
        # Separate from `rate_limited`: GraphQL is best-effort enrichment, so its
        # limit must never block the REST fetches that carry the actual alerts.
        self.graphql_rate_limited = False
        # Same reason for the closed-alert history: it must never stop the REST
        # fetches that carry the open alerts.
        self.closed_rate_limited = False
        # The access stopped working during this client's life (HTTP 401).
        self.token_rejected = False
        self.rate_limit_events: dict[RateLimitSource, RateLimit] = {}

    def _record_limit(
        self, source: RateLimitSource, headers: Mapping[str, str]
    ) -> None:
        """Remember the first limit per source, with its reset time when known."""
        reset_at = parse_reset(headers, datetime.now(UTC))
        self.rate_limit_events.setdefault(source, RateLimit(source, reset_at))

    def _is_limited(self, method: str, *, closed: bool = False) -> bool:
        if closed:
            return self.closed_rate_limited or self.rate_limited
        return self.graphql_rate_limited if method == "POST" else self.rate_limited

    def _mark_limited(self, method: str, *, closed: bool = False) -> None:
        if closed:
            self.closed_rate_limited = True
        elif method == "POST":
            self.graphql_rate_limited = True
        else:
            self.rate_limited = True

    async def _request(
        self,
        method: str,
        url: str,
        *,
        closed: bool = False,
        accept: Collection[int] = (),
        **sent: Unpack[_Sent],
    ) -> httpx.Response:
        if self._is_limited(method, closed=closed):
            raise FetchError(RepoStatus.RATE_LIMITED, _MSG_RATE_LIMITED)
        try:
            path = httpx.URL(url).path
        except httpx.InvalidURL as exc:
            logger.warning("Invalid request URL")
            raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED) from exc
        try:
            response = await self._client.request(method, url, **sent)
        except httpx.TimeoutException as exc:
            logger.warning("Timeout fetching %s", path)
            raise FetchError(RepoStatus.ERROR, "GitHub request timed out") from exc
        except httpx.HTTPError as exc:
            logger.warning("Network error fetching %s (%s)", path, type(exc).__name__)
            raise FetchError(
                RepoStatus.ERROR, "Network error talking to GitHub"
            ) from exc
        logger.debug(
            "%s %s -> %d (ratelimit remaining: %s)",
            method,
            path,
            response.status_code,
            response.headers.get(_RATELIMIT_HEADER),
        )
        if response.status_code in accept:
            return response
        if not response.is_success:
            error = classify_error(response)
            if error.status is RepoStatus.RATE_LIMITED:
                self._mark_limited(method, closed=closed)
                self._record_limit(_limit_source(method, closed), response.headers)
            if isinstance(error, TokenRejected):
                self.token_rejected = True
            raise error
        return response

    async def _get(
        self,
        url: str,
        params: Mapping[str, str | int] | None = None,
        *,
        closed: bool = False,
        accept: Collection[int] = (),
        raw: bool = False,
    ) -> httpx.Response:
        sent: _Sent = {"params": params}
        if raw:
            sent["headers"] = _RAW_FILE
        return await self._request("GET", url, closed=closed, accept=accept, **sent)

    async def _post_query(
        self, variables: Mapping[str, str | None]
    ) -> dict[str, object]:
        """Send the one fixed read-only GraphQL query; return its `data` object."""
        response = await self._request(
            "POST", GRAPHQL_PATH, json={"query": FIX_QUERY, "variables": variables}
        )
        try:
            body = response.json()
        except ValueError as exc:
            raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED) from exc
        if not isinstance(body, dict):
            raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
        errors = body.get("errors")
        if errors:
            if _has_rate_limit_error(errors):
                # GraphQL reports its primary rate limit as HTTP 200 + errors.
                self._mark_limited("POST")
                self._record_limit(RateLimitSource.GRAPHQL, response.headers)
                raise FetchError(RepoStatus.RATE_LIMITED, _MSG_RATE_LIMITED)
            if _only_pull_request_errors(errors):
                logger.info("Token cannot read pull requests; PR links are missing")
            else:
                logger.warning("GraphQL response carried errors")
                raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
        data = body.get("data")
        if not isinstance(data, dict):
            raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
        if errors:
            _mark_denied_rollups(data, errors)
            _mark_denied_pulls(data, errors)
        return data

    async def _get_paginated(
        self,
        path: str,
        params: Mapping[str, str | int],
        items_key: str | None = None,
    ) -> list[object]:
        items, _ = await self._paginate(path, params, items_key=items_key)
        return items

    async def _paginate(
        self,
        path: str,
        params: Mapping[str, str | int],
        *,
        closed: bool = False,
        items_key: str | None = None,
    ) -> tuple[list[object], bool]:
        """All items followed by whether every page was read (False if cut short).

        `items_key` names the list in answers that wrap it in an object.
        """
        items: list[object] = []
        url = path
        page_params: Mapping[str, str | int] | None = {**params, "per_page": PER_PAGE}
        for _ in range(MAX_PAGES):
            response = await self._get(url, page_params, closed=closed)
            try:
                data = response.json()
            except ValueError as exc:
                raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED) from exc
            if items_key is not None:
                data = data.get(items_key) if isinstance(data, dict) else None
            if not isinstance(data, list):
                raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
            items.extend(data)
            next_url = response.links.get("next", {}).get("url")
            if not next_url:
                return items, True
            if not is_allowed_next_url(next_url):
                logger.warning(
                    "Refusing to follow off-host pagination link for %s", path
                )
                return items, False
            url, page_params = next_url, None
        logger.warning("Stopped pagination of %s after %d pages", path, MAX_PAGES)
        return items, False

    async def list_owned_repos(
        self, include_forks: bool, include_archived: bool
    ) -> list[Repo]:
        raw = await self._get_paginated("/user/repos", {"affiliation": "owner"})
        repos = [repo for repo in map(parse_repo, raw) if repo is not None]
        return _wanted(repos, include_forks, include_archived)

    async def list_installed_repos(
        self, account: str, include_forks: bool, include_archived: bool
    ) -> list[Repo]:
        """The repos `account` owns and chose when installing the GitHub App."""
        raw: list[object] = []
        found = await self._get_paginated("/user/installations", {}, "installations")
        for number in _installation_ids(found, account):
            path = f"/user/installations/{number}/repositories"
            raw += await self._get_paginated(path, {}, "repositories")
        parsed = [repo for repo in map(parse_repo, raw) if repo is not None]
        repos = [r for r in parsed if r.owner.casefold() == account.casefold()]
        if not repos:
            raise SetupNeeded(Setup.CHOOSE_REPOS)
        return _wanted(repos, include_forks, include_archived)

    async def fetch_account(self) -> tuple[int, str]:
        """ID and name of who the token belongs to."""
        response = await self._get("/user")
        try:
            body = response.json()
        except ValueError:
            body = None
        number, name = (_as_dict(body).get(key) for key in ("id", "login"))
        if (
            not _is_id(number)
            or not isinstance(name, str)
            or not _LOGIN.fullmatch(name)
        ):
            raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
        return number, name

    async def fetch_fix_failures(
        self, repo: Repo, pull_requests: dict[int, OpenPr | None] | None = None
    ) -> dict[int, FixFailure | None]:
        """Map each open alert number to its failed fix attempt, or None.

        Open Dependabot PR urls are added to `pull_requests` when given."""
        pull_requests = {} if pull_requests is None else pull_requests
        failures: dict[int, FixFailure | None] = {}
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            data = await self._post_query(
                {"owner": repo.owner, "name": repo.name, "cursor": cursor}
            )
            has_next, cursor = _read_fix_page(data, failures, pull_requests)
            if not has_next:
                return failures
            if cursor is None:
                logger.warning(
                    "Fix-status page for %s promised more but gave no usable cursor",
                    repo.full_name,
                )
                return failures
        logger.warning(
            "Stopped fix-status pagination for %s after %d pages",
            repo.full_name,
            MAX_PAGES,
        )
        return failures

    async def _enrich(self, repo: Repo, alerts: tuple[Alert, ...]) -> tuple[Alert, ...]:
        """Add fix status. Best effort: on any failure the alerts stay UNKNOWN."""
        if not alerts or self.graphql_rate_limited:
            return alerts
        pull_requests: dict[int, OpenPr | None] = {}
        try:
            failures = await self.fetch_fix_failures(repo, pull_requests)
        except FetchError as err:
            logger.warning(
                "Fix status for %s unavailable: %s", repo.full_name, err.status.value
            )
            return alerts
        except Exception:
            logger.exception(
                "Unexpected error fetching fix status for %s", repo.full_name
            )
            return alerts
        return _merge_fix_status(alerts, failures, pull_requests)

    async def fetch_closed_alerts(
        self, repo: Repo
    ) -> tuple[tuple[ClosedAlert, ...], bool]:
        """Fixed/dismissed alerts for the history chart, and whether all pages were
        read. May raise FetchError."""
        raw, complete = await self._paginate(
            f"/repos/{repo.owner}/{repo.name}/dependabot/alerts",
            {"state": CLOSED_STATES},
            closed=True,
        )
        parsed = (parse_closed_alert(entry, repo.full_name) for entry in raw)
        return tuple(alert for alert in parsed if alert is not None), complete

    async def _fetch_closed_best_effort(
        self, repo: Repo
    ) -> tuple[tuple[ClosedAlert, ...], bool]:
        """Closed alerts and whether they fully loaded. Never raises."""
        try:
            return await self.fetch_closed_alerts(repo)
        except FetchError as err:
            logger.warning(
                "Closed alerts for %s unavailable: %s", repo.full_name, err.status.value
            )
        except Exception:
            logger.exception(
                "Unexpected error fetching closed alerts for %s", repo.full_name
            )
        return (), False

    async def _fetch_config_best_effort(self, repo: Repo) -> bool | None:
        """Whether a dependabot config file exists; None if unknown. Never raises."""
        try:
            for filename in CONFIG_FILES:
                response = await self._get(
                    f"/repos/{repo.owner}/{repo.name}/contents/.github/{filename}",
                    accept=(HTTPStatus.NOT_FOUND,),
                )
                if response.status_code != HTTPStatus.NOT_FOUND:
                    return True
        except FetchError as err:
            logger.warning(
                "Dependabot config check for %s unavailable: %s",
                repo.full_name,
                err.status.value,
            )
            return None
        except Exception:
            logger.exception(
                "Unexpected error checking dependabot config for %s", repo.full_name
            )
            return None
        return False

    async def _fetch_npm_lock(self, repo: Repo, path: str) -> object:
        """A parsed package-lock.json; None when unavailable. Never raises."""
        try:
            response = await self._get(
                f"/repos/{repo.owner}/{repo.name}/contents/{path}", raw=True
            )
            return response.json()
        except FetchError as err:
            reason = err.status.value
        except (ValueError, RecursionError):
            reason = "not JSON"
        except Exception:
            logger.exception("Unexpected error reading a lock of %s", repo.full_name)
            return None
        logger.warning("Lock file of %s unavailable: %s", repo.full_name, reason)
        return None

    async def _check_npm_updates(
        self, repo: Repo, alerts: tuple[Alert, ...]
    ) -> tuple[Alert, ...]:
        """Add what holds npm packages back. Best effort: otherwise unchecked."""
        paths = {path for alert in alerts if (path := npm_lock_path(alert))}
        locks = {path: await self._fetch_npm_lock(repo, path) for path in sorted(paths)}
        return tuple(
            replace(
                alert,
                npm_update=check_update(
                    locks[path],
                    alert.package,
                    alert.installed.removeprefix("=").strip(),
                    (alert.patched_version or "").removeprefix("v"),
                ),
            )
            if (path := npm_lock_path(alert))
            else alert
            for alert in alerts
        )

    async def sbom_download_url(self, repo: Repo) -> str:
        """Have GitHub build an SBOM report and return its signed download URL.

        The URL is untrusted and carries a signature: check it, never log it.
        """
        base = f"/repos/{repo.owner}/{repo.name}/dependency-graph/sbom"
        started = await self._get(
            f"{base}/generate-report", accept=(HTTPStatus.NOT_FOUND,)
        )
        if started.status_code == HTTPStatus.NOT_FOUND:
            raise FetchError(RepoStatus.FORBIDDEN, "SBOM not found")
        report = _sbom_report_url(started)
        for _ in range(SBOM_POLLS):
            await asyncio.sleep(1)
            response = await self._get(report, accept=(HTTPStatus.FOUND,))
            if response.status_code == HTTPStatus.FOUND:
                return response.headers.get("location", "")
            extra = _digits(response.headers.get(_RETRY_AFTER_HEADER)) or 1
            await asyncio.sleep(min(extra, _SBOM_WAIT_MAX) - 1)
        raise FetchError(RepoStatus.ERROR, "SBOM report was not ready in time")

    async def fetch_repo_alerts(self, repo: Repo) -> RepoResult:
        """Fetch open alerts for one repo. Never raises."""
        result = await self._fetch_repo_alerts(repo)
        return replace(result, archived=repo.archived)

    async def _fetch_repo_alerts(self, repo: Repo) -> RepoResult:
        name = repo.full_name
        try:
            raw = await self._get_paginated(
                f"/repos/{repo.owner}/{repo.name}/dependabot/alerts",
                {"state": "open"},
            )
            parsed = (parse_alert(entry, name) for entry in raw)
            alerts = tuple(alert for alert in parsed if alert is not None)
        except FetchError as err:
            logger.warning("Alerts for %s unavailable: %s", name, err.status.value)
            return RepoResult(name, err.status, (), err.message)
        except Exception:
            logger.exception("Unexpected error fetching alerts for %s", name)
            return RepoResult(name, RepoStatus.ERROR, (), "Unexpected error")
        enriched = await self._enrich(repo, alerts)
        enriched = await self._check_npm_updates(repo, enriched)
        closed, closed_ok = await self._fetch_closed_best_effort(repo)
        has_config = await self._fetch_config_best_effort(repo)
        return RepoResult(
            name, RepoStatus.OK, enriched, "", closed, closed_ok, has_config
        )

    async def fetch_snapshot(
        self,
        include_forks: bool,
        include_archived: bool,
        progress: Progress | None = None,
        account: str | None = None,
    ) -> Snapshot:
        """`account` is who signed in with the GitHub App; None for a token."""
        started = time.perf_counter()
        logger.info("Snapshot fetch started")
        flags = (include_forks, include_archived)
        if account is None:
            repos = await self.list_owned_repos(*flags)
        else:
            repos = await self.list_installed_repos(account, *flags)
        if progress is not None:
            progress.reset(len(repos))
        semaphore = asyncio.Semaphore(CONCURRENCY)

        async def limited(repo: Repo) -> RepoResult:
            async with semaphore:
                result = await self.fetch_repo_alerts(repo)
            if progress is not None:
                progress.advance()
            return result

        results = await asyncio.gather(*(limited(repo) for repo in repos))
        if account is not None and self.token_rejected:
            # Renewed by another process meanwhile, which ends the old access.
            raise TokenRejected(RepoStatus.FORBIDDEN, _MSG_REJECTED)
        ordered = tuple(sorted(results, key=lambda r: r.repo))
        limits = tuple(
            self.rate_limit_events[source]
            for source in RateLimitSource
            if source in self.rate_limit_events
        )
        snapshot = Snapshot(ordered, datetime.now(UTC), limits)
        logger.info(
            "Snapshot fetch finished: %d repos, %d alerts, %d ms",
            len(ordered),
            len(snapshot.alerts),
            int((time.perf_counter() - started) * _MS_PER_SECOND),
        )
        return snapshot


async def fetch_account(token: str) -> tuple[int, str]:
    """ID and name of who the token belongs to."""
    async with build_client(token) as client:
        return await GitHubClient(client).fetch_account()


type Fetcher = Callable[[], Awaitable[Snapshot]]


def make_fetcher(
    access: Access,
    include_forks: bool,
    include_archived: bool,
    progress: Progress | None = None,
) -> Fetcher:
    async def attempt(token: str) -> Snapshot:
        async with build_client(token) as client:
            return await GitHubClient(client).fetch_snapshot(
                include_forks, include_archived, progress, access.account
            )

    async def fetch() -> Snapshot:
        token = await access.token()
        try:
            return await attempt(token)
        except TokenRejected:
            access.rejected(token)
            renewed = await access.token()
            if renewed == token:
                raise
        return await attempt(renewed)

    return fetch
