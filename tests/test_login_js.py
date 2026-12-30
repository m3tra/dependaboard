import json
import shutil
import subprocess
from pathlib import Path

import pytest

HARNESS = Path(__file__).parent / "js" / "login_harness.mjs"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


def run(*answers: str) -> dict:
    assert NODE is not None
    result = subprocess.run(  # noqa: S603
        [NODE, str(HARNESS), json.dumps(answers)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=20,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize("state", ["idle", "expired", "denied", "failed"])
def test_page_reloads_once_when_the_wait_is_over(state: str) -> None:
    out = run("waiting", "waiting", state)
    assert out["fetches"] == ["/login/status"] * 3
    assert out["waits"] == [2000] * 3
    assert out["reloads"] == 1


@pytest.mark.parametrize("problem", ["offline", "500"])
def test_one_failed_question_does_not_end_the_wait(problem: str) -> None:
    out = run("waiting", problem, "waiting", "idle")
    assert (len(out["fetches"]), out["reloads"]) == (4, 1)


def test_five_failures_in_a_row_stop_and_say_so() -> None:
    out = run("offline")
    assert (len(out["fetches"]), out["reloads"]) == (5, 0)
    assert out["text"] == "dependaboard does not answer. Start it and reload this page."
