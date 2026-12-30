"""Files kept between runs: the sign-in, last snapshot, seen alerts and SBOMs."""

import contextlib
import hashlib
import logging
import re
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from dependaboard.models import Snapshot, safe_github_url
from dependaboard.sbom import RepoSbom
from dependaboard.seen import Seen, mark_seen

# Raise when the saved data changes shape, so older files are ignored.
_FORMAT = 6
_BUSY_RETRIES = 2
_BUSY_WAIT_SECONDS = 0.05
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


def store_key(key: str, include_forks: bool, include_archived: bool) -> str:
    """Identify what a snapshot was fetched with; `key` may be a token: only hashed."""
    parts = f"{_FORMAT}:{include_forks}:{include_archived}:{key}"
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

    def __init__(self, path: Path, key: Callable[[], str]) -> None:
        self.path = path
        self._key = key

    def load(self) -> Snapshot | None:
        """The saved snapshot, or None if missing, damaged or for another setup."""
        try:
            saved = _ADAPTER.validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValidationError):
            # Path only: validation messages quote the file's contents.
            log.warning("Could not read saved alerts %s; ignoring them", self.path)
            return None
        if saved.key != self._key() or not _links_are_safe(saved.snapshot):
            return None
        return saved.snapshot

    def save(self, snapshot: Snapshot) -> None:
        """Replace the file in one step, readable by the current user only."""
        _write(self.path, _ADAPTER.dump_json(_Saved(self._key(), snapshot)))

    def delete(self) -> bool:
        """Whether no alerts are left on disk."""
        return _delete(self.path)


def _write(path: Path, data: bytes) -> bool:
    """Replace a file in one step. Disk problems are logged and give False."""
    try:
        _replace(path, data)
    except OSError:
        log.warning("Could not save %s", path)
        return False
    return True


def _when_free[T](action: Callable[[], T], retries: int = _BUSY_RETRIES) -> T:
    """Windows refuses while another process reads or replaces a file: a moment."""
    for _ in range(retries):
        with contextlib.suppress(PermissionError):
            return action()
        time.sleep(_BUSY_WAIT_SECONDS)
    return action()


def _replace(path: Path, data: bytes, retries: int = _BUSY_RETRIES) -> None:
    temp: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Temporary files are created with owner-only permissions.
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=path.name, delete=False
        ) as file:
            temp = Path(file.name)
            file.write(data)
        _when_free(partial(temp.replace, path), retries)
    except OSError:
        if temp is not None:
            _discard(temp)
        raise


