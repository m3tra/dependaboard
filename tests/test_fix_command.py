from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from dependaboard.fix_command import (
    fix_command,
    fix_folder,
    fix_note,
    fix_version,
    npm_lock_path,
    shared_command,
)
from dependaboard.models import Alert, NpmBlocker, NpmUpdate, Severity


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
            'npm update "lodash"',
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
            'uv lock --upgrade-package "urllib3"',
        ),
    ],
)
def test_command_for_the_lock_file(changes, command) -> None:
    assert fix_command(_alert(**changes)) == command


@pytest.mark.parametrize(
    "changes",
    [
        {"patched_version": None},
        {"pr_url": "https://github.com/me/app/pull/9"},
        {"manifest_path": "package.json"},
        {"manifest_path": "build.gradle"},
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


# Columns: see _case_fields; the last one is the expected command.
OTHER_TOOLS = [
    ("npm", "yarn.lock", "ms", "2.1.3", "direct", None, 'yarn add "ms@2.1.3"'),
    ("npm", "yarn.lock", "@a/b", "2.1.3", None, None, 'yarn up -R "@a/b"'),
    (
        "npm",
        "web/yarn.lock",
        "ms",
        "2.1.3",
        "direct",
        None,
        'yarn add "ms@2.1.3"',
    ),
    (
        "npm",
        "web/yarn.lock",
        "ms",
        "2.1.3",
        "transitive",
        None,
        'yarn up -R "ms"',
    ),
    ("npm", "pnpm-lock.yaml", "ms", "2.1.3", None, None, 'pnpm update "ms"'),
    (
        "npm",
        "web/pnpm-lock.yaml",
        "ms",
        "2.1.3",
        "direct",
        None,
        'pnpm update "ms@2.1.3"',
    ),
    (
        "npm",
        "web/deno.lock",
        "ms",
        "2.1.3",
        "direct",
        None,
        'deno update "ms@2.1.3"',
    ),
    ("npm", "deno.lock", "ms", "2.1.3", "direct", None, 'deno update "ms@2.1.3"'),
    ("npm", "deno.lock", "ms", "2.1.3", "transitive", None, None),
    ("npm", "deno.lock", "ms", "2.1.3", None, None, 'deno update "ms@2.1.3"'),
    ("npm", "bun.lock", "ms", "2.1.3", "direct", None, 'bun add "ms@2.1.3"'),
    ("npm", "bun.lock", "ms", "2.1.3", None, None, 'bun update "ms"'),
    (
        "npm",
        "web/bun.lock",
        "@a/b",
        "2.1.3",
        "transitive",
        None,
        'bun update "@a/b"',
    ),
    (
        "pip",
        "api/poetry.lock",
        "jinja2",
        "3.1.6",
        None,
        None,
        'poetry update "jinja2"',
    ),
    (
        "pip",
        "Pipfile.lock",
        "jinja2",
        "3.1.6",
        None,
        "runtime",
        'pipenv upgrade --lock-only "jinja2"',
    ),
    (
        "pip",
        "api/Pipfile.lock",
        "jinja2",
        "3.1.6",
        None,
        "development",
        'pipenv upgrade --dev --lock-only "jinja2"',
    ),
    (
        "pip",
        "requirements.txt",
        "jinja2",
        "3.1.6",
        None,
        None,
        'uvx pur -r "requirements.txt" --only "jinja2"',
    ),
    (
        "pip",
        "api/requirements-dev.txt",
        "jinja2",
        "3.1.6",
        None,
        None,
        'uvx pur -r "requirements-dev.txt" --only "jinja2"',
    ),
    (
        "pip",
        "api/requirements/dev.txt",
        "jinja2",
        "3.1.6",
        None,
        None,
        'uvx pur -r "dev.txt" --only "jinja2"',
    ),
    (
        "rust",
        "Cargo.lock",
        "regex",
        "1.10.4",
        None,
        None,
        'cargo update "regex" --precise "1.10.4"',
    ),
    (
        "rust",
        "api/Cargo.lock",
        "regex",
        "1.10.4",
        None,
        None,
        'cargo update "regex" --precise "1.10.4"',
    ),
    (
        "go",
        "go.mod",
        "golang.org/x/net",
        "0.17.0",
        None,
        None,
        'go get "golang.org/x/net@v0.17.0"',
    ),
    (
        "go",
        "api/go.mod",
        "golang.org/x/net",
        "v0.17.0",
        None,
        None,
        'go get "golang.org/x/net@v0.17.0"',
    ),
    ("go", "go.mod", "stdlib", "1.22.1", None, None, None),
    (
        "composer",
        "api/composer.lock",
        "psr/log",
        "3.0.2",
        None,
        None,
        'composer update "psr/log"',
    ),
    (
        "rubygems",
        "Gemfile.lock",
        "rack",
        "3.0.1",
        None,
        None,
        'bundle update "rack" --conservative',
    ),
    (
        "rubygems",
        "api/Gemfile.lock",
        "rack",
        "3.0.1",
        None,
        None,
        'bundle update "rack" --conservative',
    ),
    *(
        (
            "nuget",
            f"api/Api.{kind}",
            "Newtonsoft.Json",
            "13.0.1",
            None,
            None,
            f'dotnet add "Api.{kind}" package "Newtonsoft.Json" --version "13.0.1"',
        )
        for kind in ("csproj", "fsproj", "vbproj")
    ),
    ("nuget", "A.csproj", "Newtonsoft.Json", "13.0.1", "transitive", None, None),
    ("nuget", "My App.csproj", "Newtonsoft.Json", "13.0.1", None, None, None),
    (
        "maven",
        "api/pom.xml",
        "commons-io:commons-io",
        "2.7",
        "direct",
        None,
        'mvn versions:use-dep-version -f "pom.xml"'
        ' "-Dincludes=commons-io:commons-io" "-DdepVersion=2.7"'
        ' "-DprocessProperties=true" "-DgenerateBackupPoms=false"',
    ),
    ("maven", "pom.xml", "commons-io:commons-io", "2.7", "transitive", None, None),
    (
        "pub",
        "app/pubspec.lock",
        "http",
        "1.2.0",
        None,
        None,
        'dart pub upgrade "http"',
    ),
    (
        "swift",
        "Package.resolved",
        "github.com/apple/swift-log",
        "1.5.4",
        None,
        None,
        'swift package update "swift-log"',
    ),
    (
        "swift",
        "ios/Package.resolved",
        "github.com/Alamofire/Alamofire.git",
        "5.9.0",
        None,
        None,
        'swift package update "alamofire"',
    ),
    ("erlang", "mix.lock", "plug", "1.14.1", None, None, 'mix deps.update "plug"'),
    (
        "erlang",
        "api/mix.lock",
        "plug",
        "1.14.1",
        None,
        None,
        'mix deps.update "plug"',
    ),
]


def _case_fields(case: tuple) -> dict[str, Any]:
    names = (
        "ecosystem",
        "manifest_path",
        "package",
        "patched_version",
        "relationship",
        "scope",
    )
    return dict(zip(names, case[:-1], strict=True))


@pytest.mark.parametrize("case", OTHER_TOOLS, ids=lambda c: f"{c[1]}-{c[4]}")
def test_each_tool_gets_its_own_command(case: tuple) -> None:
    assert fix_command(_alert(**_case_fields(case))) == case[-1]


@pytest.mark.parametrize(
    ("ecosystem", "package", "version", "text"),
    [
        ("actions", "actions/checkout", "4.2.2", "actions/checkout@v4.2.2"),
        ("composer", "psr/log", "3.0.2", "psr/log:3.0.2"),
        ("erlang", "plug", "1.14.1", "plug@1.14.1"),
        ("go", "golang.org/x/net", "0.17.0", "golang.org/x/net@v0.17.0"),
        ("maven", "a.b:c-d", "1.2.3", "a.b:c-d:1.2.3"),
        ("npm", "@babel/core", "7.1.0", "@babel/core@7.1.0"),
        ("nuget", "Newtonsoft.Json", "13.0.1", "Newtonsoft.Json@13.0.1"),
        ("pip", "jinja2", "3.1.6", "jinja2==3.1.6"),
        ("pub", "http", "1.2.0", "http:1.2.0"),
        ("rubygems", "rack", "3.0.1", "rack:3.0.1"),
        ("rust", "regex", "1.10.4", "regex@1.10.4"),
        (
            "swift",
            "github.com/apple/swift-log",
            "1.5.4",
            "github.com/apple/swift-log@1.5.4",
        ),
    ],
)
def test_version_is_offered_where_there_is_no_command(
    ecosystem: str, package: str, version: str, text: str
) -> None:
    alert = _alert(
        ecosystem=ecosystem,
        package=package,
        patched_version=version,
        manifest_path="my folder/other.file",
    )
    assert fix_command(alert) is None
    assert fix_version(alert) == text


def test_version_is_left_out_when_the_command_is_enough() -> None:
    assert fix_version(_alert()) is None


def test_requirements_file_gets_both_command_and_version() -> None:
    alert = _alert(
        ecosystem="pip",
        manifest_path="requirements.txt",
        package="jinja2",
        patched_version="3.1.6",
    )
    assert fix_command(alert) is not None
    assert fix_version(alert) == "jinja2==3.1.6"


@pytest.mark.parametrize(
    "changes",
    [
        {"patched_version": None},
        {"pr_url": "https://github.com/me/app/pull/9"},
        {"ecosystem": "unknown"},
        {"package": 'a"; rm -rf ~'},
        {"package": "a\n"},
        {"patched_version": "1; ls"},
    ],
)
def test_no_version_without_a_fix_or_with_unsafe_text(changes) -> None:
    alert = _alert(**({"manifest_path": "package.json"} | changes))
    assert fix_version(alert) is None


@pytest.mark.parametrize(
    "case", [c for c in OTHER_TOOLS if c[-1]], ids=lambda c: f"{c[1]}-{c[4]}"
)
@pytest.mark.parametrize(
    "bad", ['"; ls; "', "$(id)", "`id`", " x", "\n", "/../x", "%x%"]
)
def test_every_tool_refuses_unsafe_text(case: tuple, bad: str) -> None:
    good = _case_fields(case)
    for changes in (
        {"package": good["package"] + bad},
        {"patched_version": good["patched_version"] + bad},
        {"manifest_path": f"a{bad}/{good['manifest_path']}"},
    ):
        assert fix_command(_alert(**(good | changes))) is None, changes


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({}, "another package"),
        ({"relationship": None}, "another package"),
        ({"manifest_path": "web/package-lock.json"}, "another package"),
        ({"manifest_path": "uv.lock", "ecosystem": "pip"}, "another package"),
        ({"manifest_path": "yarn.lock"}, "Yarn 2"),
        ({"manifest_path": "deno.lock", "relationship": None}, "direct"),
        ({"manifest_path": "requirements.txt", "ecosystem": "pip"}, "latest version"),
        ({"manifest_path": "requirements.txt", "ecosystem": "pip"}, "hashes"),
    ],
)
def test_limits_of_a_command_are_noted(changes: dict, words: str) -> None:
    assert words in fix_note(_alert(**changes))


