"""The shell command that updates an alert's package, for the user to copy.

Names, versions and paths come from GitHub and end up in a terminal, so each must
match a strict pattern; otherwise there is no command.
"""

import re

from dependaboard.models import Alert

_NPM_LOCK = "package-lock.json"
_UV_LOCK = "uv.lock"
_PACKAGE = re.compile(r"(?:@[A-Za-z0-9][\w.-]*/)?[A-Za-z0-9][\w.-]*", re.ASCII)
_VERSION = re.compile(r"[0-9][\w.+-]*", re.ASCII)
# No segment starts with "-" (an option) or is "." or "..".
_FOLDER = re.compile(r"(?!-|\.{1,2}(?:/|$))[\w.@+-]+", re.ASCII)


def fix_command(alert: Alert) -> str | None:
    """A command to run in the repository root, or None when none is known.

    An alert with an open pull request has no command: merging is the fix.
    """
    version = alert.patched_version
    if alert.pr_url or version is None or not _VERSION.fullmatch(version):
        return None
    if not _PACKAGE.fullmatch(alert.package):
        return None
    folder, _, manifest = alert.manifest_path.rpartition("/")
    if "/" in alert.manifest_path and not _is_safe_folder(folder):
        return None
    if manifest == _NPM_LOCK:
        return _npm(alert, version) + _option("--prefix", folder)
    if manifest == _UV_LOCK:
        command = f'uv lock --upgrade-package "{alert.package}"'
        return command + _option("--directory", folder)
    return None


def _npm(alert: Alert, version: str) -> str:
    # `npm install` would add a transitive package to package.json.
    if alert.relationship == "direct":
        return f'npm install "{alert.package}@{version}"'
    return f'npm update "{alert.package}"'


def _is_safe_folder(folder: str) -> bool:
    return all(_FOLDER.fullmatch(part) for part in folder.split("/"))


def _option(name: str, folder: str) -> str:
    return f' {name} "{folder}"' if folder else ""