def _delete(path: Path) -> bool:
    """Whether the file is gone; disk problems are logged, never raised."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not delete %s", path)
        return False
    return True


def _discard(temp: Path) -> None:
    try:
        temp.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not remove temporary file %s", temp)


@dataclass(frozen=True)
class Login:
    """A sign-in with GitHub. Its keys must never be shown or logged."""

    account_id: int
    account: str
    access_token: str = field(repr=False)
    expires_at: datetime
    refresh_token: str = field(repr=False)


_LOGIN_ADAPTER = TypeAdapter(Login)
_ACCOUNT = re.compile(r"[A-Za-z0-9_-]{1,100}")
_KEY = re.compile(r"[!-~]+")  # visible ASCII: safe in a header


def _is_usable(login: Login) -> bool:
    return (
        _ACCOUNT.fullmatch(login.account) is not None
        and _KEY.fullmatch(login.access_token) is not None
        and _KEY.fullmatch(login.refresh_token) is not None
        and login.expires_at.tzinfo is not None
    )


@dataclass(frozen=True)
class _Unsaved:
    login: Login
    on_disk: Login | None  # what the file held when saving failed


class LoginStore:
    """The sign-in in one file, shared by every running dependaboard.

    One that cannot be saved is kept in memory, until the file changes.
    """

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._unsaved: _Unsaved | None = None

    def load(self) -> Login | None:
        on_disk = self._read()
        unsaved = self._unsaved
        if unsaved is None:
            return on_disk
        if on_disk != unsaved.on_disk:
            self._unsaved = None  # another process signed in or out
            return on_disk
        self._save_now(unsaved.login)
        return unsaved.login

    def _save_now(self, login: Login) -> None:
        """Try again, without waiting or another warning."""
        if self.path is None:
            return
        with contextlib.suppress(OSError):
            _replace(self.path, _LOGIN_ADAPTER.dump_json(login), retries=0)
            self._unsaved = None

    def save(self, login: Login) -> bool:
        """Whether it was saved, readable by the current user only."""
        on_disk = self._read()
        if self.path is not None and _write(self.path, _LOGIN_ADAPTER.dump_json(login)):
            self._unsaved = None
            return True
        self._unsaved = _Unsaved(login, on_disk)
        return False

    def delete(self) -> bool:
        """Whether no sign-in is left, on disk or in memory."""
        self._unsaved = None
        return self.path is None or _delete(self.path)

    def _read(self) -> Login | None:
        if self.path is None:
            return None
        try:
            login = _LOGIN_ADAPTER.validate_json(_when_free(self.path.read_bytes))
        except FileNotFoundError:
            return None
        except (OSError, ValidationError):
            login = None
        if login is None or not _is_usable(login):
            # Path only: the contents hold the keys.
            log.warning("Could not read the sign-in %s; ignoring it", self.path)
            return None
        return login


def make_login_store() -> LoginStore:
    """Saved in the per-user config folder; without a home nothing is kept."""
    try:
        folder = Path.home() / ".config" / "dependaboard"
    except RuntimeError:
        return LoginStore(None)
    return LoginStore(folder / "login.json")


class SeenStore:
    """The alerts last marked as seen, in memory and, given a path, in one file."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._seen: Seen | None = None

    def since(self, snapshot: Snapshot) -> Seen:
        """The last mark; on the very first look, everything counts as seen."""
        return self._current() or self.mark(snapshot)

    def mark(self, snapshot: Snapshot) -> Seen:
        self._seen = mark_seen(snapshot, self._current())
        if self.path is not None:
            _write(self.path, _SEEN_ADAPTER.dump_json(self._seen))
        return self._seen

    def clear(self) -> bool:
        """Forget the mark; whether none is left on disk."""
        self._seen = None
        return self.path is None or _delete(self.path)

    def _current(self) -> Seen | None:
        if self._seen is None and self.path is not None:
            self._seen = _load_seen(self.path)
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

    def __init__(self, path: Path, key: Callable[[], str]) -> None:
        self.path = path
        self._key = key

    def load(self) -> tuple[RepoSbom, ...]:
        """The saved SBOMs; empty if missing, damaged or for another setup."""
        try:
            saved = _SBOM_ADAPTER.validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return ()
        except (OSError, ValidationError):
            log.warning("Could not read saved SBOMs %s; ignoring them", self.path)
            return ()
        return saved.sboms if saved.key == self._key() else ()

    def save(self, sboms: Iterable[RepoSbom]) -> None:
        saved = _SavedSboms(self._key(), tuple(sboms))
        _write(self.path, _SBOM_ADAPTER.dump_json(saved))

    def delete(self) -> bool:
        """Whether no SBOMs are left on disk."""
        return _delete(self.path)


def make_sbom_store(
    key: Callable[[], str], include_forks: bool, include_archived: bool
) -> SbomStore | None:
    """Store in the per-user cache folder; None if there is no home directory."""
    folder = _cache_folder()
    if folder is None:
        return None
    return SbomStore(
        folder / "sbom.json",
        lambda: store_key(key(), include_forks, include_archived),
    )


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
    key: Callable[[], str], include_forks: bool, include_archived: bool
) -> SnapshotStore | None:
    """Store in the per-user cache folder; None if there is no home directory."""
    folder = _cache_folder()
    if folder is None:
        return None
    return SnapshotStore(
        folder / "snapshot.json",
        lambda: store_key(key(), include_forks, include_archived),
    )
