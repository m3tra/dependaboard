"""Pure logic: does a `package-lock.json` let npm move a package to its fix?

`npm update` stays inside the version ranges other packages ask for and says
nothing when they rule out the fix, so the ranges are checked beforehand.
"""

import re
from collections.abc import Iterator

from dependaboard.models import NpmBlocker, NpmUpdate, clean_text

_TEXT_MAX = 100
_MODULES = "node_modules/"
_RUNTIME_FIELDS = ("dependencies", "optionalDependencies", "peerDependencies")
_ALL_FIELDS = (*_RUNTIME_FIELDS, "devDependencies")
_NUMBER = r"(?:0|[1-9][0-9]{0,8})"
_FULL = re.compile(rf"({_NUMBER})\.({_NUMBER})\.({_NUMBER})")
_PART = rf"(?:{_NUMBER}|[xX*])"
_COMPARATOR = re.compile(
    rf"(\^|~|<=|>=|<|>|=)?v?({_PART})(?:\.({_PART}))?(?:\.({_PART}))?"
)
_AFTER_OPERATOR = re.compile(r"([\^~<>=])\s+")
_HYPHEN = re.compile(r"\S+\s+-\s+(\S+)")

type _Version = tuple[int, int, int]
type _Packages = dict[str, dict[str, object]]


def check_update(
    lock: object, package: str, installed: str, patched: str
) -> NpmUpdate | None:
    """What holds `package` back at `installed`; None when that is not known.

    Also None when the project itself asks for that copy: then its own
    package.json decides, not another package.
    """
    packages = _packages(lock)
    target = _full_version(patched)
    copies = {
        path
        for path, entry in packages.items()
        if path.endswith(f"{_MODULES}{package}") and entry.get("version") == installed
    }
    if target is None or not copies:
        return None
    blockers: set[NpmBlocker] = set()
    project_depends = False
    for path, entry in packages.items():
        own = _MODULES not in path
        for wanted in _ranges(entry, package, own=own):
            project_depends = project_depends or own
            if _resolve(packages, path, package) not in copies:
                continue
            if own:
                return None
            if _rules_out(wanted, target):
                blockers.add(_blocker(path, entry, wanted))
    return NpmUpdate(
        installed=installed,
        blockers=tuple(sorted(blockers)),
        # npm keeps the old copy, despite an override, when the project also
        # depends on the package itself (tried with npm 12.2).
        can_override=not project_depends,
    )


def _packages(lock: object) -> _Packages:
    """The entries by path; empty for lock files older than npm 7."""
    found = lock.get("packages") if isinstance(lock, dict) else None
    if not isinstance(found, dict):
        return {}
    return {
        path: entry
        for path, entry in found.items()
        if isinstance(path, str) and isinstance(entry, dict)
    }


def _ranges(entry: dict[str, object], package: str, *, own: bool) -> Iterator[str]:
    """The ranges an entry asks for; dev dependencies count only in the project."""
    for field in _ALL_FIELDS if own else _RUNTIME_FIELDS:
        listed = entry.get(field)
        wanted = listed.get(package) if isinstance(listed, dict) else None
        if isinstance(wanted, str):
            yield wanted


def _resolve(packages: _Packages, path: str, package: str) -> str | None:
    """The copy that the package at `path` loads: the nearest folder upwards."""
    while True:
        candidate = f"{path}/{_MODULES}{package}" if path else f"{_MODULES}{package}"
        if candidate in packages:
            return candidate
        if not path:
            return None
        path = path.rpartition("/")[0]


def _blocker(path: str, entry: dict[str, object], wanted: str) -> NpmBlocker:
    version = entry.get("version")
    return NpmBlocker(
        package=_text(path.rpartition(_MODULES)[2]),
        version=_text(version) if isinstance(version, str) else "",
        requires=_text(wanted),
    )


def _text(value: str) -> str:
    return clean_text(value)[:_TEXT_MAX].rstrip()


def _full_version(text: str) -> _Version | None:
    match = _FULL.fullmatch(text)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def _rules_out(wanted: str, target: _Version) -> bool:
    """Whether no version from `target` up fits. False when not sure."""
    return all(_part_rules_out(part, target) for part in wanted.split("||"))


def _part_rules_out(part: str, target: _Version) -> bool:
    hyphen = _HYPHEN.fullmatch(part.strip())
    text = f"<={hyphen[1]}" if hyphen else _AFTER_OPERATOR.sub(r"\1", part)
    matches = [_COMPARATOR.fullmatch(word) for word in text.split()]
    limits = [_limit(match) for match in matches if match]
    if len(limits) != len(matches):
        return False  # a tag, a URL, a prerelease: not understood
    return any(limit is not None and limit <= target for limit in limits)


def _limit(match: re.Match[str]) -> _Version | None:
    """The first version above a comparator; None when it has no upper end."""
    operator = match[1] or "="
    numbers: list[int] = []
    for part in match.groups()[1:]:
        if part is None or not part.isdigit():
            break
        numbers.append(int(part))
    if operator in (">", ">=") or not numbers:
        return None
    if operator == "<":
        return _padded(numbers)
    if operator == "^":
        return _next(numbers, _caret_position(numbers))
    if operator == "~":
        return _next(numbers, min(len(numbers) - 1, 1))
    return _next(numbers, len(numbers) - 1)


def _caret_position(numbers: list[int]) -> int:
    """`^` lets everything change after the first number that is not 0."""
    return next((i for i, n in enumerate(numbers) if n), len(numbers) - 1)


def _next(numbers: list[int], position: int) -> _Version:
    return _padded([*numbers[:position], numbers[position] + 1])


def _padded(numbers: list[int]) -> _Version:
    major, minor, patch = [*numbers, 0, 0][:3]
    return major, minor, patch
