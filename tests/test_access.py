"""Access that renews itself, shared by several running processes."""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dependaboard.access import FixedAccess, LoginAccess
from dependaboard.github import FetchError, Setup, SetupNeeded
from dependaboard.github_login import Keys, LoginRefused
from dependaboard.models import RepoStatus
from dependaboard.store import Login, LoginStore

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
LONG = timedelta(minutes=10)
FRESH = Login(7, "octocat", "acc_1", NOW + LONG, "ref_1")
OLD = Login(7, "octocat", "acc_1", NOW + LONG - timedelta(seconds=1), "ref_1")
OTHER = Login(7, "octocat", "acc_9", NOW + timedelta(hours=8), "ref_9")
KEYS = Keys("acc_2", "ref_2", 28800)
RENEWED = Login(7, "octocat", "acc_2", NOW + timedelta(hours=8), "ref_2")


class FakeLogin:
    """Stands in for GitHubLogin.renew."""

    def __init__(self, outcome: Keys | Exception = KEYS) -> None:
        self.outcome = outcome
        self.used: list[str] = []
        self.meanwhile: Callable[[], object] = lambda: None
        self.go = asyncio.Event()
        self.go.set()

    async def renew(self, refresh_token: str) -> Keys:
        self.used.append(refresh_token)
        await self.go.wait()
        self.meanwhile()
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


@pytest.fixture
def store(tmp_path: Path) -> LoginStore:
    return LoginStore(tmp_path / "login.json")


def make(
    store: LoginStore, github: FakeLogin, secrets: list[str] | None = None
) -> LoginAccess:
    heard = [] if secrets is None else secrets
    return LoginAccess(store, github, lambda: NOW, heard.append, retry_wait=0.01)


def bad_key() -> LoginRefused:
    return LoginRefused("bad_refresh_token")


async def test_fixed_token() -> None:
    access = FixedAccess("tok")
    access.rejected("tok")
    assert await access.token() == "tok"
    assert access.key() == "tok"
    assert access.account is None


async def test_no_login_asks_to_sign_in(store: LoginStore) -> None:
    access = make(store, FakeLogin())
    with pytest.raises(SetupNeeded) as needed:
        await access.token()
    assert needed.value.setup is Setup.SIGN_IN
    assert access.account is None


async def test_login_with_ten_minutes_left_is_used(store: LoginStore) -> None:
    store.save(FRESH)
    github, secrets = FakeLogin(), []
    access = make(store, github, secrets)
    assert await access.token() == "acc_1"
    assert access.account == "octocat"
    assert github.used == []
    assert {"acc_1", "ref_1"} <= set(secrets)


async def test_login_close_to_its_end_is_renewed_and_saved(store: LoginStore) -> None:
    store.save(OLD)
    github = FakeLogin()
    assert await make(store, github).token() == "acc_2"
    assert github.used == ["ref_1"]
    assert store.load() == RENEWED


async def test_two_fetches_at_once_renew_once(store: LoginStore) -> None:
    store.save(OLD)
    github = FakeLogin()
    access = make(store, github)
    assert await asyncio.gather(access.token(), access.token()) == ["acc_2", "acc_2"]
    assert github.used == ["ref_1"]


async def test_cancelled_fetch_does_not_lose_the_new_keys(store: LoginStore) -> None:
    """The old key works once: losing the answer would end the sign-in."""
    store.save(OLD)
    github = FakeLogin()
    github.go.clear()
    access = make(store, github)
    waiting = asyncio.create_task(access.token())
    await asyncio.sleep(0.01)
    waiting.cancel()
    github.go.set()
    await access.aclose()
    assert store.load() == RENEWED


async def test_sign_in_and_out_elsewhere_count_at_once(store: LoginStore) -> None:
    access = make(store, FakeLogin())
    store.save(FRESH)
    assert await access.token() == "acc_1"
    store.save(OTHER)
    assert await access.token() == "acc_9"
    store.delete()
    with pytest.raises(SetupNeeded):
        await access.token()


