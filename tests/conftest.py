import logging

import pytest

UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
QUIET_LOGGERS = ("httpx", "httpcore")


@pytest.fixture(autouse=True)
def restore_logging(monkeypatch):
    root = logging.getLogger()
    levels = {
        name: logging.getLogger(name).level
        for name in ("", *UVICORN_LOGGERS, *QUIET_LOGGERS)
    }
    monkeypatch.setattr(root, "handlers", list(root.handlers))
    for name in UVICORN_LOGGERS:
        lg = logging.getLogger(name)
        monkeypatch.setattr(lg, "handlers", list(lg.handlers))
        monkeypatch.setattr(lg, "propagate", lg.propagate)
    yield
    # setLevel (not raw attribute) so the isEnabledFor cache is cleared.
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)


def alert_json(**overrides: object) -> dict:
    data: dict = {
        "number": 1,
        "state": "open",
        "created_at": "2026-11-01T00:00:00Z",
        "html_url": "https://github.com/me/app/security/dependabot/1",
        "dependency": {
            "package": {"name": "requests", "ecosystem": "pip"},
            "manifest_path": "requirements.txt",
        },
        "security_advisory": {
            "ghsa_id": "GHSA-xxxx-yyyy-zzzz",
            "summary": "Bad thing",
            "severity": "high",
        },
        "security_vulnerability": {"first_patched_version": {"identifier": "2.32.0"}},
    }
    data.update(overrides)
    return data


def repo_json(owner: str = "me", name: str = "app", **overrides: object) -> dict:
    data: dict = {
        "name": name,
        "owner": {"login": owner},
        "fork": False,
        "archived": False,
    }
    data.update(overrides)
    return data


GRAPHQL_URL = "https://api.github.com/graphql"


def gql_node(number: object, title: str | None = None, *, error: object = None) -> dict:
    """One `vulnerabilityAlerts` node; `title` set means a failed Dependabot update."""
    if title is not None:
        error = {"title": title, "errorType": "x", "body": "SECRET-BODY"}
    return {"number": number, "dependabotUpdate": {"error": error} if error else None}


def graphql_page(
    nodes: list, has_next: bool = False, cursor: str | None = None
) -> dict:
    return {
        "data": {
            "repository": {
                "vulnerabilityAlerts": {
                    "pageInfo": {"hasNextPage": has_next, "endCursor": cursor},
                    "nodes": nodes,
                }
            }
        }
    }
