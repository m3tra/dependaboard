"""The pages for signing in, choosing repositories and signing out."""

from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from dependaboard.access import FixedAccess, LoginAccess
from dependaboard.app import SECURITY_HEADERS, Settings, create_app
from dependaboard.github import FetchError, Setup, SetupNeeded
from dependaboard.github_login import (
    INSTALL_URL,
    REVOKE_URL,
    VERIFY_URL,
    GitHubLogin,
    Keys,
    LoginRefused,
)
from dependaboard.login_flow import LoginFlow, LoginState
from dependaboard.models import RepoStatus, Snapshot
from dependaboard.sbom_cache import SbomCache
from dependaboard.store import (
    Login,
    LoginStore,
    SbomStore,
    SeenStore,
    SnapshotStore,
)
from tests.page import Node, parse
from tests.test_app import (
    BASE_URL,
    FIXED_NOW,
    SAME_ORIGIN,
    Stub,
    _async_client,
    make_alert,
    snapshot_with,
)
from tests.test_login_flow import FakeGitHub, hang

SIGN_IN = SetupNeeded(Setup.SIGN_IN)
LOGIN = Login(7, "octocat", "acc_SECRET", FIXED_NOW + timedelta(hours=8), "ref_SECRET")
OTHER = Login(8, "hubot", "acc_OTHER", FIXED_NOW + timedelta(hours=8), "ref_OTHER")


async def octocat(_token: str) -> tuple[int, str]:
    return 7, "octocat"


async def once(_seconds: float) -> None:
    """No wait between two questions to GitHub."""


class Site:
    """The app with a sign-in, its files in `folder`, and a made-up GitHub."""

    def __init__(
        self,
        folder: Path,
        outcome: Snapshot | Exception = SIGN_IN,
        *answers: Keys | Exception,
        login: Login | None = None,
    ) -> None:
        self.folder = folder
        self.logins = LoginStore(folder / "login.json")
        if login is not None:
            self.logins.save(login)
        access = LoginAccess(
            self.logins, GitHubLogin([].append), lambda: FIXED_NOW, [].append
        )
        github = FakeGitHub(*(answers or [LoginRefused("authorization_pending")]))
        self.flow = LoginFlow(
            github, self.logins, octocat, lambda: FIXED_NOW, once if answers else hang
        )
        self.fetch = Stub(outcome)
        self.app = create_app(
            self.fetch,
            Settings(port=8000),
            clock=lambda: FIXED_NOW,
            store=SnapshotStore(folder / "snapshot.json", access.key),
            seen=SeenStore(folder / "seen.json"),
            sboms=SbomCache(
                _no_sboms,
                SbomStore(folder / "sbom.json", access.key),
                owner=access.key,
            ),
            login=self.flow,
            access=access,
        )


async def _no_sboms(_repos: object, _on_result: object) -> None:
    """Loads nothing."""


@pytest.fixture
def site(tmp_path: Path) -> Site:
    return Site(tmp_path)


async def get(client: httpx.AsyncClient, url: str = "/") -> Node:
    response = await client.get(url)
    assert response.status_code == 200
    assert "SECRET" not in response.text
    assert "dev_" not in response.text  # the device code
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value
    root = parse(response.text)
    root.one("h1")
    return root


async def post(client: httpx.AsyncClient, url: str) -> httpx.Response:
    return await client.post(url, headers=SAME_ORIGIN)


def actions(root: Node) -> list[str]:
    return [form.attrs["action"] for form in root.all("form")]


async def test_start_page(site: Site) -> None:
    async with await _async_client(site.app) as client:
        root = await get(client)
    text = root.one("main").text()
    assert root.one("h1").text() == "Sign in to see your Dependabot alerts"
    assert actions(root) == ["/login/start"]
    assert "Your access stays on this computer." in text
    assert "read access to code" in text  # what the Contents permission means
    assert "GITHUB_TOKEN" in text
    assert root.all(".notice") == []
    assert root.all("script") == []


