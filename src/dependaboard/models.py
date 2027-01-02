"""Domain models and tolerant parsers for GitHub Dependabot API payloads."""

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from urllib.parse import unquote

logger = logging.getLogger(__name__)

REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_SLUG_PARTS = 2
_DOT_SEGMENTS = {".", ".."}
_DEPENDENCY = "dependency"
_ADVISORY = "security_advisory"
FIX_TITLE_MAX = 200
INSTALLED_MAX = 100
_FIX_TITLE_FALLBACK = "Dependabot update failed"
_SCOPES = frozenset({"runtime", "development"})
_RELATIONSHIPS = frozenset({"direct", "transitive", "inconclusive"})
# GitHub's `epss.percentage` is a 0..1 probability (checked against the live API:
# values like 0.0035 beside `percentile: 0.306`), despite its name.
_EPSS_MAX = 1.0
_EPSS_TO_PERCENT = 100
_CVSS_MAX = 10.0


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


class FixStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class FixFailure:
    title: str


def clean_text(text: str) -> str:
    """Drop control and format chars (bidi overrides, zero-width); collapse space."""
    kept = (
        " " if ch.isspace() else ch
        for ch in text
        if ch.isspace() or not unicodedata.category(ch).startswith("C")
    )
    return " ".join("".join(kept).split())


def make_fix_failure(title: object) -> FixFailure:
    """Keep only a clean, bounded title; the error body is never stored."""
    cleaned = clean_text(title) if isinstance(title, str) else ""
    if cleaned:
        return FixFailure(cleaned[:FIX_TITLE_MAX].rstrip())
    return FixFailure(_FIX_TITLE_FALLBACK)


class PrChecks(StrEnum):
    """Merge readiness of an alert's open Dependabot pull request."""

    READY = "ready"
    PENDING = "pending"
    FAILING = "failing"
    CONFLICT = "conflict"
    BLOCKED = "blocked"
    DRAFT = "draft"
    NO_ACCESS = "no_access"  # token cannot read check results
    UNKNOWN = "unknown"


# Not a GitHub value: `github` writes it where the token may not read the checks.
ROLLUP_DENIED = "DENIED"
PULL_DENIED = "DENIED"  # likewise, for the state of an unreadable pull request
_FAILING_ROLLUPS = frozenset({"FAILURE", "ERROR"})
_PENDING_ROLLUPS = frozenset({"PENDING", "EXPECTED"})
_MERGE_STATE_CHECKS = {
    "CLEAN": PrChecks.READY,
    "HAS_HOOKS": PrChecks.READY,
    "BLOCKED": PrChecks.BLOCKED,
    "BEHIND": PrChecks.BLOCKED,
}


def classify_pr_checks(pull: dict[str, object]) -> PrChecks:
    """Merge readiness from a GraphQL pull request; odd values mean UNKNOWN."""
    rollup = _str_or(_dig(pull, "statusCheckRollup", "state"))
    if rollup == ROLLUP_DENIED:
        return PrChecks.NO_ACCESS
    merge_state = pull.get("mergeStateStatus")
    if pull.get("isDraft") is True:
        return PrChecks.DRAFT
    if pull.get("mergeable") == "CONFLICTING":
        return PrChecks.CONFLICT
    if rollup in _FAILING_ROLLUPS or merge_state == "UNSTABLE":
        return PrChecks.FAILING
    if rollup in _PENDING_ROLLUPS:
        return PrChecks.PENDING
    return _MERGE_STATE_CHECKS.get(_str_or(merge_state), PrChecks.UNKNOWN)


@dataclass(frozen=True)
class OpenPr:
    url: str
    checks: PrChecks


@dataclass(frozen=True, order=True)
class NpmBlocker:
    """A package whose version range rules out the fixed version."""

    package: str
    version: str
    requires: str


