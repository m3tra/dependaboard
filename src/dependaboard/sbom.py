"""Pure logic for SBOMs: parse GitHub's SPDX export and search the packages."""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from pydantic import AwareDatetime

from dependaboard.models import Alert, clean_text
from dependaboard.view import ViewParams

MAX_ROWS = 200
_TEXT_MAX = 200
_UNKNOWN_ECOSYSTEM = "other"
# Package URL types that differ from the names Dependabot alerts use.
_ECOSYSTEMS = {
    "pypi": "pip",
    "gem": "rubygems",
    "golang": "go",
    "cargo": "rust",
    "githubactions": "actions",
    "hex": "erlang",
}
_PURL_TYPE = re.compile(r"pkg:([a-z0-9.+-]+)/", re.IGNORECASE)


@dataclass(frozen=True, order=True)
class Package:
    name: str
    version: str
    ecosystem: str


@dataclass(frozen=True)
class RepoSbom:
    """One repo's packages; None until an SBOM has loaded at least once."""

    repo: str
    checked_at: AwareDatetime
    packages: tuple[Package, ...] | None = None
    problem: str = ""


def _items(value: object) -> list[dict[str, object]]:
    """The dict entries of a list; anything else is dropped."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _text(value: object) -> str:
    return clean_text(value)[:_TEXT_MAX].rstrip() if isinstance(value, str) else ""


def _ecosystem(package: Mapping[str, object]) -> str:
    for ref in _items(package.get("externalRefs")):
        locator = ref.get("referenceLocator")
        match = _PURL_TYPE.match(locator) if isinstance(locator, str) else None
        if match:
            kind = match[1].lower()
            return _ECOSYSTEMS.get(kind, kind)
    return _UNKNOWN_ECOSYSTEM


def parse_sbom(raw: object) -> tuple[Package, ...] | None:
    """Distinct packages, without the entry for the repo itself.

    None if this is not an SBOM, so it is never taken for an empty one.
    """
    body = raw.get("sbom", raw) if isinstance(raw, dict) else None
    if not isinstance(body, dict) or not isinstance(body.get("packages"), list):
        return None
    described = {
        str(link.get("relatedSpdxElement"))
        for link in _items(body.get("relationships"))
        if link.get("relationshipType") == "DESCRIBES"
    }
    packages = {
        Package(_text(p.get("name")), _text(p.get("versionInfo")), _ecosystem(p))
        for p in _items(body["packages"])
        if p.get("SPDXID") not in described
    }
    return tuple(sorted(p for p in packages if p.name))


@dataclass(frozen=True)
class PackageUse:
    """One package in one repo, with every version found there."""

    repo: str
    name: str
    ecosystem: str
    versions: tuple[str, ...]
    alert_count: int


@dataclass(frozen=True)
class SbomSearch:
    rows: tuple[PackageUse, ...]  # at most MAX_ROWS
    total: int
    repo_count: int
    loaded: int
    waiting: int
    unavailable: tuple[RepoSbom, ...]
    outdated: tuple[RepoSbom, ...]


type _Key = tuple[str, str, str]


def _key(repo: str, name: str, ecosystem: str) -> _Key:
    """Same package, however it is spelled; pip treats `-`, `_` and `.` alike."""
    plain = name.casefold()
    if ecosystem == "pip":
        plain = re.sub(r"[-_.]+", "-", plain)
    return repo, plain, ecosystem


def _matches(package: Package, words: Iterable[str], ecosystem: str | None) -> bool:
    text = f"{package.name}\n{package.version}".casefold()
    return (ecosystem is None or package.ecosystem == ecosystem) and all(
        word in text for word in words
    )


def _uses(
    sboms: Iterable[RepoSbom], alerts: Iterable[Alert], params: ViewParams
) -> list[PackageUse]:
    words = params.search.casefold().split()
    found: defaultdict[_Key, list[Package]] = defaultdict(list)
    for sbom in sboms:
        for package in sbom.packages or ():
            if _matches(package, words, params.ecosystem):
                key = _key(sbom.repo, package.name, package.ecosystem)
                found[key].append(package)
    counts = Counter(_key(a.repo, a.package, a.ecosystem) for a in alerts)
    return [
        PackageUse(
            repo=key[0],
            name=packages[0].name,
            ecosystem=key[2],
            versions=tuple(sorted({p.version for p in packages if p.version})),
            alert_count=counts[key],
        )
        for key, packages in found.items()
    ]


def search_sboms(
    sboms: Mapping[str, RepoSbom],
    repos: Iterable[str],
    alerts: Iterable[Alert],
    params: ViewParams,
) -> SbomSearch:
    """Packages whose name and version contain every word, plus what is missing."""
    wanted = [r for r in repos if params.repo is None or r == params.repo]
    known = [sboms[r] for r in wanted if r in sboms]
    loaded = [s for s in known if s.packages is not None]
    uses = _uses(loaded, alerts, params)
    uses.sort(key=lambda u: (u.name.casefold(), u.ecosystem, u.repo.casefold()))
    return SbomSearch(
        rows=tuple(uses[:MAX_ROWS]),
        total=len(uses),
        repo_count=len({u.repo for u in uses}),
        loaded=len(loaded),
        waiting=len(wanted) - len(known),
        unavailable=tuple(s for s in known if s.packages is None),
        outdated=tuple(s for s in loaded if s.problem),
    )