@pytest.mark.parametrize(
    "changes",
    [
        {"relationship": "direct"},
        {"manifest_path": "yarn.lock", "relationship": "direct"},
        {"manifest_path": "deno.lock", "relationship": "direct"},
    ],
)
def test_other_commands_have_no_note(changes: dict) -> None:
    assert fix_note(_alert(**changes)) == ""


@pytest.mark.parametrize(
    ("other", "command"),
    [
        ({}, 'npm update "lodash"'),
        ({"repo": "me/other"}, None),
        ({"manifest_path": "web/package-lock.json"}, None),
        ({"relationship": "direct"}, None),
        ({"patched_version": None}, None),
    ],
)
def test_shared_command_fixes_every_alert_in_one_repository(other, command) -> None:
    assert shared_command([_alert(), _alert(number=2, **other)]) == command
    assert shared_command([_alert(number=2, **other), _alert()]) == command


def test_no_shared_command_without_a_known_one() -> None:
    alerts = [_alert(number=n, manifest_path="package.json") for n in (1, 2)]
    assert shared_command(alerts) is None


HELD = NpmUpdate("4.2.0", (NpmBlocker("parser", "1.4.4", "4.2.0"),), can_override=True)
HELD_PROJECT = replace(HELD, can_override=False)
WHY_HELD = "parser 1.4.4 requires lodash 4.2.0, so a normal update changes nothing."