async def test_another_process_renewed_first(store: LoginStore) -> None:
    store.save(OLD)
    github = FakeLogin(bad_key())
    asyncio.get_running_loop().call_later(0.003, store.save, OTHER)
    access = LoginAccess(store, github, lambda: NOW, [].append, retry_wait=0.05)
    assert await access.token() == "acc_9"
    assert store.load() == OTHER


async def test_refused_key_ends_the_sign_in(store: LoginStore) -> None:
    store.save(OLD)
    github = FakeLogin(bad_key())
    access = make(store, github)
    for _ in range(2):  # said again on a reload, without asking GitHub again
        with pytest.raises(SetupNeeded) as ended:
            await access.token()
        assert ended.value.setup is Setup.ENDED
    assert github.used == ["ref_1"]
    store.save(OTHER)
    assert await access.token() == "acc_9"


async def test_slow_renewal_in_another_process_wins_in_the_end(
    store: LoginStore,
) -> None:
    """The loser cannot tell a slow winner from a revoked sign-in."""
    store.save(OLD)
    winner = FakeLogin()
    winner.go.clear()
    slow = asyncio.create_task(make(store, winner).token())
    await asyncio.sleep(0)
    loser = make(LoginStore(store.path), FakeLogin(bad_key()))
    with pytest.raises(SetupNeeded):
        await loser.token()
    winner.go.set()
    assert await slow == "acc_2"
    assert store.load() == RENEWED
    assert await loser.token() == "acc_2"


@pytest.mark.parametrize(
    "outcome", [FetchError(RepoStatus.ERROR, "no network"), LoginRefused("odd")]
)
async def test_other_failures_keep_the_login(
    store: LoginStore, outcome: Exception
) -> None:
    store.save(OLD)
    with pytest.raises(FetchError) as err:
        await make(store, FakeLogin(outcome)).token()
    assert not isinstance(err.value, SetupNeeded)
    assert store.load() == OLD


async def test_sign_out_during_a_renewal_stays_signed_out(store: LoginStore) -> None:
    store.save(OLD)
    github = FakeLogin()
    github.meanwhile = store.delete
    with pytest.raises(SetupNeeded) as needed:
        await make(store, github).token()
    assert needed.value.setup is Setup.SIGN_IN
    assert store.load() is None


async def test_other_account_during_a_renewal_wins(store: LoginStore) -> None:
    store.save(OLD)
    github = FakeLogin()
    github.meanwhile = lambda: store.save(OTHER)
    assert await make(store, github).token() == "acc_9"
    assert store.load() == OTHER


async def test_keys_that_cannot_be_saved_are_used_from_memory(
    store: LoginStore, monkeypatch, caplog
) -> None:
    store.save(OLD)
    github = FakeLogin()
    access = make(store, github)

    def deny(_self: Path, _target: Path) -> None:
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", deny)
        caplog.set_level(logging.WARNING)
        assert [await access.token(), await access.token()] == ["acc_2", "acc_2"]
        assert caplog.text.count("Could not save") == 1
    assert github.used == ["ref_1"]
    assert await access.token() == "acc_2"
    assert LoginStore(store.path).load() == RENEWED  # saved once that worked again


async def test_rejected_token_is_renewed(store: LoginStore) -> None:
    store.save(FRESH)
    access = make(store, FakeLogin())
    access.rejected("acc_1")
    assert await access.token() == "acc_2"


async def test_rejected_token_that_was_replaced_is_not_renewed(
    store: LoginStore,
) -> None:
    store.save(OTHER)
    github = FakeLogin()
    access = make(store, github)
    access.rejected("acc_1")
    assert await access.token() == "acc_9"
    assert github.used == []


async def test_revoked_access_ends_the_sign_in(store: LoginStore) -> None:
    store.save(FRESH)
    access = make(store, FakeLogin(bad_key()))
    access.rejected("acc_1")
    with pytest.raises(SetupNeeded) as ended:
        await access.token()
    assert ended.value.setup is Setup.ENDED


async def test_key_stays_the_same_after_a_renewal(store: LoginStore) -> None:
    store.save(OLD)
    access = make(store, FakeLogin())
    before = access.key()
    await access.token()
    assert access.key() == before
    store.save(Login(8, "hubot", "a", NOW + LONG, "r"))
    assert access.key() != before
    store.delete()
    assert access.key() == ""
