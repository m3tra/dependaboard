"""GitHub's device login: two fixed addresses, no client secret."""

import logging
from collections.abc import Awaitable, Callable
from urllib.parse import parse_qsl

import httpx
import pytest
import respx

from dependaboard.github import FetchError
from dependaboard.github_login import (
    APP_SLUG,
    CLIENT_ID,
    INSTALL_URL,
    GitHubLogin,
    Keys,
    LoginRefused,
)
from dependaboard.models import RepoStatus

CODE_URL = "https://github.com/login/device/code"
TOKEN_URL = "https://github.com/login/oauth/access_token"  # an address
CODE = {
    "device_code": "dev_SECRET",
    "user_code": "WDJB-MJHT",
    "verification_uri": "https://evil.example/",
    "expires_in": 900,
    "interval": 5,
}
KEYS = {
    "access_token": "acc_SECRET",
    "expires_in": 28800,
    "refresh_token": "ref_SECRET",
    "refresh_token_expires_in": 15897600,
    "token_type": "bearer",
}

type Call = Callable[[GitHubLogin], Awaitable[object]]


async def request_code(login: GitHubLogin) -> object:
    return await login.request_code()


async def poll(login: GitHubLogin) -> object:
    return await login.poll("dev_SECRET")


async def renew(login: GitHubLogin) -> object:
    return await login.renew("ref_SECRET")


ALL = [(request_code, CODE_URL), (poll, TOKEN_URL), (renew, TOKEN_URL)]
TOKEN_CALLS = [poll, renew]


@pytest.fixture
def secrets() -> list[str]:
    return []


@pytest.fixture
def login(secrets: list[str]) -> GitHubLogin:
    return GitHubLogin(secrets.append)


def sent(route: respx.Route) -> dict[str, str]:
    request = route.calls.last.request
    assert request.headers["accept"] == "application/json"
    assert "authorization" not in request.headers
    return dict(parse_qsl(request.content.decode()))


def test_the_app_is_the_registered_one() -> None:
    assert CLIENT_ID.startswith("Iv")
    assert f"https://github.com/apps/{APP_SLUG}/installations/new" == INSTALL_URL


@respx.mock
async def test_request_code(login: GitHubLogin, secrets: list[str]) -> None:
    route = respx.post(CODE_URL).respond(json=CODE)
    code = await login.request_code()
    assert (code.user_code, code.device_code) == ("WDJB-MJHT", "dev_SECRET")
    assert (code.interval, code.expires_in) == (5, 900)
    assert "SECRET" not in repr(code)
    assert sent(route) == {"client_id": CLIENT_ID}
    assert secrets == ["dev_SECRET"]


@respx.mock
async def test_poll(login: GitHubLogin, secrets: list[str]) -> None:
    route = respx.post(TOKEN_URL).respond(json=KEYS)
    keys = await login.poll("dev_SECRET")
    assert keys == Keys("acc_SECRET", "ref_SECRET", 28800)
    assert "SECRET" not in repr(keys)
    assert sent(route) == {
        "client_id": CLIENT_ID,
        "device_code": "dev_SECRET",
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
    }
    assert secrets == ["acc_SECRET", "ref_SECRET"]


@respx.mock
async def test_renew(login: GitHubLogin, secrets: list[str]) -> None:
    route = respx.post(TOKEN_URL).respond(json=KEYS)
    assert await login.renew("old_SECRET") == Keys("acc_SECRET", "ref_SECRET", 28800)
    assert sent(route) == {
        "client_id": CLIENT_ID,
        "refresh_token": "old_SECRET",
        "grant_type": "refresh_token",
    }
    assert secrets == ["acc_SECRET", "ref_SECRET"]


@respx.mock
@pytest.mark.parametrize("call", TOKEN_CALLS)
@pytest.mark.parametrize(
    ("error", "code"),
    [
        ("authorization_pending", "authorization_pending"),
        ("slow_down", "slow_down"),
        ("expired_token", "expired_token"),
        ("access_denied", "access_denied"),
        ("bad_refresh_token", "bad_refresh_token"),
        ("SECRET new word", "unknown"),
        (["SECRET"], "unknown"),
    ],
)
async def test_refusal(
    login: GitHubLogin, call: Call, error: object, code: str
) -> None:
    respx.post(TOKEN_URL).respond(json={"error": error, "error_description": "SECRET"})
    with pytest.raises(LoginRefused) as refused:
        await call(login)
    assert refused.value.code == code
    assert "SECRET" not in str(refused.value)


@respx.mock
@pytest.mark.parametrize(
    "change",
    [
        {"user_code": "WDJB-MJHT<b>"},
        {"user_code": "wdjb-mjht"},
        {"user_code": 5},
        {"device_code": ""},
        {"device_code": None},
        {"interval": 0},
        {"interval": True},
        {"interval": "5"},
        {"expires_in": -1},
    ],
)
async def test_odd_code_answer_is_refused(
    login: GitHubLogin, change: dict[str, object], caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    respx.post(CODE_URL).respond(json=CODE | change)
    with pytest.raises(FetchError) as err:
        await login.request_code()
    assert err.value.status is RepoStatus.ERROR
    assert "WDJB" not in str(err.value) + caplog.text


@respx.mock
@pytest.mark.parametrize("call", TOKEN_CALLS)
@pytest.mark.parametrize(
    "change",
    [
        {"access_token": None},
        {"access_token": "a\nSECRET"},
        {"refresh_token": ""},
        {"expires_in": None},
    ],
)
async def test_odd_keys_are_refused(
    login: GitHubLogin, call: Call, change: dict[str, object], caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    respx.post(TOKEN_URL).respond(json=KEYS | change)
    with pytest.raises(FetchError) as err:
        await call(login)
    assert "SECRET" not in str(err.value) + caplog.text


@respx.mock
@pytest.mark.parametrize(("call", "url"), ALL)
@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500, json=KEYS | CODE),
        httpx.Response(404, text="SECRET"),
        httpx.Response(200, text="SECRET"),
        httpx.Response(200, json=["SECRET"]),
        httpx.Response(302, headers={"location": "https://evil.example/"}),
        httpx.ConnectError("SECRET"),
        httpx.ReadTimeout("SECRET"),
    ],
)
async def test_failed_call_is_a_fetch_error(
    login: GitHubLogin,
    call: Call,
    url: str,
    answer: httpx.Response | Exception,
    caplog,
) -> None:
    caplog.set_level(logging.DEBUG)
    respx.post(url).side_effect = [answer]
    with pytest.raises(FetchError) as err:
        await call(login)
    assert err.value.status is RepoStatus.ERROR
    assert "SECRET" not in str(err.value) + caplog.text
    assert len(respx.calls) == 1  # a redirect is not followed
