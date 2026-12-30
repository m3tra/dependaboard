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
    "--on-sev",
    "--pr-open",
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
        ("--on-sev", "--accent"),
        ("--pr-open", "--bg"),
        ("--pr-open", "--panel"),
        *[(f"--sev-{s}", "--panel") for s in SEVERITIES],
        *[("--on-sev", f"--sev-{s}") for s in SEVERITIES],
    ],
)
def test_aa_contrast(scheme, fg, bg):
    t = scheme()
    assert contrast(t[fg], t[bg]) >= 4.5


@pytest.mark.parametrize("scheme", [dark, light])
def test_high_and_medium_differ_in_brightness(scheme):
    # Their hues are neighbours, so hue alone does not tell them apart.
    t = scheme()
    assert contrast(t["--sev-high"], t["--sev-medium"]) >= 1.5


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


def css_classes() -> set[str]:
    without_comments = re.sub(r"/\*.*?\*/", "", CSS, flags=re.DOTALL)
    return set(re.findall(r"\.([a-z][\w-]*)", without_comments))


# Class names the templates complete with a severity or a number.
BUILT = ("share-", "fill-")


def test_every_styled_class_is_used():
    """Old rules must not stay behind when the markup changes."""
    app = Path(dependaboard.__file__).parent
    sources = [*(app / "templates").iterdir(), *(app / "static").glob("*.js")]
    text = "".join(f.read_text("utf-8") for f in [*sources, app / "view.py"])
    words = set(re.findall(r"[\w-]+", text))
    unused = {name for name in css_classes() - words if not name.startswith(BUILT)}
    assert unused == set()
    assert all(prefix in text for prefix in BUILT)


def test_charts_have_fixed_height_and_table_scrolls():
    assert re.search(r"\.chart-box\s*\{[^}]*height:\s*9rem", CSS)
    phone = CSS[CSS.index("@container (max-width: 574px)") :]
    assert re.search(r"\.box\s*\{\s*overflow-x: auto", phone)


def mix(fg: str, bg: str, pct: int) -> str:
    parts = (
        round(
            int(fg[i : i + 2], 16) * pct / 100
            + int(bg[i : i + 2], 16) * (100 - pct) / 100
        )
        for i in (1, 3, 5)
    )
    return "#" + "".join(f"{p:02x}" for p in parts)


@pytest.mark.parametrize("scheme", [dark, light])
def test_selected_repository_text_on_its_tint(scheme):
    t = scheme()
    assert "var(--accent) 16%" in _rule(".repo-bar[aria-current]")
    assert contrast(t["--text"], mix(t["--accent"], t["--panel"], 16)) >= 4.5


def test_cards_never_pull_each_other_apart() -> None:
    # A long table must give its extra height to an empty last row.
    assert "repeat(4, auto) 1fr" in _rule("#live")
    assert "span 4" in _rule(".work")


def test_severity_badges_share_one_style() -> None:
    # The colour comes from the same fill classes as the severity bar.
    assert 'class="badge fill-{{ a.severity.value }}"' in TEMPLATE
    assert "color: var(--on-sev)" in _rule(".badge")
    assert not re.search(r"\.sev-", CSS)


def test_package_name_lines_up_with_the_other_cells() -> None:
    assert "line-height: 24px" in _rule(".list summary .name")


def _rule(selector_block: str) -> str:
    match = re.search(rf"{re.escape(selector_block)}\s*\{{([^}}]*)\}}", CSS)
    assert match is not None, selector_block
    return match.group(1)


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
    assert "position: relative" in _rule(".box")


def test_long_names_do_not_widen_the_filter_lists() -> None:
    rule = _rule(".filters select")
    assert "max-width: min(16rem, 100%)" in rule


def test_severity_never_breaks_inside_a_word() -> None:
    assert "white-space: nowrap" in _rule(".c-sev")


def test_stuck_headings_never_cover_the_focus() -> None:
    assert "position: sticky" in _rule(".list th")
    # `hidden` or `auto` would make the box a scroller and unstick the headings.
    assert "overflow: clip" in _rule(".box")
    assert "scroll-padding-top" in _rule("html")
