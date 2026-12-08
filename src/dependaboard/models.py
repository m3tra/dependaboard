"""Domain models and tolerant parsers for GitHub Dependabot API payloads."""

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"

    @property
    def rank(self) -> int:
        return _SEVERITY_RANK[self]


_SEVERITY_RANK = {
    Severity.CRITICAL: 4,
    Severity.HIGH: 3,
    Severity.MEDIUM: 2,
    Severity.LOW: 1,
    Severity.UNKNOWN: 0,
}


class RepoStatus(StrEnum):
    OK = "ok"
    ALERTS_DISABLED = "alerts_disabled"
    FORBIDDEN = "forbidden"
    RATE_LIMITED = "rate_limited"
    ERROR = "error"


@dataclass(frozen=True)
class Repo:
    owner: str
    name: str
    fork: bool
    archived: bool

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


@dataclass(frozen=True)
class Alert:
    repo: str
    number: int
    package: str
    ecosystem: str
    severity: Severity
    summary: str
    ghsa_id: str
    manifest_path: str
    created_at: datetime
    patched_version: str | None
    html_url: str | None


@dataclass(frozen=True)
class RepoResult:
    repo: str
    status: RepoStatus
    alerts: tuple[Alert, ...] = ()
    message: str = ""


@dataclass(frozen=True)
class Snapshot:
    results: tuple[RepoResult, ...]
    fetched_at: datetime

    @property
    def alerts(self) -> list[Alert]:
        return [a for r in self.results if r.status is RepoStatus.OK for a in r.alerts]

    def repos_with(self, status: RepoStatus) -> list[RepoResult]:
        return [r for r in self.results if r.status is status]


def _dig(data: object, *keys: str) -> object | None:
    """Walk nested dicts; return None on any missing key or non-dict hop."""
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _str_or(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def safe_github_url(value: object) -> str | None:
    """Return value only if it is an https URL on exactly github.com."""
    if not isinstance(value, str):
        return None
    try:
        parts = urlparse(value)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme == "https" and host == "github.com":
        return value
    return None


def parse_repo(raw: object) -> Repo | None:
    owner = _dig(raw, "owner", "login")
    name = _dig(raw, "name")
    if not isinstance(owner, str) or not isinstance(name, str):
        return None
    if not REPO_NAME_RE.match(owner) or not REPO_NAME_RE.match(name):
        return None
    fork = _dig(raw, "fork")
    archived = _dig(raw, "archived")
    return Repo(
        owner=owner,
        name=name,
        fork=fork if isinstance(fork, bool) else False,
        archived=archived if isinstance(archived, bool) else False,
    )


def _parse_created_at(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_alert(raw: object, repo: str) -> Alert | None:
    number = _dig(raw, "number")
    package = _dig(raw, "dependency", "package", "name")
    ecosystem = _dig(raw, "dependency", "package", "ecosystem")
    created_at = _parse_created_at(_dig(raw, "created_at"))

    # bool is an int subclass; reject it explicitly.
    valid_number = isinstance(number, int) and not isinstance(number, bool)
    if not (
        valid_number
        and isinstance(package, str)
        and isinstance(ecosystem, str)
        and created_at is not None
    ):
        logger.warning(
            "Skipping malformed alert %s in %s", number if valid_number else "?", repo
        )
        return None

    raw_severity = _dig(raw, "security_advisory", "severity")
    try:
        severity = Severity(raw_severity)
    except ValueError:
        severity = Severity.UNKNOWN

    patched = _dig(raw, "security_vulnerability", "first_patched_version", "identifier")
    return Alert(
        repo=repo,
        number=number,
        package=package,
        ecosystem=ecosystem,
        severity=severity,
        summary=_str_or(_dig(raw, "security_advisory", "summary")),
        ghsa_id=_str_or(_dig(raw, "security_advisory", "ghsa_id")),
        manifest_path=_str_or(_dig(raw, "dependency", "manifest_path")),
        created_at=created_at,
        patched_version=patched if isinstance(patched, str) else None,
        html_url=safe_github_url(_dig(raw, "html_url")),
    )
