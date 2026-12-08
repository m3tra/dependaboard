"""Repo configuration invariants that are easy to break silently."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEPENDABOT = ROOT / ".github" / "dependabot.yml"

# Dependabot ecosystem -> files it updates, so an entry without them is a no-op.
MANIFESTS = {
    "uv": ["pyproject.toml", "uv.lock"],
    "pre-commit": [".pre-commit-config.yaml"],
    "github-actions": [".github/workflows/*.yml", ".github/workflows/*.yaml"],
}


def _ecosystems() -> list[str]:
    text = DEPENDABOT.read_text(encoding="utf-8")
    return re.findall(r'package-ecosystem:\s*"?([\w-]+)"?', text)


def _exists(pattern: str) -> bool:
    return any(ROOT.glob(pattern))


def test_dependabot_watches_python_deps_and_pre_commit_hooks():
    assert {"uv", "pre-commit"} <= set(_ecosystems())


def test_dependabot_ecosystems_are_unique():
    found = _ecosystems()
    assert len(found) == len(set(found))


@pytest.mark.parametrize("ecosystem", _ecosystems())
def test_every_dependabot_ecosystem_has_something_to_update(ecosystem):
    assert ecosystem in MANIFESTS, f"add {ecosystem!r} to MANIFESTS"
    assert any(_exists(pattern) for pattern in MANIFESTS[ecosystem])