async def test_code_page(site: Site) -> None:
    async with await _async_client(site.app) as client:
        response = await post(client, "/login/start")
        assert (response.status_code, response.headers["location"]) == (303, "/")
        root = await get(client)
        status = await client.get("/login/status")
        await site.flow.aclose()
    assert status.json() == {"state": "waiting"}
    assert root.one("h1").text() == "Enter this code on GitHub"
    copy = root.one("button.copy")
    assert copy.attrs["data-copy"] == "WDJB-0001"
    assert copy.text() == "WDJB-0001"
    link = root.one("a.primary")
    assert link.attrs["href"] == VERIFY_URL
    assert link.attrs["target"] == "_blank"
    assert link.attrs["rel"] == "noopener noreferrer"
    assert root.one("#login-status").attrs["role"] == "status"
    assert actions(root) == ["/login/cancel"]
    assert root.one("noscript").one("meta").attrs["content"] == "5"
    scripts = [s.attrs["src"] for s in root.all("script")]
    assert scripts == ["/static/copy.js", "/static/login.js"]


async def test_cancel_goes_back_to_the_start(site: Site) -> None:
    async with await _async_client(site.app) as client:
        await post(client, "/login/start")
        assert (await post(client, "/login/cancel")).headers["location"] == "/"
        assert actions(await get(client)) == ["/login/start"]


async def test_confirmed_code_leads_to_the_alerts(tmp_path: Path) -> None:
    site = Site(tmp_path, SIGN_IN, Keys("acc_SECRET", "ref_SECRET", 28800))
    async with await _async_client(site.app) as client:
        await get(client)
        await post(client, "/login/start")
        for _ in range(20):
            if (await client.get("/login/status")).json() != {"state": "waiting"}:
                break
        site.fetch.outcome = snapshot_with(make_alert())
        root = await get(client)
    assert root.one("h1").text() == "1 open alert"


@pytest.mark.parametrize(
    ("state", "says"),
    [
        (LoginState.EXPIRED, "The code has expired."),
        (LoginState.DENIED, "You declined on GitHub."),
        (LoginState.FAILED, "Signing in did not work."),
        (LoginState.SIGNED_OUT, "You are signed out."),
    ],
)
async def test_notice_after_a_sign_in_that_did_not_work(
    site: Site, state: LoginState, says: str
) -> None:
    site.flow.state = state
    async with await _async_client(site.app) as client:
        root = await get(client)
    assert root.one(".notice").text().startswith(says)
    assert root.one(".notice").attrs["role"] == "status"
    assert actions(root) == ["/login/start"]


async def test_ended_sign_in_says_so(tmp_path: Path) -> None:
    site = Site(tmp_path, SetupNeeded(Setup.ENDED))
    async with await _async_client(site.app) as client:
        root = await get(client)
    assert root.one(".notice").text().startswith("Your sign-in has ended.")


async def test_failed_new_try_is_told_before_the_ended_sign_in(tmp_path: Path) -> None:
    site = Site(tmp_path, SetupNeeded(Setup.ENDED), login=LOGIN)
    site.flow.state = LoginState.DENIED
    async with await _async_client(site.app) as client:
        root = await get(client)
        site.flow.state = LoginState.SIGNED_OUT  # an older sign-out
        again = await get(client)
    assert root.one(".notice").text().startswith("You declined on GitHub.")
    assert again.one(".notice").text().startswith("Your sign-in has ended.")


async def test_choose_repositories(tmp_path: Path) -> None:
    site = Site(tmp_path, SetupNeeded(Setup.CHOOSE_REPOS), login=LOGIN)
    async with await _async_client(site.app) as client:
        root = await get(client)
        checked = await post(client, "/refresh")
        again = await get(client)
        site.fetch.outcome = snapshot_with(make_alert())
        assert (await post(client, "/refresh")).headers["location"] == "/"
        alerts = await get(client)
    assert root.one("h1").text() == "Choose the repositories to watch"
    assert "Signed in as octocat." in root.one("main").text()
    assert root.one("a.primary").attrs["href"] == INSTALL_URL
    assert actions(root) == ["/login/sign-out", "/refresh"]
    assert (checked.status_code, checked.headers["location"]) == (303, "/")
    assert again.one("h1").text() == root.one("h1").text()
    assert alerts.one("h1").text() == "1 open alert"


async def test_header_names_the_account(tmp_path: Path) -> None:
    site = Site(tmp_path, snapshot_with(make_alert()), login=LOGIN)
    async with await _async_client(site.app) as client:
        root = await get(client)
    header = root.one("header")
    assert header.one(".account").text() == "octocat"
    assert "/login/sign-out" in actions(header)
    (change,) = [
        a for a in root.one(".watch").all("a") if a.text() == "Change repositories"
    ]
    assert change.attrs["href"] == INSTALL_URL


