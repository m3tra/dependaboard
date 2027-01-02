# 0030. Fix commands run in the manifest's folder

## Status
Accepted. Replaces the rule in [0022](0022-fix-command.md) and [0023](0023-fix-commands-for-every-ecosystem.md) that commands run in the repository root.

## Context
For a manifest in a subfolder each command carried the tool's own folder option (`--prefix`, `--cwd`, `--directory`, `-C` and so on) or a `cd`. That made commands long, twice as much for an npm override, which is two commands.

## Decision
- Every command is written for the folder of its manifest, without a folder option or `cd`.
- "Run in `folder/`" stands before the command, on the line of the next step to save height, always visible and not only on hover. Nothing is shown for the repository root.
- The MCP tools return the folder as `fix_folder` (`.` for the root).
- A package row has a shared command only when its alerts are in the same folder.

## Consequences
- Commands are shorter and the same for every folder, but the user has to go to the folder first.
