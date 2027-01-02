"""What the user can copy to fix an alert: a shell command, or the fixed version.

Names, versions and paths come from GitHub and end up in a terminal, so each must
match a strict pattern; otherwise there is nothing to copy.
"""

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass

from dependaboard.models import Alert, NpmUpdate

# Every name starts with a letter or digit, so none is an option, "." or "..".
_NAME = r"[A-Za-z0-9][\w.-]*"
_PLAIN = re.compile(_NAME, re.ASCII)
_NPM = re.compile(rf"(?:@{_NAME}/)?{_NAME}", re.ASCII)
_SLASHED = re.compile(rf"{_NAME}(?:/{_NAME})+", re.ASCII)
# Starts with a host, unlike Go's own "stdlib", which `go get` cannot update.
_HOSTED = re.compile(
    r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:/[A-Za-z0-9][\w.~-]*)+", re.ASCII
)
_MAVEN = re.compile(rf"{_NAME}:{_NAME}", re.ASCII)
_VERSION = re.compile(r"[0-9][\w.+-]*", re.ASCII)
# No segment starts with "-" (an option) or is "." or "..".
_PATH_PART = re.compile(r"(?!-|\.{1,2}(?:/|$))[\w.@+-]+", re.ASCII)
_REQUIREMENTS = re.compile(
    r"(?:.*/)?(?:[^/]*requirements[^/]*|requirements/[^/]+)\.txt", re.ASCII
)

# Ecosystem: its package names, and the text between a name and a version.
_ECOSYSTEMS = {
    "actions": (_SLASHED, "@v"),
    "composer": (_SLASHED, ":"),
    "erlang": (_PLAIN, "@"),
    "go": (_HOSTED, "@v"),
    "maven": (_MAVEN, ":"),
    "npm": (_NPM, "@"),
    "nuget": (_PLAIN, "@"),
    "pip": (_PLAIN, "=="),
    "pub": (_PLAIN, ":"),
    "rubygems": (_PLAIN, ":"),
    "rust": (_PLAIN, "@"),
    "swift": (_HOSTED, "@"),
}


_NPM_LOCK = "package-lock.json"
_HELD_BACK = (
    "Changes nothing when another package requires an older version. Then that"
    " package needs an update first."
)
# Shown for a manifest's command unless the package is a direct dependency.
_NOTES = {
    "deno.lock": "Works only for a direct dependency; does nothing for others.",
    "Gemfile.lock": _HELD_BACK,
    "composer.lock": _HELD_BACK,
    _NPM_LOCK: _HELD_BACK,
    "pnpm-lock.yaml": _HELD_BACK,
    "poetry.lock": _HELD_BACK,
    "uv.lock": _HELD_BACK,
    "yarn.lock": "Needs Yarn 2 or later; Yarn 1 cannot update a transitive package.",
}


@dataclass(frozen=True, slots=True)
class _Fix:
    """An alert's checked, safe text."""

    package: str
    version: str
    path: str
    relationship: str | None
    scope: str | None
    npm_update: NpmUpdate | None

    @property
    def folder(self) -> str:
        return self.path.rpartition("/")[0]

    @property
    def direct(self) -> bool:
        return self.relationship == "direct"

    @property
    def pinned(self) -> str:
        """The package with its version when direct.

        Naming a version of a transitive package would add it to the manifest.
        """
        return f"{self.package}@{self.version}" if self.direct else self.package

    def option(self, name: str) -> str:
        return f' {name} "{self.folder}"' if self.folder else ""

    def in_folder(self, command: str) -> str:
        """For tools without a folder option. `;` works in bash and PowerShell."""
        return f'cd "{self.folder}"; {command}' if self.folder else command


def fix_command(alert: Alert) -> str | None:
    """A command to run in the repository root, or None when none is known.

    An alert with an open pull request has no command: merging is the fix.
    """
    if _checked_package(alert) is None or not _is_safe_path(alert.manifest_path):
        return None
    build = _builder(alert.manifest_path)
    if build is None:
        return None
    return build(
        _Fix(
            package=alert.package,
            version=_version(alert),
            path=alert.manifest_path,
            relationship=alert.relationship,
            scope=alert.scope,
            npm_update=alert.npm_update,
        )
    )


