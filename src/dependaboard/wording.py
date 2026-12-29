"""Pure texts for the page and the MCP tools: installed versions, times, scores."""

import re
from dataclasses import dataclass
from datetime import datetime, tzinfo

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


def counted(count: int, noun: str) -> str:
    """Count and noun, e.g. "1 alert" or "16 alerts"."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def when(
    moment: datetime, now: datetime, tz: tzinfo | None, *, day_only: bool = False
) -> str:
    """Local time today, else the date with it; `day_only` leaves that time out.

    `tz` None is the zone of this computer.
    """
    local, today = moment.astimezone(tz), now.astimezone(tz)
    clock = f"{local:%H:%M}"
    if local.date() == today.date():
        return clock
    day = f"{local.day} {local:%b}"
    if local.year != today.year:
        day = f"{day} {local.year}"
    return day if day_only else f"{day}, {clock}"
