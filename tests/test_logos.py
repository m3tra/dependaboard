"""Logos next to ecosystem names: one local SVG file, referenced by name."""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import dependaboard
from dependaboard.app import Settings, create_app
from dependaboard.models import Alert, RepoResult, RepoStatus, Severity, Snapshot
from tests.page import parse
from tests.test_style import contrast, dark, light

STATIC = Path(dependaboard.__file__).parent / "static"
LOGOS = (STATIC / "vendor" / "logos.svg").read_text("utf-8")
ICONS = (STATIC / "icons.svg").read_text("utf-8")
NOW = datetime(2026, 12, 1, tzinfo=UTC)
# Every ecosystem GitHub's advisory database has, by its name in alerts.
ECOSYSTEMS = (
    "actions",
    "composer",
    "erlang",
    "go",
    "maven",
    "npm",
    "nuget",
    "pip",
    "pub",
    "rubygems",
    "rust",
    "swift",
)


def _page(ecosystem: str, group: str) -> str:
    alert = Alert(
        repo="me/app",
        number=1,
        package="thing",
        ecosystem=ecosystem,
        severity=Severity.HIGH,
        summary="s",
        ghsa_id="G",
        manifest_path="x",
        created_at=NOW,
        patched_version="1.0",
        html_url=None,
    )
    snapshot = Snapshot((RepoResult("me/app", RepoStatus.OK, (alert,)),), NOW)

    async def fetch() -> Snapshot:
        return snapshot

    app = create_app(fetch, Settings(port=8000))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        return client.get(f"/?group={group}").text


@pytest.mark.parametrize("ecosystem", ECOSYSTEMS)
def test_logo_names_the_ecosystem(ecosystem: str) -> None:
    summary = parse(_page(ecosystem, "alerts")).one("#alerts").one("summary")
    logo = summary.one("svg.logo")
    assert logo.attrs["role"] == "img"
    assert logo.one("title").text() == ecosystem
    assert logo.one("use").attrs["href"] == f"/static/vendor/logos.svg#{ecosystem}"
    assert LOGOS.count(f'<symbol id="{ecosystem}" viewBox="0 0 24 24">') == 1


def test_unknown_ecosystem_shows_its_name() -> None:
    summary = parse(_page('new"#x', "alerts")).one("#alerts").one("summary")
    assert summary.all("svg.logo") == []
    assert summary.shown().startswith('new"#x thing')


@pytest.mark.parametrize("drawing", [LOGOS, ICONS])
def test_drawings_only_draw_shapes(drawing: str) -> None:
    assert set(re.findall(r"<([a-z]+)", drawing)) == {"svg", "symbol", "path"}
    assert "http" not in drawing.replace("http://www.w3.org/2000/svg", "")


@pytest.mark.parametrize("ecosystem", ECOSYSTEMS)
@pytest.mark.parametrize("theme", [dark, light])
def test_logo_color_is_readable_in_both_themes(ecosystem: str, theme) -> None:
    symbol = re.search(rf'<symbol id="{ecosystem}".*?</symbol>', LOGOS, flags=re.S)
    assert symbol
    main_color = re.findall(r'fill="(#[0-9A-F]{6})"', symbol.group())[0]
    for background in ("--bg", "--panel"):
        assert contrast(main_color, theme()[background]) >= 3


@pytest.mark.parametrize("ecosystem", ECOSYSTEMS)
def test_ecosystem_filter_choice_has_the_logo(ecosystem: str) -> None:
    body = _page(ecosystem, "alerts")
    options = body[body.index('<select id="ecosystem"') :].split("</select>")[0]
    assert re.search(
        rf'<option value="{ecosystem}"><svg class="logo"[^>]*>'
        rf'<use href="/static/vendor/logos\.svg#{ecosystem}"/></svg> '
        rf"{ecosystem} \(1\)</",
        options,
    )
    assert '<option value="">All ecosystems</option>' in options
    # The closed dropdown shows a copy of the chosen option, logo included.
    assert "<button><selectedcontent></selectedcontent></button>" in options
