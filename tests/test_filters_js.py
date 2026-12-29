import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
HARNESS = ROOT / "js" / "filters_harness.mjs"
SOURCE = ROOT.parent / "src" / "dependaboard" / "static" / "filters.js"
NODE = shutil.which("node")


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


def test_filters_js_has_no_dangerous_sinks() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    sinks = ("eval(", "innerHTML", "outerHTML", "new Function", "document.write")
    for sink in (*sinks, "insertAdjacentHTML"):
        assert sink not in source, sink
    assert "var " not in source
    assert not re.search(r"(?<![=!<>])==(?!=)|!=(?!=)", source)


needs_node = pytest.mark.skipif(NODE is None, reason="node not installed")


@needs_node
def test_change_fetches_form_url_and_swaps_in_place_without_reload() -> None:
    out = run("change")
    assert out["fetches"] == ["/?repo=me/app&dev=0"]
    assert out["accept"] == "text/html"
    assert out["swaps"] == 1
    assert out["pushed"] == ["/?repo=me/app&dev=0"]
    assert out["events"] == ["dependaboard:before-swap", "dependaboard:swapped"]
    assert out["assigned"] == []


@needs_node
def test_result_count_is_announced_after_a_swap() -> None:
    assert run("change")["announced"] == "2 of 16 alerts"


@needs_node
def test_submit_is_intercepted() -> None:
    out = run("submit")
    assert out["prevented"] == 1
    assert out["fetches"] == ["/?repo=me/app&dev=0"]
    assert out["swaps"] == 1


@needs_node
def test_in_place_link_click_swaps_in_place() -> None:
    out = run("click")
    assert out["prevented"] == 1
    assert out["fetches"] == ["/?severity=high"]
    assert out["pushed"] == ["/?severity=high"]


@needs_node
def test_modified_or_non_link_clicks_are_left_alone() -> None:
    out = run("modified-click")
    assert out["prevented"] == 0
    assert out["fetches"] == []


@needs_node
def test_focus_returns_to_the_control_that_was_used() -> None:
    assert run("focus")["focused"] == [["repo", {"preventScroll": True}]]


@needs_node
@pytest.mark.parametrize("scenario", ["change", "charts-same"])
def test_page_stays_where_it_was_scrolled(scenario: str) -> None:
    assert run(scenario)["scroll"] == [5, 700]


@needs_node
def test_focus_goes_to_the_alerts_when_the_used_link_is_gone() -> None:
    assert run("focus-gone")["focused"] == [["alerts", {"preventScroll": True}]]


@needs_node
def test_focus_goes_to_the_alerts_when_the_used_link_is_folded_away() -> None:
    assert [name for name, _ in run("focus-folded")["focused"]] == ["repo", "alerts"]


@needs_node
@pytest.mark.parametrize("scenario", ["http-error", "json", "no-live", "network"])
def test_unexpected_response_falls_back_to_normal_navigation(scenario: str) -> None:
    out = run(scenario)
    assert out["swaps"] == 0
    assert out["assigned"] == ["/?repo=me/app&dev=0"]


@needs_node
def test_newer_change_supersedes_older_request() -> None:
    out = run("race")
    assert out["aborted"] == 1
    assert out["swaps"] == 1
    assert out["pushed"] == ["/?repo=me/other"]
    assert out["assigned"] == []


@needs_node
def test_without_fetch_support_nothing_is_wired() -> None:
    assert run("no-fetch")["listeners"] == []


@needs_node
def test_expired_data_loads_the_full_page_so_it_can_follow_the_refresh() -> None:
    out = run("refresh-began")
    assert out["swaps"] == 0
    assert out["assigned"] == ["/?repo=me/app&dev=0"]


@needs_node
def test_filtering_during_a_followed_refresh_still_swaps_in_place() -> None:
    out = run("refresh-followed")
    assert out["swaps"] == 1
    assert out["assigned"] == []


@needs_node
def test_same_charts_stay_in_the_page_while_the_rest_is_replaced() -> None:
    out = run("charts-same")
    assert out["parts"] == ["new-top", "old-charts", "new-data", "new-table"]
    assert out["events"] == []  # charts.js redraws on these
    assert out["swaps"] == 0
    assert "busy" not in out
    assert out["pushed"] == ["/?repo=me/app&dev=0"]
    assert out["assigned"] == []


@needs_node
@pytest.mark.parametrize("scenario", ["charts-data", "charts-note"])
def test_charts_are_redrawn_when_their_numbers_or_notes_change(scenario: str) -> None:
    out = run(scenario)
    assert out["swaps"] == 1
    assert out["events"] == ["dependaboard:before-swap", "dependaboard:swapped"]


@needs_node
def test_text_typed_during_a_search_is_kept_with_the_caret_at_the_end() -> None:
    out = run("search-focus")
    assert out["focused"] == [["q", {"preventScroll": True}]]
    assert out["searchValue"] == "lodash new"
    assert out["caret"] == [10, 10]


@needs_node
def test_clear_button_in_the_search_box_reloads_but_enter_is_left_to_submit() -> None:
    assert run("search-cleared")["swaps"] == 1
    assert run("search-entered")["fetches"] == []


@needs_node
def test_search_typed_but_not_submitted_is_added_to_a_clicked_link() -> None:
    assert run("search-pending")["fetches"] == ["/?severity=high&q=lodash+%26+co"]


@needs_node
def test_back_shows_the_earlier_filters_without_adding_history() -> None:
    out = run("back")
    assert out["fetches"] == ["/?severity=high", "/"]
    assert out["swaps"] == 2
    assert out["pushed"] == ["/?severity=high"]
    assert out["replaced"] == []
    assert out["assigned"] == []


@needs_node
def test_repeating_the_shown_filters_adds_no_history() -> None:
    out = run("same-url")
    assert out["pushed"] == ["/?severity=high"]
    assert out["replaced"] == ["/?severity=high"]


@needs_node
def test_back_restores_the_earlier_search_text() -> None:
    out = run("back-search")
    assert out["focused"] == [["q", {"preventScroll": True}]]
    assert out["searchValue"] == "lodash"


@needs_node
def test_jump_inside_the_page_does_not_reload() -> None:
    assert run("fragment")["fetches"] == []


@needs_node
def test_back_to_the_shown_filters_cancels_a_running_change() -> None:
    out = run("back-while-loading")
    assert out["aborted"] == 1
    assert out["swaps"] == 0
    assert out["pushed"] == []
    assert out["assigned"] == []
    assert "busy" not in out
