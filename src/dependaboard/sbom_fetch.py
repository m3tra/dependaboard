"""Fetch SBOMs: GitHub builds a report, which is then downloaded without the token."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from http import HTTPStatus
from urllib.parse import urlsplit

import httpx

from dependaboard.github import (
    TIMEOUT,
    Access,
    FetchError,
    GitHubClient,
    TokenRejected,
    build_client,
)
from dependaboard.models import RepoStatus, parse_repo
from dependaboard.sbom import Package, RepoSbom, parse_sbom

SBOM_CONCURRENCY = 4
MAX_SBOM_BYTES = 50_000_000
PROBLEM_NO_ACCESS = "no access (needs Contents: read) or dependency graph off"
PROBLEM_FAILED = "could not be loaded"
_HTTPS_PORT = 443
# GitHub stores the reports on Azure; the others are its own download hosts.
_DOWNLOAD_HOSTS = (".blob.core.windows.net", ".githubusercontent.com", ".github.com")
log = logging.getLogger(__name__)

type OnResult = Callable[[RepoSbom], None]
type SbomFetcher = Callable[[Sequence[str], OnResult], Awaitable[None]]


def is_allowed_download_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and (parts.hostname or "").endswith(_DOWNLOAD_HOSTS)
        and parts.username is None
        and parts.password is None
        and port in (None, _HTTPS_PORT)
    )


async def _download(client: httpx.AsyncClient, url: str) -> bytes:
    """The URL is signed, so it must never be logged or put in an error."""
    if not is_allowed_download_url(url):
        raise FetchError(RepoStatus.ERROR, "Unexpected SBOM download address")
    data = bytearray()
    try:
        async with client.stream("GET", url) as response:
            if response.status_code != HTTPStatus.OK:
                msg = f"SBOM download returned HTTP {response.status_code}"
                raise FetchError(RepoStatus.ERROR, msg)
            async for chunk in response.aiter_bytes():
                data += chunk
                if len(data) > MAX_SBOM_BYTES:
                    raise FetchError(RepoStatus.ERROR, "SBOM is too large")
    except httpx.HTTPError as exc:
        msg = f"SBOM download failed ({type(exc).__name__})"
        raise FetchError(RepoStatus.ERROR, msg) from None
    return bytes(data)


async def _packages(
    github: GitHubClient, downloads: httpx.AsyncClient, name: str
) -> tuple[Package, ...]:
    owner, _, short = name.partition("/")
    repo = parse_repo({"owner": {"login": owner}, "name": short})
    if repo is None:
        raise FetchError(RepoStatus.ERROR, "Invalid repository name")
    data = await _download(downloads, await github.sbom_download_url(repo))
    try:
        packages = parse_sbom(json.loads(data))
    except ValueError:
        packages = None
    if packages is None:
        raise FetchError(RepoStatus.ERROR, "Unexpected SBOM contents")
    return packages


async def _fetch_one(
    github: GitHubClient, downloads: httpx.AsyncClient, name: str
) -> RepoSbom | None:
    """Never raises; a failure is recorded as the repo's problem.

    None if the access was rejected: that says nothing about the repo.
    """
    try:
        packages = await _packages(github, downloads, name)
    except TokenRejected:
        log.warning("SBOM for %s not loaded: access rejected", name)
        return None
    except FetchError as err:
        denied = err.status in (RepoStatus.FORBIDDEN, RepoStatus.ALERTS_DISABLED)
        # Common and lasting (dependency graph off), so not worth a warning.
        level = logging.INFO if denied else logging.WARNING
        log.log(level, "SBOM for %s unavailable: %s", name, err.message)
        problem = PROBLEM_NO_ACCESS if denied else PROBLEM_FAILED
        return RepoSbom(name, datetime.now(UTC), None, problem)
    except Exception:
        log.exception("Unexpected error fetching the SBOM for %s", name)
        return RepoSbom(name, datetime.now(UTC), None, PROBLEM_FAILED)
    return RepoSbom(name, datetime.now(UTC), packages)


def make_sbom_fetcher(access: Access) -> SbomFetcher:
    async def fetch(repos: Sequence[str], on_result: OnResult) -> None:
        token = await access.token()
        # A client without the token: the download host is not GitHub's API.
        plain = httpx.AsyncClient(
            headers={"User-Agent": "dependaboard"},
            timeout=TIMEOUT,
            follow_redirects=False,
        )
        async with build_client(token) as api, plain as downloads:
            github = GitHubClient(api)
            semaphore = asyncio.Semaphore(SBOM_CONCURRENCY)

            async def one(name: str) -> None:
                async with semaphore:
                    result = await _fetch_one(github, downloads, name)
                if result is not None:
                    on_result(result)

            await asyncio.gather(*(one(name) for name in repos))

    return fetch