@dataclass(frozen=True)
class NpmUpdate:
    """What a lock file says about moving a package to its fixed version."""

    installed: str
    blockers: tuple[NpmBlocker, ...]  # empty: nothing holds it back
    can_override: bool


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
    scope: str | None = None
    relationship: str | None = None
    epss: float | None = None
    cvss: float | None = None
    fix_status: FixStatus = FixStatus.UNKNOWN
    fix_failure: FixFailure | None = None
    pr_url: str | None = None  # open Dependabot PR for this alert
    pr_checks: PrChecks | None = None
    pr_denied: bool = False  # the token may not read whether a PR exists
    cve_id: str = ""  # empty when the advisory has no CVE
    installed: str = ""  # version or range as GitHub sent it; empty when unknown
    npm_update: NpmUpdate | None = None  # None when not checked


@dataclass(frozen=True)
class ClosedAlert:
    """A fixed or dismissed alert; only what the history chart needs."""

    repo: str
    severity: Severity
    ecosystem: str
    created_at: datetime
    closed_at: datetime
    scope: str | None = None
    relationship: str | None = None


@dataclass(frozen=True)
class RepoResult:
    repo: str
    status: RepoStatus
    alerts: tuple[Alert, ...] = ()
    message: str = ""
    closed: tuple[ClosedAlert, ...] = ()
    closed_ok: bool = True
    # Whether .github/dependabot.yml exists; None when unchecked or the check failed.
    has_config: bool | None = None
    archived: bool = False


class RateLimitSource(StrEnum):
    REST = "rest"
    GRAPHQL = "graphql"
    CLOSED = "closed"


@dataclass(frozen=True)
class RateLimit:
    source: RateLimitSource
    reset_at: datetime | None = None


@dataclass(frozen=True)
class Snapshot:
    results: tuple[RepoResult, ...]
    fetched_at: datetime
    rate_limits: tuple[RateLimit, ...] = ()

    @property
    def alerts(self) -> list[Alert]:
        return [a for r in self.results if r.status is RepoStatus.OK for a in r.alerts]

    @property
    def closed(self) -> list[ClosedAlert]:
        return [c for r in self.results if r.status is RepoStatus.OK for c in r.closed]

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


_GITHUB_ORIGIN = "https://github.com"
# Plain path characters only: no query, fragment, space, backslash or userinfo.
_GITHUB_PATH_RE = re.compile(r"/[A-Za-z0-9_.~%/-]*")


def safe_github_url(value: object) -> str | None:
    """Return value only if it is a plain https://github.com/ path URL.

    Rejects query strings, fragments, whitespace, backslashes, empty segments
    (`//`) and dot segments (`.`, `..`, including their `%2e` forms), so the link
    target cannot be steered to another host or path by a crafted value.
    """
    if not isinstance(value, str) or not value.startswith(_GITHUB_ORIGIN + "/"):
        return None
    path = value[len(_GITHUB_ORIGIN) :]
    if not _GITHUB_PATH_RE.fullmatch(path):
        return None
    segments = path[1:].split("/")
    # A single trailing slash is fine; any other empty segment is not.
    if "" in segments[:-1]:
        return None
    if any(unquote(seg) in _DOT_SEGMENTS for seg in segments):
        return None
    return value


def safe_repo_url(full_name: object) -> str | None:
    """Link to a repo, only for a well-formed owner/name."""
    if not isinstance(full_name, str):
        return None
    parts = full_name.split("/")
    if len(parts) != _SLUG_PARTS:
        return None
    for part in parts:
        if part in _DOT_SEGMENTS or not REPO_NAME_RE.fullmatch(part):
            return None
    return f"{_GITHUB_ORIGIN}/{full_name}"


def safe_repo_settings_url(full_name: object) -> str | None:
    """Link to a repo's security settings, only for a well-formed owner/name."""
    url = safe_repo_url(full_name)
    return f"{url}/settings/security_analysis" if url else None


