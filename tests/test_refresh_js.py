import json
import shutil
import subprocess
from pathlib import Path

import pytest

HARNESS = Path(__file__).parent / "js" / "refresh_harness.mjs"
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


def test_done_reloads_page():
    out = run("done")
    assert out["reloads"] == 1
    assert out["prevented"] is True
    assert out["regionHidden"] is False


def test_progress_text_and_bar_values():
    out = run("progress")
    assert out["reloads"] == 1
    assert "/refresh/start" in out["fetches"]
    assert out["fetches"].count("/refresh/status") == 2


def test_error_state_shows_message_reenables_button_no_reload():
    out = run("error")
    assert out["text"] == "Refresh failed: boom"
    assert out["buttonDisabled"] is False
    assert out["reloads"] == 0


def test_zero_repos_never_shows_nan():
    out = run("zero")
    assert "NaN" not in out["text"]
    assert out["max"] == 1
    assert out["reloads"] == 1


def test_idle_after_start_is_a_failure_not_an_endless_wait():
    out = run("idle")
    assert out["text"] == "Refresh lost, reload and retry"
    assert out["buttonDisabled"] is False
    assert out["reloads"] == 0


def test_start_rejected_shows_failure_and_reenables():
    out = run("start-fails")
    assert out["text"] == "Refresh failed, check the server"
    assert out["buttonDisabled"] is False
    assert out["fetches"] == ["/refresh/start"]


def test_five_poll_failures_give_up():
    out = run("poll-fails")
    assert out["text"] == "Refresh failed, check the server"
    assert out["buttonDisabled"] is False
    assert out["fetches"].count("/refresh/status") == 5


def test_missing_fetch_leaves_legacy_form_alone():
    out = run("no-fetch")
    assert out["listener"] is False
    assert out["fetches"] == []


def test_cancel_button_shown_while_refreshing():
    out = run("progress")
    assert out["cancelShownOnStart"] is True


def test_cancel_posts_and_reports_cancelled_then_reenables_refresh():
    out = run("cancel")
    assert "/refresh/cancel" in out["fetches"]
    assert out["text"] == "Refresh cancelled"
    assert out["buttonDisabled"] is False
    assert out["cancelHidden"] is True
    assert out["reloads"] == 0


def test_cancel_rejected_shows_failure():
    out = run("cancel-fails")
    assert "/refresh/cancel" in out["fetches"]
    assert out["text"] == "Cancel failed, check the server"
    assert out["buttonDisabled"] is False
    assert out["cancelHidden"] is True


def test_cancel_lost_race_to_completion_still_reloads():
    out = run("cancel-race")
    assert out["reloads"] == 1


def test_resume_mode_polls_without_posting_and_reloads_when_done():
    out = run("resume-done")
    assert "/refresh/start" not in out["fetches"]
    assert out["fetches"].count("/refresh/status") == 2
    assert out["reloads"] == 1


def test_resume_mode_shows_loading_progress_text():
    out = run("resume-running")
    assert out["text"] == "Loading: 3 / 10 repos"
    assert out["reloads"] == 0
    assert out["max"] == 10
    assert out["value"] == 3


@pytest.mark.parametrize(
    "scenario", ["resume-error", "resume-cancelled", "resume-idle"]
)
def test_resume_mode_reloads_so_the_server_can_show_the_outcome(scenario):
    out = run(scenario)
    assert out["reloads"] == 1
    assert "/refresh/start" not in out["fetches"]


def test_resume_mode_gives_up_after_poll_failures_without_reloading():
    out = run("resume-poll-fails")
    assert out["text"] == "Refresh failed, check the server"
    assert out["reloads"] == 0


def test_refresh_limit_tells_the_user_when_to_retry():
    out = run("limited")
    assert out["text"] == "Refresh is limited to once a minute. Try again in 42 s."
    assert out["buttonDisabled"] is False
    assert out["fetches"] == ["/refresh/start"]


def test_expired_dashboard_follows_the_running_refresh():
    out = run("resume-with-form")
    assert out["text"] == "Refreshing: 3 / 10 repos"
    assert "/refresh/start" not in out["fetches"]
