# 0023. Fix commands for every Dependabot ecosystem

## Status
Accepted. Extends [0022](0022-fix-command.md), whose safety rules still apply.

## Context
"Copy fix" covered only npm and uv lock files. Dependabot raises alerts for twelve ecosystems.

## Decision
- Each manifest has one small function in `fix_command.py`. Commands run in the repository root; subfolders use the tool's own option, or `cd "folder"; command` where it has none (bash and PowerShell, not cmd.exe).
- Each command was tried with real packages, for a direct and a transitive one where the tool tells them apart:

| Manifest | Command | Limits found |
| --- | --- | --- |
| `package-lock.json` | `npm install` / `npm update` | |
| `yarn.lock` | `yarn add` (direct) / `yarn up -R` | `up -R` needs Yarn 2 or later; Yarn 1 cannot update a transitive package |
| `pnpm-lock.yaml` | `pnpm update` | |
| `deno.lock` | `deno update` | Does nothing for a transitive package; GitHub does not label Deno packages, so the tooltip says so |
| `bun.lock` | `bun add` (direct) / `bun update` | GitHub does not read `bun.lock` itself (checked 2026-12-28), so this needs a submitted dependency graph |
| `uv.lock` | `uv lock --upgrade-package` | |
| `poetry.lock` | `poetry update` | |
| `Pipfile.lock` | `pipenv upgrade --lock-only` | Without `--lock-only`, a transitive package is added to the `Pipfile`; dev packages need `--dev` |
| `*requirements*.txt`, `requirements/*.txt` | `uvx pur --only` | Goes to the latest version, keeps old hashes, leaves version ranges alone |
| `Cargo.lock` | `cargo update --precise` | Stops with a list of choices when two versions are locked |
| `go.mod` | `go get pkg@vX` | Subfolders need Go 1.20 |
| `composer.lock` | `composer update` | |
| `Gemfile.lock` | `bundle update --conservative` | |
| `*.csproj`, `*.fsproj`, `*.vbproj` | `dotnet add package` | Not for transitive packages: it would add them |
| `pom.xml` | `mvn versions:use-dep-version` | Not for transitive packages: it does nothing |
| `pubspec.lock` | `dart pub upgrade` | |
| `Package.resolved` | `swift package update` | Takes the short package name; a full URL silently does nothing |
| `mix.lock` | `mix deps.update` | |

- Where there is no command (Gradle, GitHub Actions, a transitive Maven package, a manifest without a lock file) a "Copy version" button copies the package and its fixed version, such as `actions/checkout@v4.2.2`.
- Requirements files get both buttons, because `pur` can jump to a new major version. `pip freeze` was rejected: it writes out the whole environment, losing comments, ranges and markers.
- Limits the user should know before running a command are in the button's tooltip (`fix_note`).

## Consequences
- Tools change: when a command stops working, try the new form with the real tool before changing it.
- Copied GitHub Actions versions assume tags start with `v`, which most do.
- After a `cd` command the shell stays in the subfolder; run the next one from the root again.
