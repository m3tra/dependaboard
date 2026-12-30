"""The wait between "Sign in" and GitHub's confirmation."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dependaboard.github import FetchError
from dependaboard.github_login import DeviceCode, Keys, LoginRefused
from dependaboard.login_flow import LoginFlow, LoginState
from dependaboard.models import RepoStatus
from dependaboard.store import Login, LoginStore

START = datetime(2026, 12, 1, 12, tzinfo=UTC)
KEYS = Keys("acc_SECRET", "ref_SECRET", 28800)
PENDING = LoginRefused("authorization_pending")
OFFLINE = FetchError(RepoStatus.ERROR, "no network")


class Time:
    """A clock that `sleep` moves on, without waiting."""

    def __init__(self) -> None:
        self.now = START
        self.waits: list[float] = []

    def __call__(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += timedelta(seconds=seconds)
        await asyncio.sleep(0)


class FakeGitHub:
    """Plays back the answers to `poll` in order; the last one repeats."""

    def __init__(self, *answers: Keys | Exception) -> None:
        self.answers = list(answers)
        self.codes = 0
        self.polls = 0
        self.code_error: Exception | None = None

    async def request_code(self) -> DeviceCode:
        self.codes += 1
        await asyncio.sleep(0)
        if self.code_error is not None:
            raise self.code_error
        return DeviceCode(f"WDJB-000{self.codes}", f"dev_{self.codes}", 5, 900)

    async def poll(self, device_code: str) -> Keys:
        assert device_code == f"dev_{self.codes}"
        answer = self.answers[min(self.polls, len(self.answers) - 1)]
        self.polls += 1
        if isinstance(answer, Exception):
            raise answer
        return answer


async def octocat(token: str) -> tuple[int, str]:
    assert token == KEYS.access_token
    return 7, "octocat"


@pytest.fixture
def time() -> Time:
    return Time()


@pytest.fixture
def store(tmp_path: Path) -> LoginStore:
    return LoginStore(tmp_path / "login.json")


async def ended(flow: LoginFlow) -> None:
    for _ in range(2000):
        if flow.state is not LoginState.WAITING:
            return
        await asyncio.sleep(0)
    pytest.fail("still waiting")


async def test_confirmed_code_saves_the_login(time: Time, store: LoginStore) -> None:
    github = FakeGitHub(PENDING, PENDING, KEYS)
    flow = LoginFlow(github, store, octocat, time, time.sleep)
    assert flow.state is LoginState.IDLE
    await flow.start()
    assert (flow.state, flow.user_code) == (LoginState.WAITING, "WDJB-0001")
    assert store.load() is None
    await ended(flow)
    assert (flow.state, flow.user_code) == (LoginState.IDLE, "")
    assert store.load() == Login(
        7, "octocat", "acc_SECRET", time.now + timedelta(hours=8), "ref_SECRET"
    )
    assert time.waits == [5, 5, 5]


async def test_slow_down_lengthens_the_wait(time: Time, store: LoginStore) -> None:
    github = FakeGitHub(LoginRefused("slow_down"), PENDING, KEYS)
    flow = LoginFlow(github, store, octocat, time, time.sleep)
    await flow.start()
    await ended(flow)
    assert time.waits == [5, 10, 10]


@pytest.mark.parametrize(
    ("word", "state"),
    [
        ("expired_token", LoginState.EXPIRED),
        ("access_denied", LoginState.DENIED),
        ("anything else", LoginState.FAILED),
    ],
)
async def test_refusal_ends_the_wait(
    time: Time, store: LoginStore, word: str, state: LoginState
) -> None:
    flow = LoginFlow(
        FakeGitHub(PENDING, LoginRefused(word)), store, octocat, time, time.sleep
    )
    await flow.start()
    await ended(flow)
    assert (flow.state, flow.user_code) == (state, "")
    assert store.load() is None


async def test_dropped_network_does_not_end_the_wait(
    time: Time, store: LoginStore
) -> None:
    flow = LoginFlow(FakeGitHub(OFFLINE, KEYS), store, octocat, time, time.sleep)
    await flow.start()
    await ended(flow)
    assert store.load() is not None


async def test_code_ends_with_its_time_even_offline(
    time: Time, store: LoginStore
) -> None:
    flow = LoginFlow(FakeGitHub(OFFLINE), store, octocat, time, time.sleep)
    await flow.start()
    await ended(flow)
    assert flow.state is LoginState.EXPIRED
    assert time.now == START + timedelta(seconds=900)


@pytest.mark.parametrize("error", [OFFLINE, LoginRefused("x"), ValueError("bug")])
async def test_no_code_is_a_failure(
    time: Time, store: LoginStore, error: Exception
) -> None:
    github = FakeGitHub(KEYS)
    github.code_error = error
    flow = LoginFlow(github, store, octocat, time, time.sleep)
    await flow.start()
    assert (flow.state, flow.user_code) == (LoginState.FAILED, "")
    github.code_error = None
    await flow.start()
    assert flow.state is LoginState.WAITING
    await flow.aclose()


async def test_unknown_account_is_a_failure(time: Time, store: LoginStore) -> None:
    async def nobody(_token: str) -> tuple[int, str]:
        raise OFFLINE

    flow = LoginFlow(FakeGitHub(KEYS), store, nobody, time, time.sleep)
    await flow.start()
    await ended(flow)
    assert flow.state is LoginState.FAILED
    assert store.load() is None


async def hang(_seconds: float) -> None:
    await asyncio.Event().wait()


async def test_second_start_keeps_the_first_code(time: Time, store: LoginStore) -> None:
    """Two clicks, or two tabs: the code the user may be typing must stay valid."""
    github = FakeGitHub(PENDING)
    flow = LoginFlow(github, store, octocat, time, hang)
    await asyncio.gather(flow.start(), flow.start())
    await flow.start()
    assert (github.codes, flow.user_code) == (1, "WDJB-0001")
    await flow.aclose()


async def test_cancel_then_start_gives_a_new_code(
    time: Time, store: LoginStore
) -> None:
    flow = LoginFlow(FakeGitHub(PENDING), store, octocat, time, hang)
    await flow.start()
    flow.cancel()
    assert (flow.state, flow.user_code) == (LoginState.IDLE, "")
    await flow.start()
    await asyncio.sleep(0)
    assert (flow.state, flow.user_code) == (LoginState.WAITING, "WDJB-0002")
    await flow.aclose()


async def test_cancel_while_asking_for_a_code_releases_the_page(
    time: Time, store: LoginStore
) -> None:
    flow = LoginFlow(FakeGitHub(PENDING), store, octocat, time, hang)
    starting = asyncio.create_task(flow.start())
    await asyncio.sleep(0)
    flow.cancel()
    await asyncio.wait_for(starting, 1)
    assert flow.state is LoginState.IDLE


async def test_shutdown_ends_the_wait(time: Time, store: LoginStore) -> None:
    before = asyncio.all_tasks()
    flow = LoginFlow(FakeGitHub(PENDING), store, octocat, time, hang)
    await flow.aclose()  # nothing runs yet
    await flow.start()
    await flow.aclose()
    assert asyncio.all_tasks() == before


async def test_sign_out_deletes_the_login_and_ends_a_wait(
    time: Time, store: LoginStore
) -> None:
    store.save(Login(7, "octocat", "a", START, "r"))
    flow = LoginFlow(FakeGitHub(PENDING), store, octocat, time, hang)
    await flow.start()
    assert flow.sign_out() is True
    assert (flow.state, store.load()) == (LoginState.SIGNED_OUT, None)
    await flow.aclose()


async def test_sign_out_that_fails_is_no_sign_out(
    time: Time, store: LoginStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(LoginStore, "delete", lambda _self: False)
    flow = LoginFlow(FakeGitHub(PENDING), store, octocat, time, hang)
    assert flow.sign_out() is False
    assert flow.state is LoginState.IDLE
