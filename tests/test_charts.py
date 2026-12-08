import hashlib
import re
from pathlib import Path

STATIC = Path(__file__).parent.parent / "src" / "dependaboard" / "static"
CHARTJS = STATIC / "vendor" / "chart.umd.min.js"
CHARTJS_SHA256 = "aa7281a46b2bee72d57d87f710ff7d4e085b6c44681b0eb79556dd2513c96ea8"
DANGEROUS_SINKS = ("eval(", "innerHTML", "new Function", "document.write")


def test_vendored_chartjs_hash_pinned() -> None:
    assert hashlib.sha256(CHARTJS.read_bytes()).hexdigest() == CHARTJS_SHA256


def test_vendored_version_is_4x() -> None:
    version_file = STATIC / "vendor" / "CHARTJS_VERSION"
    lines = version_file.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("4.")
    assert lines[1].startswith("sha512-")
    assert f"Chart.js v{lines[0]}" in CHARTJS.read_text(encoding="utf-8")[:200]


def test_charts_js_has_no_dangerous_sinks() -> None:
    source = (STATIC / "charts.js").read_text(encoding="utf-8")
    for sink in DANGEROUS_SINKS:
        assert sink not in source, sink
    assert "var " not in source
    assert not re.search(r"(?<![=!<>])==(?!=)|!=(?!=)", source)


def _code(path: str) -> str:
    """Source with // and /* */ comments removed, so mentions do not count."""
    source = (STATIC / path).read_text(encoding="utf-8")
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", source)


def test_charts_js_reads_theme_tokens() -> None:
    source = _code("charts.js")
    assert re.search(
        r"getComputedStyle\(document\.documentElement\)\s*\.getPropertyValue\(",
        source,
    )
    for sev in ("critical", "high", "medium", "low", "unknown"):
        assert re.search(rf'\b{sev}:\s*"--sev-{sev}"', source), sev
    for name in ("--text", "--muted", "--border", "--accent"):
        assert f'token("{name}")' in source, name


def test_charts_js_has_no_hardcoded_colors() -> None:
    source = (STATIC / "charts.js").read_text(encoding="utf-8")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", source)
    assert "rgb(" not in source
    assert not re.search(r"\b(rgba?|hsla?)\(", source)


def test_refresh_js_has_no_dangerous_sinks() -> None:
    source = (STATIC / "refresh.js").read_text(encoding="utf-8")
    for sink in DANGEROUS_SINKS:
        assert sink not in source, sink
    assert "var " not in source
    assert not re.search(r"(?<![=!<>])==(?!=)|!=(?!=)", source)


def test_refresh_js_uses_textcontent_and_expected_endpoints() -> None:
    source = (STATIC / "refresh.js").read_text(encoding="utf-8")
    assert "textContent" in source
    assert "/refresh/start" in source
    assert "/refresh/status" in source
    assert "location.reload" in source
