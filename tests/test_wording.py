"""Texts for versions, times and scores."""

import pytest

from dependaboard.wording import Installed, installed
from tests.test_app import make_alert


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
