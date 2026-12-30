"""SBOM parsing, search, fetching and background cache."""

import asyncio
import json
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx

from dependaboard import github, sbom_fetch
from dependaboard.access import FixedAccess
from dependaboard.github import Setup, SetupNeeded
from dependaboard.models import Alert, Severity
from dependaboard.sbom import (
    MAX_ROWS,
    Package,
    RepoSbom,
    SbomSearch,
    parse_sbom,
    search_sboms,
)
from dependaboard.sbom_cache import MIN_PAUSE, SBOM_RETRY, SBOM_TTL, SbomCache
from dependaboard.sbom_fetch import (
    PROBLEM_FAILED,
    PROBLEM_NO_ACCESS,
    is_allowed_download_url,
    make_sbom_fetcher,
)
from dependaboard.store import SbomStore, make_sbom_store
from dependaboard.view import ViewParams

NOW = datetime(2026, 12, 1, 12, tzinfo=UTC)
SBOM_API = "https://api.github.com/repos/me/app/dependency-graph/sbom"
REPORT = f"{SBOM_API}/fetch-report/0a1b-2c"
DOWNLOAD = "https://store.blob.core.windows.net/x/report?sig=SIGNATURE"


def spdx(name: object, version: object, purl: str, spdx_id: str = "x") -> dict:
    return {
        "SPDXID": spdx_id,
        "name": name,
        "versionInfo": version,
        "externalRefs": [{"referenceType": "purl", "referenceLocator": purl}],
    }


def document(*packages: dict) -> dict:
    root = spdx("com.github.me/app", "main", "pkg:github/me/app@main", "root")
    return {
        "packages": [root, *packages],
        "relationships": [
            {"relationshipType": "DESCRIBES", "relatedSpdxElement": "root"},
            {"relationshipType": "DEPENDS_ON", "relatedSpdxElement": "x"},
        ],
    }


LODASH = spdx("lodash", "4.17.20", "pkg:npm/lodash@4.17.20")


def test_parse_maps_ecosystems_and_drops_the_repo_itself() -> None:
    raw = document(
        LODASH,
        LODASH,
        spdx("requests", "2.0", "pkg:pypi/requests@2.0"),
        spdx("actions/cache", "abc", "pkg:githubactions/actions/cache@abc"),
        spdx("odd", None, "nonsense"),
    )
    expected = (
        Package("actions/cache", "abc", "actions"),
        Package("lodash", "4.17.20", "npm"),
        Package("odd", "", "other"),
        Package("requests", "2.0", "pip"),
    )
    assert parse_sbom(raw) == expected
    assert parse_sbom({"sbom": raw}) == expected


@pytest.mark.parametrize(
    "raw", [None, [], "x", {}, {"packages": None}, {"sbom": []}, {"message": "no"}]
)
def test_other_json_is_not_an_empty_sbom(raw: object) -> None:
    assert parse_sbom(raw) is None


def test_parse_skips_broken_entries_and_cleans_text() -> None:
    raw = {
        "packages": [
            None,
            7,
            {"name": 5},
            {"name": "a\u202eb\x00", "externalRefs": "no"},
            spdx("x" * 999, "1", "pkg:npm/x"),
        ],
        "relationships": [None, "x"],
    }
    parsed = parse_sbom(raw)
    assert parsed is not None
    assert [(p.name, p.ecosystem) for p in parsed] == [
        ("ab", "other"),
        ("x" * 200, "npm"),
    ]


def sbom(repo: str, *packages: Package, problem: str = "") -> RepoSbom:
    return RepoSbom(repo, NOW, packages, problem)


def alert(repo: str, package: str, ecosystem: str, number: int = 1) -> Alert:
    return Alert(
        repo=repo,
        number=number,
        package=package,
        ecosystem=ecosystem,
        severity=Severity.HIGH,
        summary="s",
        ghsa_id="g",
        manifest_path="m",
        created_at=NOW,
        patched_version=None,
        html_url=None,
    )


def search(
    text: str,
    *sboms: RepoSbom,
    alerts: Sequence[Alert] = (),
    repos: Sequence[str] = ("me/a", "me/b", "me/c"),
    **params: str,
) -> SbomSearch:
    view = ViewParams(
        search=text, repo=params.get("repo"), ecosystem=params.get("ecosystem")
    )
    return search_sboms({s.repo: s for s in sboms}, repos, alerts, view)


OLD, NEW = Package("lodash", "4.17.20", "npm"), Package("lodash", "4.17.21", "npm")


