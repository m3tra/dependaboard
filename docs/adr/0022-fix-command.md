# 0022. Copyable fix command

## Status
Accepted.

## Context
Many alerts have a fixed version but no Dependabot pull request, mostly transitive npm packages. The user had to work out the update command.

## Decision
- `fix_command.py` (pure) builds one command per alert, chosen by the manifest's file name. A "Copy fix" button copies it; the app never runs it.
  - `package-lock.json`, direct: `npm install "pkg@version"`. Otherwise `npm update "pkg"`, because `npm install` would add a transitive package to `package.json`.
  - `uv.lock`: `uv lock --upgrade-package "pkg"`.
- Commands run in the repository root; a manifest in a subfolder adds `--prefix` or `--directory`, which works in every shell, unlike `cd x && ...`.
- No button when there is no patched version, when a pull request is open (merge it instead), or for other manifests. Each command was tried with the real tool before it was added; do the same for new ones.
- Names, versions and paths are untrusted and end up in a terminal. Each must match a strict ASCII pattern, may not start with `-`, and is quoted (PowerShell reads a bare `@scope` as an operator). Anything else gets no button.

## Consequences
- `npm update` and `uv lock` respect the version ranges of the packages in between. If those exclude the patched version, the command runs but the alert stays, and the parent package needs an update.
- In an npm workspace, a direct dependency of a member would be added to the root; the alert does not say which member uses it.