def shared_command(alerts: Collection[Alert]) -> str | None:
    """The command that fixes all of them, when they are in one repository."""
    commands = {fix_command(alert) for alert in alerts}
    if len(commands) != 1 or len({alert.repo for alert in alerts}) != 1:
        return None
    return commands.pop()


def shared_notes(alerts: Collection[Alert]) -> list[str]:
    """Each distinct limit of the alerts' commands once."""
    return list(dict.fromkeys(note for a in alerts if (note := fix_note(a))))


def fix_version(alert: Alert) -> str | None:
    """The package and its fixed version, to edit a file by hand.

    Only where there is no command, or where the command may not be wanted.
    """
    separator = _checked_package(alert)
    if separator is None:
        return None
    if fix_command(alert) and not _is_requirements(alert.manifest_path):
        return None
    return f"{alert.package}{separator}{_version(alert)}"


def fix_note(alert: Alert) -> str:
    """What to know before running the command, or why there is none."""
    if _checked_package(alert) is None:
        return ""
    update = alert.npm_update
    if update is not None:
        return _blocked_note(alert, update) if update.blockers else ""
    if fix_command(alert) is None:
        return ""
    if _is_requirements(alert.manifest_path):
        return (
            "Moves to the latest version, which can be a new major one, and does"
            " not update hashes. Needs uv."
        )
    if alert.relationship == "direct":
        return ""
    return _NOTES.get(alert.manifest_path.rpartition("/")[2], "")


def npm_lock_path(alert: Alert) -> str | None:
    """The lock file that tells whether npm can update this, if it has one."""
    path = alert.manifest_path
    if _checked_package(alert) is None or not _is_safe_path(path):
        return None
    return path if path.rpartition("/")[2] == _NPM_LOCK else None


def _blocked_note(alert: Alert, update: NpmUpdate) -> str:
    version = _version(alert)
    first, *others = update.blockers
    more = f" (and {len(others)} more)" if others else ""
    why = (
        f"{first.package} {first.version}{more} requires {alert.package}"
        f" {first.requires}, so a normal update changes nothing."
    )
    if fix_command(alert) is None:
        return (
            f"{why} Look for a newer {first.package}. Or add {alert.package} to"
            " overrides in package.json, delete its old entry from package-lock.json"
            " and run npm install."
        )
    return (
        f"{why} This command forces {version} or later with an override in"
        f" package.json. Test the project afterwards, and remove the override once"
        f" {first.package} allows {version}."
    )


def _checked_package(alert: Alert) -> str | None:
    """The version separator, or None when there is no fix or it has unsafe text."""
    if alert.pr_url or alert.ecosystem not in _ECOSYSTEMS:
        return None
    name, separator = _ECOSYSTEMS[alert.ecosystem]
    if not name.fullmatch(alert.package) or not _VERSION.fullmatch(_version(alert)):
        return None
    return separator


def _version(alert: Alert) -> str:
    return (alert.patched_version or "").removeprefix("v")


def _is_safe_path(path: str) -> bool:
    return all(_PATH_PART.fullmatch(part) for part in path.split("/"))


def _is_requirements(path: str) -> bool:
    return _REQUIREMENTS.fullmatch(path) is not None


def _builder(path: str) -> Callable[[_Fix], str | None] | None:
    if _is_requirements(path):
        return _pur
    manifest = path.rpartition("/")[2]
    if manifest.endswith((".csproj", ".fsproj", ".vbproj")):
        return _dotnet
    return _BUILDERS.get(manifest)


def _npm(fix: _Fix) -> str | None:
    if fix.npm_update is not None and fix.npm_update.blockers:
        return _npm_override(fix, fix.npm_update)
    # `npm install` would add a transitive package to package.json.
    verb = "install" if fix.direct else "update"
    return f'npm {verb} "{fix.pinned}"' + fix.option("--prefix")


