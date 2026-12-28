import re
from pathlib import Path

import pytest

import dependaboard

CSS = (Path(dependaboard.__file__).parent / "static" / "style.css").read_text("utf-8")
TEMPLATE = (Path(dependaboard.__file__).parent / "templates" / "index.html").read_text(
    "utf-8"
)
TOKENS = [
    "--bg",
    "--panel",
    "--border",
    "--text",
    "--muted",
    "--accent",
    "--sev-critical",
    "--sev-high",
    "--sev-medium",
    "--sev-low",
    "--sev-unknown",
]
SEVERITIES = ("critical", "high", "medium", "low", "unknown")
LIGHT_MEDIA = "@media (prefers-color-scheme: light)"


def tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})\s*;", block))


def dark() -> dict[str, str]:
    match = re.search(r":root\s*\{([^}]*)\}", CSS)
    assert match, "dark :root block missing"
    return tokens(match.group(1))


def light() -> dict[str, str]:
    start = CSS.index(LIGHT_MEDIA)
    match = re.search(r":root\s*\{([^}]*)\}", CSS[start:])
    assert match, "light :root block missing"
    return tokens(match.group(1))


def luminance(color: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(int(color[i : i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_dark_defaults_match_spec():
    t = dark()
    assert set(TOKENS) <= t.keys()
    assert (t["--bg"], t["--panel"], t["--border"], t["--text"], t["--muted"]) == (
        "#0d1117",
        "#161b22",
        "#30363d",
        "#e6edf3",
        "#8b949e",
    )


def test_light_scheme_overrides_every_token():
    assert set(TOKENS) <= light().keys()


@pytest.mark.parametrize("scheme", [dark, light])
@pytest.mark.parametrize(
    ("fg", "bg"),
    [
        ("--text", "--bg"),
        ("--text", "--panel"),
        ("--muted", "--bg"),
        ("--muted", "--panel"),
        ("--accent", "--panel"),
        *[(f"--sev-{s}", "--panel") for s in SEVERITIES],
    ],
)
def test_aa_contrast(scheme, fg, bg):
    t = scheme()
    assert contrast(t[fg], t[bg]) >= 4.5


def test_contrast_helper_known_values():
    assert contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)


def test_no_external_resources():
    assert "@import" not in CSS
    assert "url(" not in CSS
    assert "http" not in CSS


def test_accessibility_hooks_present():
    assert ":focus-visible" in CSS
    assert "prefers-reduced-motion" in CSS
    assert ".visually-hidden" in CSS


def test_hex_colours_only_in_root_blocks():
    rest = re.sub(r":root\s*\{[^}]*\}", "", CSS)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", rest)


@pytest.mark.parametrize(
    "selector",
    [
        ".site-header",
        ".brand",
        ".header-meta",
        ".tiles",
        ".tile",
        ".tile-critical",
        ".tile-high",
        ".tile-label",
        ".tile-value",
        ".chart-grid",
        ".chart-card",
        ".chart-box",
        ".filter-bar",
        ".chips",
        ".action-chips",
        ".view-chips",
        ".group-alerts",
        ".group-row",
        ".group-table",
        ".group-text",
        ".chip",
        '.chip[aria-current="true"]',
        ".filters",
        ".field",
        ".hint",
        ".table-wrap",
        ".table",
        ".sort",
        "th[aria-sort]",
        ".badge",
        ".pkg",
        ".summary",
        ".panel",
        ".panel-warn",
        ".coverage",
        ".refresh-status",
        ".refresh-progress",
        ".refresh-text",
        ".refresh-cancel",
        ".coverage-strip",
        ".coverage-bar",
        ".coverage-legend",
        ".coverage-list",
        ".seg",
        ".seg-on",
        ".seg-off",
        ".seg-unknown",
        ".empty",
        ".tag",
        ".tag-new",
        ".changes",
        ".chart-note",
        ".field-check",
        ".notice",
        ".fix-failed",
        ".fix-none",
        ".fix-pr",
        ".checks-ready",
        ".checks-bad",
        ".checks-warn",
        ".checks-wait",
        ".fix-unknown",
        *[f".sev-{s}" for s in SEVERITIES],
    ],
)
def test_template_classes_are_styled(selector):
    pattern = r"(?:^|[\s,}])" + re.escape(selector) + r"(?![\w-])"
    assert re.search(pattern, CSS, flags=re.MULTILINE)


def test_charts_have_fixed_height_and_table_scrolls():
    assert re.search(r"\.chart-box\s*\{[^}]*height:\s*160px", CSS)
    assert re.search(r"\.table-wrap\s*\{[^}]*overflow-x:\s*auto", CSS)


def mix(fg: str, bg: str, pct: int) -> str:
    parts = (
        round(
            int(fg[i : i + 2], 16) * pct / 100
            + int(bg[i : i + 2], 16) * (100 - pct) / 100
        )
        for i in (1, 3, 5)
    )
    return "#" + "".join(f"{p:02x}" for p in parts)


def tint_pct(sev: str) -> int:
    pattern = rf"color-mix\(in srgb, var\(--sev-{sev}\) (\d+)%"
    found = {int(p) for p in re.findall(pattern, CSS)}
    assert len(found) == 1, f"expected one tint percentage for {sev}"
    return found.pop()


@pytest.mark.parametrize("scheme", [dark, light])
@pytest.mark.parametrize("sev", SEVERITIES)
def test_badge_text_on_own_tint(scheme, sev):
    t = scheme()
    for surface in ("--panel", "--bg"):
        tint = mix(t[f"--sev-{sev}"], t[surface], tint_pct(sev))
        # AA is 4.5; keep a small margin so a palette tweak cannot sit on the line.
        assert contrast(t[f"--sev-{sev}"], tint) >= 4.55, (sev, surface)


@pytest.mark.parametrize("scheme", [dark, light])
@pytest.mark.parametrize("sev", ["critical", "high"])
def test_tile_text_on_tint(scheme, sev):
    t = scheme()
    tint = mix(t[f"--sev-{sev}"], t["--panel"], tint_pct(sev))
    assert contrast(t["--text"], tint) >= 4.5  # tile-label colour
    assert contrast(t[f"--sev-{sev}"], tint) >= 4.5  # tile-value colour
    assert re.search(rf"\.tile-{sev}\s+\.tile-label\s*\{{[^}}]*var\(--text\)", CSS)


@pytest.mark.parametrize("scheme", [dark, light])
@pytest.mark.parametrize("token", ["--accent", "--sev-high", "--sev-unknown"])
def test_bar_cell_colours_nontext_contrast(scheme, token):
    t = scheme()
    assert contrast(t[token], t["--panel"]) >= 3.0


@pytest.mark.parametrize(
    ("cls", "token"),
    [
        ("seg-on", "--accent"),
        ("seg-off", "--sev-high"),
        ("seg-unknown", "--sev-unknown"),
    ],
)
def test_bar_cell_classes_use_expected_tokens(cls, token):
    assert re.search(rf"\.{cls}\s*\{{[^}}]*var\({token}\)", CSS)


def test_coverage_panel_has_its_own_rule():
    assert re.search(r"^\.coverage\s*\{", CSS, flags=re.MULTILINE)


def _rule(selector_block: str) -> str:
    match = re.search(rf"{re.escape(selector_block)}\s*\{{([^}}]*)\}}", CSS)
    assert match is not None, selector_block
    return match.group(1)


def test_chart_grid_has_no_orphan_row_at_any_width() -> None:
    # auto-fit made 4 cards wrap 3+1 (two empty cells) at mid widths; explicit
    # column counts give 4, 2x2, or 1 so rows are always full.
    base = _rule(".chart-grid")
    assert "auto-fit" not in base
    assert "repeat(4, minmax(0, 1fr))" in base
    two = re.search(
        r"@media \(max-width: 62rem\)\s*\{\s*\.chart-grid\s*\{([^}]*)\}", CSS
    )
    one = re.search(
        r"@media \(max-width: 36rem\)\s*\{\s*\.chart-grid\s*\{([^}]*)\}", CSS
    )
    assert two is not None
    assert "repeat(2, minmax(0, 1fr))" in two.group(1)
    assert one is not None
    assert "1fr" in one.group(1)
    assert "repeat" not in one.group(1)
    # Later queries must win: 36rem comes after 62rem in the file.
    assert CSS.index("max-width: 36rem") > CSS.index("max-width: 62rem")


@pytest.mark.parametrize("selector", [".refresh-status", ".refresh-cancel"])
def test_hidden_refresh_controls_keep_their_space(selector):
    """Showing or hiding them must not move the page below the header."""
    rules = re.findall(re.escape(f"{selector}[hidden]") + r"\s*\{([^}]*)\}", CSS)
    assert len(rules) == 1
    assert "visibility: hidden" in rules[0]
    assert "display" not in rules[0]
    # Without its own `display`, the browser's `[hidden] { display: none }` wins.
    base = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", CSS)
    assert base
    assert re.search(r"display: (?!none)", base.group(1))


def test_narrow_header_reserves_two_lines_for_the_refresh_text():
    """On a phone the text wraps; one line of reserved space is not enough."""
    rule = re.search(
        r"@media \(max-width: 36rem\) \{\s*\.site-header \.refresh-status \{([^}]*)\}",
        CSS,
    )
    assert rule
    assert "min-height: 2.75rem" in rule[1]


def test_table_box_contains_its_hidden_labels() -> None:
    # Absolutely placed labels in off-screen columns would widen the whole page.
    assert "position: relative" in _rule(".table-wrap")


def test_severity_column_is_centered() -> None:
    rule = re.search(r"\.table \.severity \{([^}]*)\}", CSS)
    assert rule
    assert "text-align: center" in rule.group(1)


def test_long_package_names_wrap_instead_of_widening_the_table() -> None:
    rule = _rule(".pkg-text")
    assert "width: max-content" in rule
    assert "max-width:" in rule
    assert "white-space: normal" in rule
    assert "overflow-wrap: anywhere" in rule
    cells = re.findall(r'<td class="pkg">(.*)</td>', TEMPLATE)
    assert len(cells) == 3
    for cell in cells:
        assert cell.startswith('<span class="pkg-text">')
