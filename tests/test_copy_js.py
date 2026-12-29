import json
import shutil
import subprocess
from pathlib import Path

import pytest

HARNESS = Path(__file__).parent / "js" / "copy_harness.mjs"
NODE = shutil.which("node")
COMMAND = 'npm update "lodash"'

pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


def run(scenario: str) -> dict:
    assert NODE is not None
    result = subprocess.run(  # noqa: S603
        [NODE, str(HARNESS), scenario],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    return json.loads(result.stdout)


NOTHING = [False, False, ""]


def test_click_copies_the_text_and_marks_the_button_for_a_moment() -> None:
    out = run("ok")
    assert out["copied"] == [COMMAND]
    assert out["states"] == [[True, False, "Copied"], NOTHING]
    assert out["prompts"] == []


def test_second_click_restarts_the_moment() -> None:
    marked = [True, False, "Copied"]
    assert run("twice")["states"] == [marked, marked, marked, NOTHING]


def test_only_the_last_button_is_marked() -> None:
    out = run("two-buttons")
    assert out["copied"] == [COMMAND, "lodash@4.17.21"]
    last = [False, True, "Copied"]
    assert out["states"] == [[True, False, "Copied"], last, last, NOTHING]


@pytest.mark.parametrize("scenario", ["denied", "no-clipboard"])
def test_command_is_shown_when_it_cannot_be_copied(scenario: str) -> None:
    out = run(scenario)
    assert out["prompts"] == [COMMAND]
    assert out["states"] == [NOTHING, NOTHING]


def test_other_clicks_do_nothing() -> None:
    out = run("other")
    assert out == {"copied": [], "prompts": [], "states": [NOTHING, NOTHING]}
