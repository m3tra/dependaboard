# Security model

Full control-to-OWASP mapping: [ADR 0002](../adr/0002-security-posture.md).

## Assets
- The GitHub token (read access to alert data).
- The saved sign-in (`~/.config/dependaboard/login.json`): an access token and a renewal key in plain text, owner-only on POSIX ([ADR 0026](../adr/0026-sign-in-with-github.md)). With them, someone can read what the GitHub App may read, which includes code in the chosen repositories, until the user revokes it.
- The saved snapshot (`~/.cache/dependaboard/snapshot.json`): private repo names and their open vulnerabilities in plain text, owner-only on POSIX. It holds a hash of the token or of the account ID, never the token. `seen.json` beside it holds private repo names and alert numbers, with the same permissions. So does `sbom.json`: private repo names and the packages they use.
- The user's local session: other sites must not drive the app.

## Trust boundaries
- **GitHub JSON**: untrusted. Parsed tolerantly; malformed alerts are skipped. Links are only rendered under `https://github.com/`.
- **Browser requests**: untrusted. Host header checked (DNS rebinding), query params allow-listed, `POST` routes (`/refresh`, `/refresh/start`, `/refresh/cancel`, `/seen`, `/login/start`, `/login/cancel`, `/login/sign-out`) need same origin.
- **GitHub's login answers**: untrusted. The code shown must match a strict pattern, the link to github.com is fixed, and nothing of an answer is logged.
- **Pagination URLs**: untrusted. Followed only to `https://api.github.com` (SSRF guard).
- **Agent (MCP)**: gets GitHub text, which an advisory author can write. Hidden characters are removed, length is bounded and the server instructions declare it untrusted. Advisory summaries are left out unless asked for. Fix commands are built only from text matching strict patterns, are never run here, and the instructions tell the agent to ask the user before running one. Even so, prompt injection cannot be ruled out. The tools here can only read; what else the agent may do is up to its own setup.
- **Local user**: trusted. Anyone with local shell access can read the token anyway.

## Key controls
- 127.0.0.1 bind; allowed hosts `127.0.0.1` and `localhost`.
- CSP `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`, plus `nosniff`, no-referrer, no-store.
- Token redaction in logs; query strings never logged; generic error pages.
- Read-only GitHub client: REST GET and one fixed GraphQL query. The only other POSTs are the two login calls to fixed addresses on github.com, without a client secret.
- The page never gets a token, a renewal key or the device code, only the code the user types on GitHub.

## Out of scope
Remote hosting, multi-user access, protection from a malicious local process, and redaction of encoded token forms.

## Spot checks (server running)

```bash
curl -s -o /dev/null -w "%{http_code}\n" -H "Host: evil.com" http://127.0.0.1:8000/                         # 400
curl -s -o /dev/null -w "%{http_code}\n" -X POST -H "Origin: http://evil.com" http://127.0.0.1:8000/refresh  # 403
curl -sI http://127.0.0.1:8000/ | grep -i content-security-policy
```
