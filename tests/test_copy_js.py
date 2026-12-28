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


def test_click_copies_the_command_and_says_so_for_a_moment() -> None:
    out = run("ok")
    assert out["copied"] == [COMMAND]
    assert out["labels"] == ["Copied", "Copy fix"]
    assert out["prompts"] == []


@pytest.mark.parametrize(
    ("scenario", "label"), [("version", "Copy version"), ("twice", "Copy fix")]
)
def test_button_gets_its_own_label_back(scenario: str, label: str) -> None:
    labels = run(scenario)["labels"]
    assert labels[0] == "Copied"
    assert labels[-1] == label


@pytest.mark.parametrize("scenario", ["denied", "no-clipboard"])
def test_command_is_shown_when_it_cannot_be_copied(scenario: str) -> None:
    out = run(scenario)
    assert out["prompts"] == [COMMAND]
    assert out["labels"] == []


def test_other_clicks_do_nothing() -> None:
    assert run("other") == {"copied": [], "prompts": [], "labels": []}