@pytest.mark.parametrize("relationship", ["transitive", "direct", None])
def test_held_back_package_gets_an_override_of_only_the_old_version(relationship):
    alert = _alert(npm_update=HELD, relationship=relationship)
    assert fix_command(alert) == (
        'npm pkg set "overrides[lodash@4.2.0]=^4.17.21"; npm install'
    )
    assert fix_note(alert).startswith(f"{WHY_HELD} This command forces 4.17.21")


def test_override_of_a_scoped_package() -> None:
    changes = {"package": "@a/b", "manifest_path": "web/package-lock.json"}
    assert fix_command(_alert(npm_update=HELD, **changes)) == (
        'npm pkg set "overrides[@a/b@4.2.0]=^4.17.21"; npm install'
    )


def test_no_command_where_an_override_does_not_work() -> None:
    alert = _alert(npm_update=HELD_PROJECT)
    assert fix_command(alert) is None
    assert fix_version(alert) == "lodash@4.17.21"
    assert fix_note(alert).startswith(f"{WHY_HELD} Look for a newer parser.")


@pytest.mark.parametrize("bad", ['4.2.0"; ls; "', "$(id)", "", "-1", "4.2.0\n"])
def test_override_refuses_an_unsafe_installed_version(bad: str) -> None:
    assert fix_command(_alert(npm_update=replace(HELD, installed=bad))) is None


