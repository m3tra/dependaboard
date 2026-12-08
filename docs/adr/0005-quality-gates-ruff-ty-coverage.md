# 0005. Quality gates: ruff, ty, coverage

## Status
Accepted

## Context
The user wants SonarQube-grade quality without running SonarQube, and tests that mean something rather than chase coverage.

## Decision
- **ruff** with rule sets chosen to mirror Sonar families: `S` (security), `B`/`BLE`/`TRY`/`ASYNC`/`DTZ` (reliability), `C90` (complexity, max 10), `PL` (max 6 args), `ARG`, `ERA`, `RET`, `SIM`, `PIE`, `RUF`, `PT`, `PTH`, `UP`, `G`, `T20`, plus `E`, `F`, `I`.
- **ty** type checking.
- **pytest-cov** with branch coverage and `fail_under = 80` (about 98% actual).
- **pre-commit** runs ruff check (with fix), ruff format and ty on every commit.
- A human/agent [quality checklist](../quality-checklist.md) covers what tools cannot (accessibility, design, "does this test assert something").

## Consequences
- Noqa comments need a reason on the same line.
- Per-file ignores apply to tests only (asserts, magic numbers).
- Coverage is a floor, not a goal; reviewers check assertions.