def test_search_joins_versions_per_repo_and_counts_alerts() -> None:
    found = search(
        "LODASH",
        sbom("me/b", OLD),
        sbom("me/a", NEW, OLD, Package("react", "1", "npm")),
        alerts=[
            alert("me/a", "lodash", "npm", 1),
            alert("me/a", "lodash", "npm", 2),
            alert("me/a", "lodash", "pip", 3),
        ],
    )
    assert [(u.repo, u.versions, u.alert_count) for u in found.rows] == [
        ("me/a", ("4.17.20", "4.17.21"), 2),
        ("me/b", ("4.17.20",), 0),
    ]
    assert (found.total, found.repo_count, found.loaded) == (2, 2, 2)


def test_search_matches_name_with_version() -> None:
    found = search("lodash 4.17.20", sbom("me/a", NEW), sbom("me/b", OLD))
    assert [u.repo for u in found.rows] == ["me/b"]


def test_pip_names_match_alerts_whatever_the_separator() -> None:
    found = search(
        "ruamel",
        sbom("me/a", Package("ruamel-yaml", "1", "pip")),
        alerts=[alert("me/a", "ruamel.yaml", "pip")],
    )
    assert found.rows[0].alert_count == 1


def test_repo_and_ecosystem_filters_apply() -> None:
    sboms = (sbom("me/a", OLD, Package("lodash", "1", "pip")), sbom("me/b", OLD))
    by_repo = search("lodash", *sboms, repo="me/b")
    assert [u.repo for u in by_repo.rows] == ["me/b"]
    assert by_repo.waiting == 0
    by_ecosystem = search("lodash", *sboms, ecosystem="pip")
    assert [u.ecosystem for u in by_ecosystem.rows] == ["pip"]


def test_search_reports_every_gap() -> None:
    failed = RepoSbom("me/b", NOW, None, "nope")
    found = search("lodash", sbom("me/a", OLD, problem="old"), failed)
    assert found.waiting == 1
    assert found.unavailable == (failed,)
    assert [s.repo for s in found.outdated] == ["me/a"]


def test_repo_no_longer_listed_is_left_out() -> None:
    assert search("lodash", sbom("me/gone", OLD)).total == 0


