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


def test_trend_is_a_stacked_filled_line_chart_critical_first():
    out = run("default")
    assert out["drawn"] is True
    assert out["type"] == "line"
    assert out["stacked"] is True
    assert out["fill"] is True
    assert out["order"] == ["Critical", "High", "Medium", "Low", "Unknown"]


def test_trend_defaults_to_last_90_days():
    state = run("default")["state"]
    assert state["labels"] == 90
    assert state["dataLengths"] == [90] * 5
    assert state["last"] == "d364"
    assert state["first"] == "d275"
    assert state["lastCritical"] == 364


def test_changing_range_slices_to_last_n_days_and_updates():
    out = run("change30")
    assert out["state"]["labels"] == 30
    assert out["state"]["dataLengths"] == [30] * 5
    assert out["state"]["last"] == "d364"
    assert out["updates"] == 1


def test_invalid_select_value_falls_back_to_90():
    assert run("invalid")["state"]["labels"] == 90
    out = run("changeBad")
    assert out["state"]["labels"] == 90


def test_missing_trend_data_draws_nothing():
    assert run("missing")["drawn"] is False


def test_missing_select_draws_nothing():
    assert run("noselect")["drawn"] is False


@pytest.mark.parametrize("scenario", ["malformedEmpty", "malformedSeries"])
def test_malformed_trend_data_draws_nothing_and_does_not_throw(scenario):
    assert run(scenario)["drawn"] is False


def test_series_that_is_not_a_list_is_skipped_others_still_drawn():
    out = run("malformedColumn")
    assert out["drawn"] is True
    assert out["order"] == ["High"]
    assert out["dataLengths"] == [90]


def test_swap_destroys_old_charts_redraws_and_keeps_chosen_range():
    out = run("swap")
    assert out["destroyed"] == 1
    assert out["redrawn"] is True
    assert out["rangeKept"] == "30"
    assert out["redrawnLabels"] == 30


def test_repo_chart_stacks_in_severity_order():
    assert run("repoOrder")["repo"] == [
        ["Critical", 1],
        ["High", 2],
        ["Medium", 4],
        ["Low", 3],
        ["Unknown", 5],
    ]
