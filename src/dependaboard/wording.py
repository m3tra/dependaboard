"""Pure texts for the page and the MCP tools: installed versions, times, scores."""

import re
from dataclasses import dataclass

from dependaboard.models import Alert

# One version, on its own or pinned with `=` or `==`; anything else is a range.
_VERSION_RE = re.compile(r"={0,2}\s*(v?[0-9][A-Za-z0-9.+_!-]*)")
_COMMA_RE = re.compile(r"\s*,\s*")


@dataclass(frozen=True)
class Installed:
    text: str
    is_range: bool


def installed(alert: Alert) -> Installed | None:
    """The version in use, or the range a manifest allows; None when unknown."""
    if not alert.installed:
        return None
    version = _VERSION_RE.fullmatch(alert.installed)
    if version:
        return Installed(version.group(1), is_range=False)
    return Installed(_COMMA_RE.sub(", ", alert.installed), is_range=True)