def test_fixed_token_shows_nothing_of_the_sign_in() -> None:
    app = create_app(
        Stub(snapshot_with(make_alert())),
        Settings(port=8000),
        access=FixedAccess("tok"),
    )
    client = TestClient(app, base_url=BASE_URL)
    page = client.get("/").text
    for text in ("Sign out", "Change repositories", INSTALL_URL, "/login/"):
        assert text not in page
    for name in ("start", "cancel", "sign-out"):
        response = client.post(f"/login/{name}", headers=SAME_ORIGIN)
        assert response.status_code == 404
    assert client.get("/login/status").status_code == 404


@pytest.mark.parametrize("name", ["start", "cancel", "sign-out"])
async def test_other_sites_cannot_use_the_sign_in(tmp_path: Path, name: str) -> None:
    site = Site(tmp_path, login=LOGIN)
    async with await _async_client(site.app) as client:
        response = await client.post(
            f"/login/{name}", headers={"Origin": "https://evil.example"}
        )
    assert response.status_code == 403
    assert site.logins.load() == LOGIN
    assert site.flow.state is LoginState.IDLE


def names_in(folder: Path) -> set[str]:
    return {path.name for path in folder.iterdir()}


async def test_sign_out_leaves_nothing_behind(tmp_path: Path) -> None:
    site = Site(tmp_path, snapshot_with(make_alert()), login=LOGIN)
    async with await _async_client(site.app) as client:
        await get(client)
        await get(client)  # the SBOM file is written after the first
        assert names_in(tmp_path) == {
            "login.json",
            "snapshot.json",
            "seen.json",
            "sbom.json",
        }
        site.fetch.outcome = SIGN_IN
        response = await post(client, "/login/sign-out")
        assert (response.status_code, response.headers["location"]) == (303, "/")
        assert names_in(tmp_path) == set()
        root = await get(client)
    notice = root.one(".notice")
    assert notice.text().startswith("You are signed out.")
    assert notice.one("a").attrs["href"] == REVOKE_URL


@pytest.mark.parametrize(
    "name", ["login.json", "snapshot.json", "seen.json", "sbom.json"]
)
async def test_sign_out_that_cannot_delete_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    site = Site(tmp_path, snapshot_with(make_alert()), login=LOGIN)
    unlink = Path.unlink

    def deny(self: Path, missing_ok: bool = False) -> None:
        if self.name == name:
            raise PermissionError
        unlink(self, missing_ok=missing_ok)

    async with await _async_client(site.app) as client:
        await get(client)
        await get(client)
        monkeypatch.setattr(Path, "unlink", deny)
        response = await post(client, "/login/sign-out")
    assert response.status_code == 500
    text = parse(response.text).one("main").text()
    assert "Not everything was deleted" in text
    assert str(tmp_path / name) in text
    assert text.count(str(tmp_path)) == 1
    assert names_in(tmp_path) == {name}


async def test_other_account_never_sees_the_first_ones_alerts(tmp_path: Path) -> None:
    site = Site(
        tmp_path, snapshot_with(make_alert(package="first-secret")), login=LOGIN
    )
    async with await _async_client(site.app) as client:
        assert "first-secret" in (await client.get("/")).text
        site.logins.save(OTHER)  # by this process or another one
        site.fetch.outcome = snapshot_with(make_alert(package="second"))
        body = (await client.get("/")).text
    assert "second" in body
    assert "first-secret" not in body
    assert "hubot" in body


async def test_error_page_offers_a_way_out_of_a_broken_sign_in(tmp_path: Path) -> None:
    broken = FetchError(RepoStatus.ERROR, "GitHub did not renew the sign-in.")
    site = Site(tmp_path, broken, login=LOGIN)
    async with await _async_client(site.app) as client:
        root = parse((await client.get("/")).text)
    assert "/login/sign-out" in actions(root)


async def test_rejected_sign_in_is_not_blamed_on_a_token(tmp_path: Path) -> None:
    rejected = FetchError(RepoStatus.FORBIDDEN, "rejected")
    site = Site(tmp_path, rejected, login=LOGIN)
    async with await _async_client(site.app) as client:
        hint = parse((await client.get("/")).text).one(".hint").text()
    assert hint == "Sign out and sign in again."


async def test_shutdown_ends_a_waiting_sign_in(site: Site) -> None:
    async with site.app.router.lifespan_context(site.app):
        await site.flow.start()
        assert site.flow.user_code
    assert not site.flow.user_code
