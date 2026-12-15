# 0017. Last snapshot saved on disk

## Status
Accepted. Amends [0001](0001-local-web-app-read-only.md) (nothing was persisted).

## Context
Every start of the dashboard, and every agent session, fetched all repos again even if that had just been done.

## Decision
- After each successful fetch the snapshot is written to `~/.cache/dependaboard/snapshot.json`, the same path on every OS, replaced atomically.
- It is read when memory is empty or expired, before fetching. The 5-minute expiry and the one-minute limit of [0016](0016-cache-expiry-and-refresh-limit.md) count from its `fetched_at`. Older data is shown while a new fetch runs.
- The file carries a SHA-256 key of the format number, the fork and archive flags and the token. Another token or other flags never see it. The token itself is not stored.
- Contents are validated on load, links included. A missing, damaged or unwritable file never stops the app; it fetches instead.
- Only the latest snapshot is kept. This is a cache, not history.

## Consequences
- Alert data, including private repo names and their open vulnerabilities, is on disk in plain text. The file is owner-only on POSIX; on Windows it relies on the profile folder's permissions.
- The dashboard and agent sessions started with the same token and flags reuse each other's data. Runs with different flags overwrite each other's file and fetch more often.
- The one-minute limit is per process once running: two running processes can each refresh within the same minute.
