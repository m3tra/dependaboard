"""Files kept between runs: last snapshot, alerts marked as seen, and SBOMs."""

import hashlib
import logging
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from dependaboard.models import Snapshot, safe_github_url
from dependaboard.sbom import RepoSbom
from dependaboard.seen import Seen, mark_seen

# Raise when the saved data changes shape, so older files are ignored.
_FORMAT = 5
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Saved:
    key: str
    snapshot: Snapshot


_ADAPTER = TypeAdapter(_Saved)
_SEEN_ADAPTER = TypeAdapter(Seen)


@dataclass(frozen=True)
class _SavedSboms:
    key: str
    sboms: tuple[RepoSbom, ...]


_SBOM_ADAPTER = TypeAdapter(_SavedSboms)


def store_key(token: str, include_forks: bool, include_archived: bool) -> str:
    """Identify what a snapshot was fetched with; the token is only hashed."""
    parts = f"{_FORMAT}:{include_forks}:{include_archived}:{token}"
    return hashlib.sha256(parts.encode()).hexdigest()


def _links_are_safe(snapshot: Snapshot) -> bool:
    return all(
        all(
            url is None or safe_github_url(url) is not None
            for url in (a.html_url, a.pr_url)
        )
        for result in snapshot.results
        for a in result.alerts
    )


class SnapshotStore:
    """One snapshot in one file. Disk problems are logged, never raised."""

    def __init__(self, path: Path, key: str) -> None:
        self._path = path
        self._key = key

    def load(self) -> Snapshot | None:
        """The saved snapshot, or None if missing, damaged or for another setup."""
        try:
            saved = _ADAPTER.validate_json(self._path.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValidationError):
            # Path only: validation messages quote the file's contents.
            log.warning("Could not read saved alerts %s; ignoring them", self._path)
            return None
        if saved.key != self._key or not _links_are_safe(saved.snapshot):
            return None
        return saved.snapshot

    def save(self, snapshot: Snapshot) -> None:
        """Replace the file in one step, readable by the current user only."""
        _write(self._path, _ADAPTER.dump_json(_Saved(self._key, snapshot)))


def _write(path: Path, data: bytes) -> None:
    """Replace a file in one step; disk problems are logged, never raised."""
    temp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Temporary files are created with owner-only permissions.
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=path.name, delete=False
        ) as file:
            temp = Path(file.name)
            file.write(data)
        temp.replace(path)
    except OSError:
        log.warning("Could not save %s", path)
        if temp is not None:
            _discard(temp)


def _discard(temp: Path) -> None:
    try:
        temp.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not remove temporary file %s", temp)


class SeenStore:
    """The alerts last marked as seen, in memory and, given a path, in one file."""

    def __init__(self, path: Path | None) -> None:
        self._path = path
        self._seen: Seen | None = None

    def since(self, snapshot: Snapshot) -> Seen:
        """The last mark; on the very first look, everything counts as seen."""
        return self._current() or self.mark(snapshot)

    def mark(self, snapshot: Snapshot) -> Seen:
        self._seen = mark_seen(snapshot, self._current())
        if self._path is not None:
            _write(self._path, _SEEN_ADAPTER.dump_json(self._seen))
        return self._seen

    def _current(self) -> Seen | None:
        if self._seen is None and self._path is not None:
            self._seen = _load_seen(self._path)
        return self._seen


def _load_seen(path: Path) -> Seen | None:
    try:
        return _SEEN_ADAPTER.validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValidationError):
        log.warning("Could not read seen alerts %s; starting over", path)
        return None


class SbomStore:
    """All SBOMs in one file. Disk problems are logged, never raised."""

    def __init__(self, path: Path, key: str) -> None:
        self._path = path
        self._key = key

    def load(self) -> tuple[RepoSbom, ...]:
        """The saved SBOMs; empty if missing, damaged or for another setup."""
        try:
            saved = _SBOM_ADAPTER.validate_json(self._path.read_bytes())
        except FileNotFoundError:
            return ()
        except (OSError, ValidationError):
            log.warning("Could not read saved SBOMs %s; ignoring them", self._path)
            return ()
        return saved.sboms if saved.key == self._key else ()

    def save(self, sboms: Iterable[RepoSbom]) -> None:
        saved = _SavedSboms(self._key, tuple(sboms))
        _write(self._path, _SBOM_ADAPTER.dump_json(saved))


def make_sbom_store(
    token: str, include_forks: bool, include_archived: bool
) -> SbomStore | None:
    """Store in the per-user cache folder; None if there is no home directory."""
    folder = _cache_folder()
    if folder is None:
        return None
    key = store_key(token, include_forks, include_archived)
    return SbomStore(folder / "sbom.json", key)


def _cache_folder() -> Path | None:
    """Per-user cache folder; None if there is no home directory."""
    try:
        return Path.home() / ".cache" / "dependaboard"
    except RuntimeError:
        return None


def make_seen_store() -> SeenStore:
    """Saved in the per-user cache folder; in memory only without a home."""
    folder = _cache_folder()
    return SeenStore(None if folder is None else folder / "seen.json")


def make_store(
    token: str, include_forks: bool, include_archived: bool
) -> SnapshotStore | None:
    """Store in the per-user cache folder; None if there is no home directory."""
    folder = _cache_folder()
    if folder is None:
        return None
    key = store_key(token, include_forks, include_archived)
    return SnapshotStore(folder / "snapshot.json", key)
