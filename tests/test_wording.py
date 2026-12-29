"""Texts for versions, times and scores."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from dependaboard.wording import (
    Installed,
    counted,
    installed,
    installed_all,
    likely,
    odds,
    section_title,
    when,
)
from tests.test_app import make_alert

NOW = datetime(2026, 12, 28, 13, 32, tzinfo=UTC)
PLUS_ONE = timezone(timedelta(hours=1))


@pytest.mark.parametrize(
    ("sent", "text", "is_range"),
    [
        ("4.0.3", "4.0.3", False),
        ("= 0.7.3", "0.7.3", False),
        ("==2.32.3", "2.32.3", False),
        ("v1.2.0-rc.1+build_5", "v1.2.0-rc.1+build_5", False),
        ("1!2.0", "1!2.0", False),
        (">= 0.4.5,< 0.5.0", ">= 0.4.5, < 0.5.0", True),
        ("~1.8.1", "~1.8.1", True),
        ("==2.31.*", "==2.31.*", True),
        ("1.2.3, 1.2.4", "1.2.3, 1.2.4", True),
        ("latest", "latest", True),
    ],
)
def test_installed_tells_a_version_from_a_range(sent, text, is_range):
    assert installed(make_alert(installed=sent)) == Installed(text, is_range)


def test_installed_is_none_when_github_did_not_say():
    assert installed(make_alert(installed="")) is None


def test_installed_all_lists_each_once_and_unknown_last():
    alerts = [make_alert(installed=v) for v in ("4.0.3", "", "4.0.1", "= 4.0.3", "")]
    assert installed_all(alerts) == [
        Installed("4.0.1", is_range=False),
        Installed("4.0.3", is_range=False),
        None,
    ]


@pytest.mark.parametrize(
    ("moment", "full", "day"),
    [
        ("2026-12-28T13:30", "14:30", "14:30"),
        ("2026-12-27T23:10", "00:10", "00:10"),  # today here, yesterday in UTC
        ("2026-12-27T22:50", "27 Dec, 23:50", "27 Dec"),
        ("2026-12-21T08:05", "21 Dec, 09:05", "21 Dec"),
        ("2025-12-31T09:00", "31 Dec 2025, 10:00", "31 Dec 2025"),
    ],
)
def test_when_uses_the_local_day(moment, full, day):
    at = datetime.fromisoformat(moment).replace(tzinfo=UTC)
    assert when(at, NOW, PLUS_ONE) == full
    assert when(at, NOW, PLUS_ONE, day_only=True) == day


def test_when_uses_the_local_day_of_now():
    just_past_midnight = datetime(2026, 12, 27, 23, 30, tzinfo=UTC)
    at = just_past_midnight - timedelta(minutes=20)
    assert when(at, just_past_midnight, PLUS_ONE) == "00:10"
    before = just_past_midnight - timedelta(minutes=40)
    assert when(before, just_past_midnight, PLUS_ONE) == "27 Dec, 23:50"


@pytest.mark.parametrize(
    ("count", "text"), [(0, "0 alerts"), (1, "1 alert"), (16, "16 alerts")]
)
def test_counted(count, text):
    assert counted(count, "alert") == text


@pytest.mark.parametrize(
    ("epss", "text", "stands_out"),
    [
        (None, "—", False),
        (0.0, "<0.1%", False),
        (0.099, "<0.1%", False),
        (1.94, "1.9%", False),
        (4.94, "4.9%", False),
        (4.96, "5.0%", True),
        (97.3, "97.3%", True),
    ],
)
def test_exploit_odds(epss, text, stands_out):
    assert odds(epss) == text
    assert likely(epss) is stands_out


@pytest.mark.parametrize(
    ("scopes", "title"),
    [
        (["runtime"], "1 runtime alert"),
        (["runtime", "runtime"], "2 runtime alerts"),
        (["runtime", None], "2 runtime or unmarked alerts"),
        (["development"], "1 development-only alert"),
        (["development", "runtime"], "2 runtime alerts"),
    ],
)
def test_section_title(scopes, title):
    alerts = [make_alert(scope=scope) for scope in scopes]
    assert section_title(alerts, len(alerts), "alert") == title
