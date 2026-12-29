import json
import shutil
import subprocess
from pathlib import Path

import pytest

HARNESS = Path(__file__).parent / "js" / "trend_harness.mjs"
NODE = shutil.which("node")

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


def test_trend_draws_the_serious_alerts_over_all():
    out = run("default")
    assert out["drawn"] is True
    assert out["type"] == "line"
    assert out["stacked"] is False
    assert out["fill"] == ["origin", "origin"]
    # The first dataset is drawn last, so it stays visible.
    assert out["order"] == ["Critical and high", "All"]


def test_trend_colors_come_from_the_theme():
    assert run("tokens")["colors"] == [["#445566"] * 2, ["#1122334d", "#112233"]]
    # Without the tokens Chart.js picks its own; "undefined4d" is not a color.
    assert run("default")["colors"] == [[None, None]] * 2


def test_trend_defaults_to_last_90_days():
    state = run("default")["state"]
    assert state["labels"] == 90
    assert state["dataLengths"] == [90] * 2
    assert state["last"] == "d364"
    assert state["first"] == "d275"
    assert state["lastValue"] == 364
    assert run("default")["notes"] == ["90"]


def test_changing_range_slices_to_last_n_days_and_updates():
    out = run("change30")
    assert out["state"]["labels"] == 30
    assert out["state"]["dataLengths"] == [30] * 2
    assert out["state"]["last"] == "d364"
    assert out["updates"] == 1
    assert out["notes"] == ["30"]


def test_invalid_select_value_falls_back_to_90():
    assert run("invalid")["state"]["labels"] == 90
    out = run("changeBad")
    assert out["state"]["labels"] == 90


def test_missing_trend_data_draws_nothing():
    assert run("missing")["drawn"] is False


def test_missing_select_draws_nothing():
    assert run("noselect")["drawn"] is False


@pytest.mark.parametrize("scenario", ["malformedEmpty", "malformedColumn"])
def test_malformed_trend_data_draws_nothing_and_does_not_throw(scenario):
    assert run(scenario)["drawn"] is False


def test_swap_redraws_the_chosen_range():
    out = run("swap")
    assert out["destroyed"] == 1
    assert out["redrawn"] is True
    assert out["rangeKept"] == "30"
    assert out["redrawnLabels"] == [f"d{n}" for n in range(335, 365)]
    assert out["redrawnData"] == [list(range(335, 365))] * 2
    assert out["notes"] == ["30"]