def test_rows_are_capped_but_the_total_is_not() -> None:
    many = [Package(f"p{i:04}", "1", "npm") for i in range(MAX_ROWS + 3)]
    found = search("p", sbom("me/a", *many))
    assert (len(found.rows), found.total) == (MAX_ROWS, MAX_ROWS + 3)


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        (DOWNLOAD, True),
        ("https://objects.githubusercontent.com/x", True),
        ("http://store.blob.core.windows.net/x", False),
        ("https://store.blob.core.windows.net.evil.example/x", False),
        ("https://evilblob.core.windows.net/x", False),
        ("https://user:pw@store.blob.core.windows.net/x", False),
        ("https://store.blob.core.windows.net:8443/x", False),
        ("https://127.0.0.1/x", False),
        ("https://[bad/x", False),
        ("", False),
    ],
)
def test_download_address_is_checked(url: str, allowed: bool) -> None:
    assert is_allowed_download_url(url) is allowed


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record waits instead of sleeping."""
    waited: list[float] = []

    async def no_sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(github.asyncio, "sleep", no_sleep)
    return waited


async def fetch(*repos: str) -> list[RepoSbom]:
    results: list[RepoSbom] = []
    await make_sbom_fetcher(FixedAccess("tok_secret"))(
        repos or ("me/app",), results.append
    )
    return results


def mock_started(url: str = REPORT) -> respx.Route:
    reply = httpx.Response(201, json={"sbom_url": url})
    return respx.get(f"{SBOM_API}/generate-report").mock(return_value=reply)


def mock_ready(location: str = DOWNLOAD) -> respx.Route:
    ready = httpx.Response(302, headers={"location": location})
    waiting = httpx.Response(202, headers={"retry-after": "3"})
    return respx.get(REPORT).mock(side_effect=[waiting, ready])


@respx.mock
async def test_fetch_waits_for_the_report_and_sends_no_token_to_the_download_host(
    waits: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="dependaboard")
    started, ready = mock_started(), mock_ready()
    download = respx.get(DOWNLOAD).respond(json=document(LODASH))
    (result,) = await fetch()
    assert result.packages == (OLD,)
    assert result.problem == ""
    assert sum(waits) == 4  # 1 s, 2 more as asked, 1 s
    for route in (started, ready):
        assert route.calls[0].request.headers["authorization"] == "Bearer tok_secret"
    assert "authorization" not in download.calls[0].request.headers
    assert all(call.request.method == "GET" for call in respx.calls)
    assert "SIGNATURE" not in caplog.text
    assert "tok_secret" not in caplog.text


@respx.mock
@pytest.mark.parametrize(
    ("status", "problem"),
    [(403, PROBLEM_NO_ACCESS), (404, PROBLEM_NO_ACCESS), (500, PROBLEM_FAILED)],
)
async def test_refused_report_is_a_problem_not_an_empty_sbom(
    status: int, problem: str
) -> None:
    respx.get(f"{SBOM_API}/generate-report").respond(status, json={"message": "x"})
    (result,) = await fetch()
    assert (result.packages, result.problem) == (None, problem)


@respx.mock
async def test_rejected_access_is_no_problem_of_the_repo() -> None:
    """The next page load tries again; a recorded problem would wait an hour."""
    respx.get(f"{SBOM_API}/generate-report").respond(401)
    assert await fetch() == []


async def test_missing_sign_in_is_logged_without_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fetcher(repos: object, on_result: object) -> None:
        raise SetupNeeded(Setup.SIGN_IN)

    cache = SbomCache(fetcher, None, CLOCK)
    await settle(cache, "me/a")
    assert dict(cache.sboms) == {}
    assert "SBOMs" in caplog.text
    assert "Traceback" not in caplog.text


@respx.mock
@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/repos/me/app/dependency-graph/sbom/fetch-report/1",
        "https://api.github.com/user",
        "http://api.github.com/repos/me/app/dependency-graph/sbom/fetch-report/1",
    ],
)
async def test_token_is_not_sent_to_an_unexpected_report_address(
    url: str, waits: list[float]
) -> None:
    mock_started(url)
    # A working reply, so only the address check can make this fail.
    wrong = respx.get(url).respond(302, headers={"location": DOWNLOAD})
    respx.get(DOWNLOAD).respond(json=document(LODASH))
    (result,) = await fetch()
    assert result.problem == PROBLEM_FAILED
    assert not wrong.called


@respx.mock
async def test_unexpected_download_address_is_not_followed(waits: list[float]) -> None:
    mock_started()
    mock_ready("https://evil.example/report")
    evil = respx.get("https://evil.example/report").respond(json=document(LODASH))
    (result,) = await fetch()
    assert result.problem == PROBLEM_FAILED
    assert not evil.called


@respx.mock
async def test_report_that_is_never_ready_gives_up(
    waits: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(github, "SBOM_POLLS", 3)
    mock_started()
    polls = respx.get(REPORT).respond(202, headers={"retry-after": "9999"})
    (result,) = await fetch()
    assert result.problem == PROBLEM_FAILED
    assert polls.call_count == 3
    assert sum(waits) == 15


@respx.mock
@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"message": "no"}),
        httpx.Response(403, text="expired"),
        httpx.Response(302, headers={"location": "https://evil.example/"}),
        httpx.Response(200, json=document(LODASH)),
        httpx.ConnectError("SIGNATURE"),
    ],
    ids=["html", "other-json", "refused", "redirect", "too-large", "network"],
)
async def test_bad_download_is_a_problem_and_the_url_stays_out_of_the_log(
    reply: httpx.Response | Exception,
    waits: list[float],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sbom_fetch, "MAX_SBOM_BYTES", 100)
    mock_started()
    mock_ready()
    respx.get(DOWNLOAD).mock(side_effect=[reply])
    (result,) = await fetch()
    assert (result.packages, result.problem) == (None, PROBLEM_FAILED)
    assert "SIGNATURE" not in caplog.text


@respx.mock
async def test_one_bad_repo_does_not_stop_the_others(waits: list[float]) -> None:
    mock_started()
    mock_ready()
    respx.get(DOWNLOAD).respond(json=document(LODASH))
    results = {r.repo: r for r in await fetch("../etc", "me/app")}
    assert results["../etc"].problem == PROBLEM_FAILED
    assert results["me/app"].packages == (OLD,)


class Fetcher:
    """Answers with one package per repo, or None for repos listed in `failing`."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.failing: set[str] = set()
        self.gate: asyncio.Event | None = None

    async def __call__(
        self, repos: Sequence[str], on_result: Callable[[RepoSbom], None]
    ) -> None:
        self.calls.append(list(repos))
        if self.gate is not None:
            await self.gate.wait()
        for repo in repos:
            bad = repo in self.failing
            on_result(RepoSbom(repo, CLOCK.now, None if bad else (OLD,), "x" * bad))


class Clock:
    now = NOW

    def __call__(self) -> datetime:
        return self.now


CLOCK = Clock()


@pytest.fixture(autouse=True)
def reset_clock() -> None:
    CLOCK.now = NOW


async def settle(cache: SbomCache, *repos: str) -> None:
    cache.ensure(repos)
    for _ in range(5):
        await asyncio.sleep(0)


async def test_cache_fetches_only_what_is_missing_expired_or_failed() -> None:
    fetcher = Fetcher()
    fetcher.failing = {"me/b"}
    cache = SbomCache(fetcher, clock=CLOCK)
    await settle(cache, "me/a", "me/b")
    await settle(cache, "me/a", "me/b", "me/new")
    assert fetcher.calls == [["me/a", "me/b"]]  # just ended: pause first
    CLOCK.now = NOW + MIN_PAUSE
    await settle(cache, "me/a", "me/b", "me/new")
    CLOCK.now = NOW + SBOM_RETRY
    await settle(cache, "me/a", "me/b", "me/new")
    CLOCK.now = NOW + SBOM_TTL
    await settle(cache, "me/a")
    assert fetcher.calls[1:] == [["me/new"], ["me/b"], ["me/a"]]