def test_manual_steps_name_the_files_in_their_folder() -> None:
    path = "web/package-lock.json"
    note = fix_note(_alert(npm_update=HELD_PROJECT, manifest_path=path))
    assert "overrides in web/package.json" in note
    assert "entry from web/package-lock.json" in note


@pytest.mark.parametrize(
    ("path", "folder"),
    [
        ("package-lock.json", ""),
        ("apps/web/package-lock.json", "apps/web"),
        ("api/requirements/dev.txt", "api/requirements"),
        ("web/package.json", ""),  # no command
        ("a$(id)/package-lock.json", ""),
    ],
)
def test_folder_where_the_command_runs(path: str, folder: str) -> None:
    ecosystem = "pip" if path.endswith(".txt") else "npm"
    assert fix_folder(_alert(manifest_path=path, ecosystem=ecosystem)) == folder


def test_note_counts_the_other_packages_that_hold_it_back() -> None:
    both = (*HELD.blockers, NpmBlocker("z", "1.0.0", "^3"))
    note = fix_note(_alert(npm_update=replace(HELD, blockers=both)))
    assert note.startswith("parser 1.4.4 (and 1 more) requires lodash 4.2.0")


def test_checked_package_that_nothing_holds_back_needs_no_note() -> None:
    alert = _alert(npm_update=replace(HELD, blockers=()))
    assert fix_command(alert) == 'npm update "lodash"'
    assert fix_note(alert) == ""


@pytest.mark.parametrize(
    "changes", [{"patched_version": None}, {"pr_url": "https://github.com/a/b/pull/1"}]
)
def test_no_note_when_there_is_nothing_to_run(changes: dict) -> None:
    assert fix_note(_alert(npm_update=HELD, **changes)) == ""


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({}, "package-lock.json"),
        ({"manifest_path": "a/package-lock.json"}, "a/package-lock.json"),
        ({"manifest_path": "a/../package-lock.json"}, None),
        ({"manifest_path": "a?b/package-lock.json"}, None),
        ({"manifest_path": "yarn.lock"}, None),
        ({"patched_version": None}, None),
        ({"pr_url": "https://github.com/a/b/pull/1"}, None),
    ],
)
def test_lock_file_is_read_only_where_it_helps(changes: dict, path) -> None:
    assert npm_lock_path(_alert(**changes)) == path
