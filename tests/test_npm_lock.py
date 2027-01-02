import pytest

from dependaboard.models import NpmBlocker, NpmUpdate
from dependaboard.npm_lock import check_update

PARSER = "node_modules/@hey-api/json-schema-ref-parser"


def _lock(**extra: dict) -> dict:
    """js-yaml twice: an old copy that one package pins, and a fixed one."""
    packages = {
        "": {"devDependencies": {"eslint": "^9.0.0"}},
        PARSER: {"version": "1.4.4", "dependencies": {"js-yaml": "4.2.0"}},
        f"{PARSER}/node_modules/js-yaml": {"version": "4.2.0"},
        "node_modules/eslint": {"version": "9.0.0", "dependencies": {"js-yaml": "^4"}},
        "node_modules/js-yaml": {"version": "4.3.3"},
    }
    return {"lockfileVersion": 3, "packages": packages | extra}


def _check(lock: object, installed: str = "4.2.0") -> NpmUpdate | None:
    return check_update(lock, "js-yaml", installed, "4.3.3")


def _wanting(wanted: str, patched: str = "4.3.3") -> bool:
    """Whether a package that asks for this range holds js-yaml back."""
    lock = {
        "packages": {
            "node_modules/a": {"version": "1.0.0", "dependencies": {"js-yaml": wanted}},
            "node_modules/js-yaml": {"version": "4.2.0"},
        }
    }
    found = check_update(lock, "js-yaml", "4.2.0", patched)
    assert found is not None
    return bool(found.blockers)


def test_names_the_package_that_pins_the_old_version() -> None:
    blocker = NpmBlocker("@hey-api/json-schema-ref-parser", "1.4.4", "4.2.0")
    assert _check(_lock()) == NpmUpdate("4.2.0", (blocker,), can_override=True)


def test_a_copy_used_only_by_others_is_not_blamed_on_them() -> None:
    found = _check(_lock(), installed="4.3.3")
    assert found == NpmUpdate("4.3.3", (), can_override=True)


@pytest.mark.parametrize("field", ["dependencies", "devDependencies"])
@pytest.mark.parametrize("path", ["", "packages/web"])
def test_no_override_when_the_project_uses_the_package_too(field, path) -> None:
    found = _check(_lock(**{path: {field: {"js-yaml": "^4.3.0"}}}))
    assert found is not None
    assert found.blockers
    assert not found.can_override


def test_project_that_asks_for_this_copy_decides_itself() -> None:
    lock = _lock(**{"": {"dependencies": {"js-yaml": "^4.3.0"}}})
    assert _check(lock, installed="4.3.3") is None


def test_dev_dependencies_of_other_packages_are_not_installed() -> None:
    lock = _lock(
        **{PARSER: {"version": "1.4.4", "devDependencies": {"js-yaml": "4.2.0"}}}
    )
    assert _check(lock) == NpmUpdate("4.2.0", (), can_override=True)


@pytest.mark.parametrize("field", ["optionalDependencies", "peerDependencies"])
def test_other_kinds_of_dependency_hold_back_too(field: str) -> None:
    found = _check(_lock(**{PARSER: {"version": "1.4.4", field: {"js-yaml": "4.2.0"}}}))
    assert found is not None
    assert found.blockers


@pytest.mark.parametrize(
    "lock",
    [
        None,
        [],
        {},
        {"lockfileVersion": 1, "dependencies": {"js-yaml": {"version": "4.2.0"}}},
        {"packages": []},
        {"packages": {"node_modules/js-yaml": "4.2.0"}},
        {"packages": {"node_modules/not-js-yaml": {"version": "4.2.0"}}},
    ],
)
def test_unknown_without_a_readable_copy(lock: object) -> None:
    assert _check(lock) is None


def test_a_package_that_is_not_installed_holds_nothing_back() -> None:
    peer = {"version": "1.0.0", "peerDependencies": {"js-yaml": "^3"}}
    lock = {
        "packages": {
            "node_modules/a": peer,
            "node_modules/b/node_modules/js-yaml": {"version": "4.2.0"},
        }
    }
    assert _check(lock) == NpmUpdate("4.2.0", (), can_override=True)


def test_odd_entries_are_skipped() -> None:
    odd = {
        "node_modules/a": {"dependencies": ["js-yaml"]},
        "node_modules/b": {"dependencies": {"js-yaml": 4}},
        "node_modules/c": None,
    }
    assert _check(_lock(**odd)) == _check(_lock())


def test_text_from_the_file_is_cleaned_and_cut() -> None:
    entry = {"version": "1\u202e", "dependencies": {"js-yaml": "4.2.0" + " " * 9}}
    long = "a" * 300
    lock = _lock(
        **{
            f"node_modules/{long}": entry,
            f"node_modules/{long}/node_modules/js-yaml": {"version": "4.2.0"},
        }
    )
    found = _check(lock)
    assert found is not None
    assert NpmBlocker("a" * 100, "1", "4.2.0") in found.blockers


@pytest.mark.parametrize(
    "wanted",
    [
        "4.2.0",
        "=4.2.0",
        "v4.2.0",
        "4.2",
        "4.2.x",
        "3",
        "^3.14.0",
        "~4.2.0",
        "~4.2",
        "~3",
        "<4.3.3",
        "< 4.3.3",
        "<=4.3.2",
        ">=4.0.0 <4.3.0",
        "4.0.0 - 4.2.0",
        "^3.0.0 || ~4.2.0",
    ],
)
def test_ranges_that_rule_out_the_fix(wanted: str) -> None:
    assert _wanting(wanted)


@pytest.mark.parametrize(
    "wanted",
    [
        "4.3.3",
        "^4.1.0",
        "4",
        "4.x",
        "4.3",
        "~4.3.0",
        "*",
        "",
        "x",
        ">4.2.0",
        ">=4.0.0",
        "<=4.3.3",
        "<4.3.4",
        "<5",
        "4.0.0 - 4.3.3",
        "4.0.0 - 4",
        "4.2.0 || ^4.3.0",
        # not understood, so never blamed
        "latest",
        "npm:other@4.2.0",
        "4.2.0-beta.1",
        "git+https://example.com/x.git",
    ],
)
def test_ranges_that_allow_the_fix_or_are_not_understood(wanted: str) -> None:
    assert not _wanting(wanted)


@pytest.mark.parametrize(
    ("wanted", "patched", "held"),
    [
        ("^0.2.1", "0.3.0", True),
        ("^0.2.1", "0.2.5", False),
        ("^0.0.3", "0.0.4", True),
        ("^0.0", "0.0.9", False),
        ("^0.0", "0.1.0", True),
        ("^0", "0.9.0", False),
        ("^0", "1.0.0", True),
    ],
)
def test_caret_below_version_one(wanted: str, patched: str, held: bool) -> None:
    assert _wanting(wanted, patched) is held


def test_unknown_when_the_fix_is_not_a_plain_version() -> None:
    assert check_update(_lock(), "js-yaml", "4.2.0", "4.3.3-rc.1") is None