async def test_failed_update_keeps_the_earlier_packages() -> None:
    fetcher = Fetcher()
    cache = SbomCache(fetcher, clock=CLOCK)
    await settle(cache, "me/a")
    CLOCK.now, fetcher.failing = NOW + SBOM_TTL, {"me/a"}
    await settle(cache, "me/a")
    assert cache.sboms["me/a"] == RepoSbom("me/a", CLOCK.now, (OLD,), "x")


async def test_running_fetch_is_not_started_twice_and_stops_on_close() -> None:
    fetcher = Fetcher()
    fetcher.gate = asyncio.Event()
    cache = SbomCache(fetcher, clock=CLOCK)
    await settle(cache, "me/a")
    await settle(cache, "me/a", "me/b")
    assert len(fetcher.calls) == 1
    await cache.aclose()
    assert cache.sboms == {}
    await cache.aclose()


async def test_crash_is_logged_and_not_repeated_at_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = []

    async def broken(repos: Sequence[str], on_result: object) -> None:
        calls.append(repos)
        raise RuntimeError

    cache = SbomCache(broken, clock=CLOCK)
    await settle(cache, "me/a")
    await settle(cache, "me/a")
    assert len(calls) == 1
    assert "crashed" in caplog.text


async def test_saved_sboms_are_reused_after_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "new" / "sbom.json"
    await settle(SbomCache(Fetcher(), SbomStore(path, lambda: "key"), CLOCK), "me/a")
    again = Fetcher()
    cache = SbomCache(again, SbomStore(path, lambda: "key"), CLOCK)
    await settle(cache, "me/a")
    assert again.calls == []
    assert cache.sboms["me/a"].packages == (OLD,)
    assert SbomStore(path, lambda: "other").load() == ()


@pytest.mark.parametrize("content", [b"", b"[]", b"\xff", b'{"key": "key"}'])
def test_damaged_sbom_file_is_ignored_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: bytes
) -> None:
    path = tmp_path / "sbom.json"
    path.write_bytes(content)
    assert SbomStore(path, lambda: "key").load() == ()
    assert str(path) in caplog.text


def test_make_sbom_store_hides_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    store = make_sbom_store(lambda: "tok_secret", False, False)
    assert store is not None
    store.save([sbom("me/a", OLD)])
    saved = tmp_path / ".cache" / "dependaboard" / "sbom.json"
    assert json.loads(saved.read_text(encoding="utf-8"))["sboms"]
    assert "tok_secret" not in saved.read_text(encoding="utf-8")


def test_make_sbom_store_without_a_home_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_home() -> Path:
        raise RuntimeError

    monkeypatch.setattr(Path, "home", no_home)
    assert make_sbom_store(lambda: "tok", False, False) is None


def files_in(folder: Path) -> list[Path]:
    return list(folder.iterdir())


async def test_clear_during_a_load_saves_nothing(tmp_path: Path) -> None:
    fetcher = Fetcher()
    fetcher.gate = asyncio.Event()
    store = SbomStore(tmp_path / "sbom.json", lambda: "key")
    cache = SbomCache(fetcher, store, CLOCK)
    cache.ensure(["me/a"])
    await asyncio.sleep(0)
    assert cache.forget() is True
    fetcher.gate.set()
    for _ in range(5):
        await asyncio.sleep(0)
    assert dict(cache.sboms) == {}
    assert files_in(tmp_path) == []


async def test_forget_deletes_the_saved_sboms_and_the_pause(tmp_path: Path) -> None:
    fetcher = Fetcher()
    store = SbomStore(tmp_path / "sbom.json", lambda: "key")
    cache = SbomCache(fetcher, store, CLOCK)
    await settle(cache, "me/a")
    assert store.load() != ()
    assert cache.forget() is True
    assert store.load() == ()
    await settle(cache, "me/a")
    assert len(fetcher.calls) == 2


async def test_sboms_of_the_previous_account_are_not_kept(tmp_path: Path) -> None:
    owner = ["account:7"]
    fetcher = Fetcher()
    fetcher.gate = asyncio.Event()
    store = SbomStore(tmp_path / "sbom.json", lambda: owner[0])
    cache = SbomCache(fetcher, store, CLOCK, lambda: owner[0])
    cache.ensure(["me/a"])
    await asyncio.sleep(0)
    owner[0] = "account:8"
    fetcher.gate.set()
    await settle(cache, "me/b")
    assert "me/a" not in cache.sboms
    assert "me/a" not in {s.repo for s in store.load()}
