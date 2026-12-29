"""Pure texts for the page and the MCP tools: installed versions, times, scores."""

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo

from dependaboard.models import Alert

# One version, on its own or pinned with `=` or `==`; anything else is a range,
# also one with a placeholder such as 1.x.
_VERSION_RE = re.compile(r"={0,2}\s*(?![^+-]*\.[xX](?:\.|$))(v?[0-9][A-Za-z0-9.+_!-]*)")
_COMMA_RE = re.compile(r"\s*,\s*")
# Odds of being exploited in the next 30 days that stand out on the page.
LIKELY_PERCENT = 5.0
_LEAST_PERCENT = 0.1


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


def installed_all(alerts: Iterable[Alert]) -> list[Installed | None]:
    """Each distinct version or range once, in text order; unknown comes last."""
    found = {installed(alert) for alert in alerts}
    known = sorted((have for have in found if have), key=lambda have: have.text)
    return [*known, None] if None in found else [*known]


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


def odds(epss: float | None) -> str:
    """EPSS percent with one decimal; a tiny value is not shown as zero."""
    if epss is None:
        return "—"
    return f"<{_LEAST_PERCENT}%" if epss < _LEAST_PERCENT else f"{epss:.1f}%"


def likely(epss: float | None) -> bool:
    """Whether the shown odds stand out."""
    return epss is not None and round(epss, 1) >= LIKELY_PERCENT


def section_title(alerts: Collection[Alert], count: int, noun: str) -> str:
    """Heading of a table; `alerts` decide the kind, `count` and `noun` the rest."""
    scopes = {a.scope for a in alerts}
    if scopes == {"development"}:
        kind = "development-only"
    else:
        kind = "runtime or unmarked" if None in scopes else "runtime"
    return counted(count, f"{kind} {noun}")


def watch_title(off: int, unread: int, total: int) -> str:
    """How much of the repositories this page can see; the worst comes first."""
    if off:
        verb = "is" if off == 1 else "are"
        return f"{off} of {counted(total, 'repo')} {verb} not watched"
    if unread:
        return f"{counted(unread, 'repo')} could not be read"
    if not total:
        return "No repos to watch"
    return "1 repo is watched" if total == 1 else f"All {total} repos are watched"


def trend_note(labels: Sequence[str], values: Sequence[int], days: int) -> str:
    """The peak of the last `days` days and today's count, in one sentence.

    `labels` are ISO dates, oldest first, each with its number in `values`.
    """
    recent = values[-days:]
    peak, today = max(recent), recent[-1]
    if not peak:
        return f"No open alerts in these {days} days."
    if today == peak:
        return f"{today} today, the highest in these {days} days."
    latest = max(i for i, value in enumerate(recent) if value == peak)
    when_peak = date.fromisoformat(labels[-days:][latest])
    day = f"{when_peak.day} {when_peak:%b}"
    if when_peak.year != date.fromisoformat(labels[-1]).year:
        day = f"{day} {when_peak.year}"
    return f"Peak of {peak} on {day}, {today} today."
