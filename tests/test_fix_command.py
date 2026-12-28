from datetime import UTC, datetime
from typing import Any

import pytest

from dependaboard.fix_command import fix_command
from dependaboard.models import Alert, Severity


def _alert(**changes: Any) -> Alert:
    fields: dict[str, Any] = {
        "repo": "me/app",
        "number": 1,
        "package": "lodash",
        "ecosystem": "npm",
        "severity": Severity.HIGH,
        "summary": "s",
        "ghsa_id": "G",
        "manifest_path": "package-lock.json",
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "patched_version": "4.17.21",
        "html_url": None,
        "relationship": "transitive",
    }
    return Alert(**(fields | changes))


@pytest.mark.parametrize(
    ("changes", "command"),
    [
        ({}, 'npm update "lodash"'),
        ({"relationship": None}, 'npm update "lodash"'),
        ({"relationship": "direct"}, 'npm install "lodash@4.17.21"'),
        ({"package": "@babel/core"}, 'npm update "@babel/core"'),
        (
            {"manifest_path": "apps/web/package-lock.json"},
            'npm update "lodash" --prefix "apps/web"',
        ),
        (
            {"ecosystem": "pip", "manifest_path": "uv.lock", "package": "urllib3"},
            'uv lock --upgrade-package "urllib3"',
        ),
        (
            {
                "ecosystem": "pip",
                "manifest_path": "api/uv.lock",
                "package": "urllib3",
                "relationship": "direct",
            },
            'uv lock --upgrade-package "urllib3" --directory "api"',
        ),
    ],
)
def test_command_runs_from_the_repository_root(changes, command) -> None:
    assert fix_command(_alert(**changes)) == command


@pytest.mark.parametrize(
    "changes",
    [
        {"patched_version": None},
        {"pr_url": "https://github.com/me/app/pull/9"},
        {"manifest_path": "requirements.txt"},
        {"manifest_path": "yarn.lock"},
        {"manifest_path": ""},
    ],
)
def test_no_command_when_none_is_known_to_help(changes) -> None:
    assert fix_command(_alert(**changes)) is None


@pytest.mark.parametrize("bad", ['a"; rm -rf ~', "a$(id)", "a`id`", "-g", "a b", "a\n"])
@pytest.mark.parametrize("field", ["package", "patched_version", "manifest_path"])
def test_text_that_could_change_the_command_is_refused(field: str, bad: str) -> None:
    value = f"{bad}/package-lock.json" if field == "manifest_path" else bad
    assert fix_command(_alert(relationship="direct", **{field: value})) is None


@pytest.mark.parametrize("path", ["../x", "a/../b", "/etc", "a//b", "."])
def test_folder_outside_the_repository_is_refused(path: str) -> None:
    assert fix_command(_alert(manifest_path=f"{path}/package-lock.json")) is None
