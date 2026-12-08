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
