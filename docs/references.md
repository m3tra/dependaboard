# References

Official sources only.

## GitHub
- [Dependabot alerts REST API](https://docs.github.com/en/rest/dependabot/alerts): the alerts endpoint, fields and error codes.
- [List repositories for the authenticated user](https://docs.github.com/en/rest/repos/repos#list-repositories-for-the-authenticated-user): `/user/repos` and its `affiliation` filter.
- [Using pagination in the REST API](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api): `Link: rel=next` handling.
- [Rate limits for the REST API](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api): primary and secondary limits.
- [Permissions required for fine-grained PATs](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens): which permission each endpoint needs.
- [Device flow](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app#using-the-device-flow-to-generate-a-user-access-token): the sign-in with a code.
- [Refreshing user access tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/refreshing-user-access-tokens): lifetimes, and why renewing needs no client secret.
- [Installations a user can access](https://docs.github.com/en/rest/apps/installations): `/user/installations` and their repositories.

## Security
- [OWASP Top 10:2021](https://owasp.org/Top10/2021/): category names (A01, A03, A05, A09, A10) used in ADR 0002.

## Libraries
- [Chart.js docs](https://www.chartjs.org/docs/latest/): chart config and the vendored 4.x API.
- [FastAPI](https://fastapi.tiangolo.com/): the web framework.
- [Starlette middleware](https://starlette.dev/middleware/): includes `TrustedHostMiddleware`.
- [httpx](https://www.python-httpx.org/): the async HTTP client.
- [respx](https://lundberg.github.io/respx/): httpx mocking used in tests.
- [uv](https://docs.astral.sh/uv/): package and environment management.

## Quality
- [SonarQube Python rules](https://rules.sonarsource.com/python/): the rule families behind the quality checklist.
- [Ruff rules](https://docs.astral.sh/ruff/rules/): the rule sets enabled in `pyproject.toml`.
- [WCAG 2.2 quick reference](https://www.w3.org/WAI/WCAG22/quickref/): accessibility checks (contrast, labels).