def _npm_override(fix: _Fix, update: NpmUpdate) -> str | None:
    """Only the old version is overridden: other major versions stay."""
    if not update.can_override or not _VERSION.fullmatch(update.installed):
        return None
    folder = fix.option("--prefix")
    key = f"overrides[{fix.package}@{update.installed}]"
    return f'npm pkg set "{key}=^{fix.version}"{folder}; npm install{folder}'


def _yarn(fix: _Fix) -> str:
    # `add` works in every Yarn version and keeps a dev dependency one.
    verb = "add" if fix.direct else "up -R"
    return f'yarn{fix.option("--cwd")} {verb} "{fix.pinned}"'


def _pnpm(fix: _Fix) -> str:
    return f'pnpm update "{fix.pinned}"' + fix.option("--dir")


def _deno(fix: _Fix) -> str | None:
    # Does nothing for a transitive package. GitHub does not label Deno's.
    if fix.relationship == "transitive":
        return None
    return fix.in_folder(f'deno update "{fix.package}@{fix.version}"')


def _bun(fix: _Fix) -> str:
    # `add` keeps a dev dependency one, but would add a transitive package.
    verb = "add" if fix.direct else "update"
    return f'bun {verb} "{fix.pinned}"' + fix.option("--cwd")


def _uv(fix: _Fix) -> str:
    return f'uv lock --upgrade-package "{fix.package}"' + fix.option("--directory")


def _poetry(fix: _Fix) -> str:
    return f'poetry update "{fix.package}"' + fix.option("--directory")


def _pipenv(fix: _Fix) -> str:
    # Without --lock-only, a transitive package is added to the Pipfile.
    dev = "--dev " if fix.scope == "development" else ""
    return fix.in_folder(f'pipenv upgrade {dev}--lock-only "{fix.package}"')


def _pur(fix: _Fix) -> str:
    return f'uvx pur -r "{fix.path}" --only "{fix.package}"'


def _cargo(fix: _Fix) -> str:
    command = f'cargo update "{fix.package}" --precise "{fix.version}"'
    if not fix.folder:
        return command
    return f'{command} --manifest-path "{fix.folder}/Cargo.toml"'


def _go(fix: _Fix) -> str:
    return f'go{fix.option("-C")} get "{fix.package}@v{fix.version}"'


def _composer(fix: _Fix) -> str:
    return f'composer update "{fix.package}"' + fix.option("--working-dir")


def _bundler(fix: _Fix) -> str:
    return fix.in_folder(f'bundle update "{fix.package}" --conservative')


def _dotnet(fix: _Fix) -> str | None:
    if fix.relationship == "transitive":
        return None
    return f'dotnet add "{fix.path}" package "{fix.package}" --version "{fix.version}"'


def _maven(fix: _Fix) -> str | None:
    # Does nothing for a transitive package.
    if fix.relationship == "transitive":
        return None
    return (
        f'mvn versions:use-dep-version -f "{fix.path}" "-Dincludes={fix.package}"'
        f' "-DdepVersion={fix.version}" "-DprocessProperties=true"'
        ' "-DgenerateBackupPoms=false"'
    )


def _dart(fix: _Fix) -> str:
    return f'dart pub upgrade "{fix.package}"' + fix.option("--directory")


def _swift(fix: _Fix) -> str:
    # SwiftPM ignores the full URL; its name for a package is the last part.
    name = fix.package.rpartition("/")[2].removesuffix(".git").lower()
    return f'swift package{fix.option("--package-path")} update "{name}"'


def _mix(fix: _Fix) -> str:
    return fix.in_folder(f'mix deps.update "{fix.package}"')


_BUILDERS: dict[str, Callable[[_Fix], str | None]] = {
    "Cargo.lock": _cargo,
    "Gemfile.lock": _bundler,
    "Package.resolved": _swift,
    "Pipfile.lock": _pipenv,
    "bun.lock": _bun,
    "composer.lock": _composer,
    "deno.lock": _deno,
    "go.mod": _go,
    "mix.lock": _mix,
    "package-lock.json": _npm,
    "pnpm-lock.yaml": _pnpm,
    "poetry.lock": _poetry,
    "pom.xml": _maven,
    "pubspec.lock": _dart,
    "uv.lock": _uv,
    "yarn.lock": _yarn,
}
