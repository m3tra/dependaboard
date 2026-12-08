"""Read-only GitHub client. `GitHubClient._get` is the only method that sends HTTP."""

import logging
from collections.abc import Mapping
from http import HTTPStatus
from urllib.parse import urlparse

import httpx

from dependaboard.models import Repo, RepoStatus, parse_repo

logger = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
API_HOST = "api.github.com"
API_VERSION = "2022-11-28"
MAX_PAGES = 50
CONCURRENCY = 8
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
PER_PAGE = 100
_HTTPS_PORT = 443
_MSG_UNEXPECTED = "Unexpected response from GitHub"
_MSG_RATE_LIMITED = "GitHub rate limit reached"
_RATELIMIT_HEADER = "x-ratelimit-remaining"


class FetchError(Exception):
    def __init__(self, status: RepoStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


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
        return FetchError(RepoStatus.FORBIDDEN, "Token rejected (invalid or expired)")
    if code == HTTPStatus.FORBIDDEN:
        if "disabled" in message or "not available" in message:
            return FetchError(RepoStatus.ALERTS_DISABLED, "Dependabot alerts are off")
        return FetchError(
            RepoStatus.FORBIDDEN, "Token lacks access (needs Dependabot alerts: read)"
        )
    return FetchError(RepoStatus.ERROR, f"GitHub returned HTTP {code}")


class GitHubClient:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self.rate_limited = False

    async def _get(
        self, url: str, params: Mapping[str, str | int] | None = None
    ) -> httpx.Response:
        if self.rate_limited:
            raise FetchError(RepoStatus.RATE_LIMITED, _MSG_RATE_LIMITED)
        try:
            path = httpx.URL(url).path
        except httpx.InvalidURL as exc:
            logger.warning("Invalid request URL")
            raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED) from exc
        try:
            response = await self._client.get(url, params=params)
        except httpx.TimeoutException as exc:
            logger.warning("Timeout fetching %s", path)
            raise FetchError(RepoStatus.ERROR, "GitHub request timed out") from exc
        except httpx.HTTPError as exc:
            logger.warning("Network error fetching %s (%s)", path, type(exc).__name__)
            raise FetchError(
                RepoStatus.ERROR, "Network error talking to GitHub"
            ) from exc
        logger.debug(
            "GET %s -> %d (ratelimit remaining: %s)",
            path,
            response.status_code,
            response.headers.get(_RATELIMIT_HEADER),
        )
        if not response.is_success:
            error = classify_error(response)
            if error.status is RepoStatus.RATE_LIMITED:
                self.rate_limited = True
            raise error
        return response

    async def _get_paginated(
        self, path: str, params: Mapping[str, str | int]
    ) -> list[object]:
        items: list[object] = []
        url = path
        page_params: Mapping[str, str | int] | None = {**params, "per_page": PER_PAGE}
        for _ in range(MAX_PAGES):
            response = await self._get(url, page_params)
            try:
                data = response.json()
            except ValueError as exc:
                raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED) from exc
            if not isinstance(data, list):
                raise FetchError(RepoStatus.ERROR, _MSG_UNEXPECTED)
            items.extend(data)
            next_url = response.links.get("next", {}).get("url")
            if not next_url:
                return items
            if not is_allowed_next_url(next_url):
                logger.warning(
                    "Refusing to follow off-host pagination link for %s", path
                )
                return items
            url, page_params = next_url, None
        logger.warning("Stopped pagination of %s after %d pages", path, MAX_PAGES)
        return items

    async def list_owned_repos(
        self, include_forks: bool, include_archived: bool
    ) -> list[Repo]:
        raw = await self._get_paginated("/user/repos", {"affiliation": "owner"})
        repos: list[Repo] = []
        for entry in raw:
            repo = parse_repo(entry)
            if repo is None:
                continue
            if (repo.fork and not include_forks) or (
                repo.archived and not include_archived
            ):
                continue
            repos.append(repo)
        return repos
