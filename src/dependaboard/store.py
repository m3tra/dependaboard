"""The last snapshot, saved on disk so a restart does not fetch again."""

import hashlib
import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from dependaboard.models import Snapshot, safe_github_url

# Raise when the saved data changes shape, so older files are ignored.
_FORMAT = 3
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Saved:
    key: str
    snapshot: Snapshot


_ADAPTER = TypeAdapter(_Saved)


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
        temp: Path | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # Temporary files are created with owner-only permissions.
            with tempfile.NamedTemporaryFile(
                dir=self._path.parent, prefix=self._path.name, delete=False
            ) as file:
                temp = Path(file.name)
                file.write(_ADAPTER.dump_json(_Saved(self._key, snapshot)))
            temp.replace(self._path)
        except OSError:
            log.warning("Could not save alerts to %s", self._path)
            if temp is not None:
                _discard(temp)


def _discard(temp: Path) -> None:
    try:
        temp.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not remove temporary file %s", temp)


def make_store(
    token: str, include_forks: bool, include_archived: bool
) -> SnapshotStore | None:
    """Store in the per-user cache folder; None if there is no home directory."""
    try:
        path = Path.home() / ".cache" / "dependaboard" / "snapshot.json"
    except RuntimeError:
        return None
    return SnapshotStore(path, store_key(token, include_forks, include_archived))