def parse_repo(raw: object) -> Repo | None:
    owner = _dig(raw, "owner", "login")
    name = _dig(raw, "name")
    if not isinstance(owner, str) or not isinstance(name, str):
        return None
    for part in (owner, name):
        if part in _DOT_SEGMENTS or not REPO_NAME_RE.fullmatch(part):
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
        # Normalising can overflow at the extremes of the calendar (year 1 or 9999
        # with an offset); untrusted JSON must not get that far.
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _bounded_float(value: object, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    # `+ 0.0` turns -0.0 into 0.0 so it never renders as "-0.00".
    return number + 0.0 if 0 <= number <= high else None


def _cvss_score(raw: object) -> float | None:
    """The CVSS v3 score, or the v4 score when the advisory has only that one.

    GitHub sends 0.0 or null for a version without a score, so 0 means none.
    """
    for path in (
        ("cvss", "score"),
        ("cvss_severities", "cvss_v3", "score"),
        ("cvss_severities", "cvss_v4", "score"),
    ):
        score = _bounded_float(_dig(raw, _ADVISORY, *path), _CVSS_MAX)
        if score:
            return score
    return None


def _epss_percent(value: object) -> float | None:
    """EPSS as a percent (0..100) from GitHub's 0..1 probability."""
    fraction = _bounded_float(value, _EPSS_MAX)
    return None if fraction is None else fraction * _EPSS_TO_PERCENT


def _one_of(value: object, allowed: frozenset[str]) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


def _parse_severity(raw: object) -> Severity:
    try:
        return Severity(_dig(raw, _ADVISORY, "severity"))
    except ValueError:
        return Severity.UNKNOWN


_CLOSE_FIELDS = ("fixed_at", "dismissed_at", "auto_dismissed_at")


def _first_close_time(raw: object) -> datetime | None:
    for field in _CLOSE_FIELDS:
        parsed = _parse_created_at(_dig(raw, field))
        if parsed is not None:
            return parsed
    return None


def parse_closed_alert(raw: object, repo: str) -> ClosedAlert | None:
    ecosystem = _dig(raw, _DEPENDENCY, "package", "ecosystem")
    created_at = _parse_created_at(_dig(raw, "created_at"))
    closed_at = _first_close_time(raw)
    if not (
        isinstance(ecosystem, str) and created_at is not None and closed_at is not None
    ):
        logger.warning("Skipping malformed closed alert in %s", repo)
        return None
    return ClosedAlert(
        repo=repo,
        severity=_parse_severity(raw),
        ecosystem=ecosystem,
        created_at=created_at,
        closed_at=closed_at,
        scope=_one_of(_dig(raw, _DEPENDENCY, "scope"), _SCOPES),
        relationship=_one_of(_dig(raw, _DEPENDENCY, "relationship"), _RELATIONSHIPS),
    )


def _installed(raw: object) -> str:
    sent = _str_or(_dig(raw, _DEPENDENCY, "version_requirement"))
    return clean_text(sent)[:INSTALLED_MAX].rstrip()


def parse_alert(raw: object, repo: str) -> Alert | None:
    number = _dig(raw, "number")
    package = _dig(raw, _DEPENDENCY, "package", "name")
    ecosystem = _dig(raw, _DEPENDENCY, "package", "ecosystem")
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

    severity = _parse_severity(raw)
    patched = _dig(raw, "security_vulnerability", "first_patched_version", "identifier")
    return Alert(
        repo=repo,
        number=number,
        package=package,
        ecosystem=ecosystem,
        severity=severity,
        summary=_str_or(_dig(raw, _ADVISORY, "summary")),
        ghsa_id=_str_or(_dig(raw, _ADVISORY, "ghsa_id")),
        manifest_path=_str_or(_dig(raw, _DEPENDENCY, "manifest_path")),
        created_at=created_at,
        patched_version=patched if isinstance(patched, str) else None,
        html_url=safe_github_url(_dig(raw, "html_url")),
        scope=_one_of(_dig(raw, _DEPENDENCY, "scope"), _SCOPES),
        relationship=_one_of(_dig(raw, _DEPENDENCY, "relationship"), _RELATIONSHIPS),
        epss=_epss_percent(_dig(raw, _ADVISORY, "epss", "percentage")),
        cve_id=_str_or(_dig(raw, _ADVISORY, "cve_id")),
        cvss=_cvss_score(raw),
        installed=_installed(raw),
    )
