# 0029. Detect npm packages that another package holds back

## Status
Accepted. Extends [0022](0022-fix-command.md) and [0023](0023-fix-commands-for-every-ecosystem.md).

## Context
For a transitive package the app suggested `npm update "pkg"`. When another package requires an older version (`@hey-api/json-schema-ref-parser` 1.4.4 requires exactly `js-yaml` 4.2.0), npm prints "up to date" and changes nothing, so the advice was wrong and nothing said so.

## Decision
- For npm alerts with a fix and no open pull request, read the `package-lock.json` they name, from GitHub. This needs no new permission: Contents was already used for the SBOMs and `dependabot.yml`. The sign-in page names the new use. The file is not saved, only who holds the package back.
- `npm_lock.py` (pure) finds the copies at the alert's installed version, the packages that load them, and whether each range rules out every version from the fix up. A range it does not understand never counts as holding back.
- Held back: `npm pkg set "overrides[pkg@installed]=^fixed"; npm install`. The version in the key leaves other major versions alone.
- No command when the project also depends on the package itself: npm then keeps the old copy despite the override. The row explains what to do by hand.
- Best effort: without the file the old command stays, with a note that it may change nothing. Lock files of other tools that stay inside version ranges get the same note.

Tried with npm 12.2, in bash and PowerShell: an override under the package that requires the old version (`overrides[parent][pkg]`) leaves the old copy in the lock file, also after `npm update` and `npm dedupe`.

## Rejected
- Asking the npm registry whether a newer parent package helps: it would send the names of a private project's packages to a third party.
- `npm audit fix --force`: it can downgrade packages.

## Consequences
- An override forces a version its user was not tested with; the note says to test, and when to remove it.
- One more request per lock file with such alerts.
- When the project itself asks for the old copy, the check says nothing and the command stays as before.
