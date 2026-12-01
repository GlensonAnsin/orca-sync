# OpenCode session sync: investigation notes

Date: 2026-12-01. Machine: Windows 11, OpenCode v2.1.4 (npm `opencode`). Method: structure
and behaviour only; no conversation content was recorded. The real `opencode.db` was never
opened for writing (checked: size and mtime identical before and after every experiment).
Experiments that write ran with `--standalone` and `XDG_DATA_HOME`/`XDG_CONFIG_HOME`/
`XDG_STATE_HOME`/`XDG_CACHE_HOME` pointing at a throwaway folder (without `--standalone` the
CLI talks to the background service, which uses the real database whatever the environment is).

## CLI contract
- `opencode session list [--format json] [-n N]`: top-level sessions of the **current
  project** (the working directory), newest first.
- `opencode session export [--sanitize] [<session-id>]`: JSON to stdout. `--sanitize`
  redacts sensitive transcript/file data.
- `opencode session import [--directory DIR] <file-or-URL>`: imports a session JSON.
- `opencode session delete <id>`: deletes a session **and its child sessions** (never use
  from a sync tool).

## Where sessions live
`~/.local/share/opencode/opencode.db` (SQLite + WAL). Sessions are rows (`session_v2`,
`session_message`, ...) in the same database as credential tables. Sync must never copy or
open this file; only the CLI export/import above is acceptable.

## Export JSON shape (key names only)
```
{ "info": { id, projectID, agent, model{id,providerID,variant}, cost,
            tokens{input,output,reasoning,cache{read,write}}, outcome,
            time{created,updated,idle,viewed}, location{directory} },
  "messages": [ { id ("msg_" + 26 chars), time{created}, text, files[], agents[], type,
                  content[] ... } ] }
```
- The session id occurs exactly once, at `$.info.id`.
- The working directory is `$.info.location.directory` (stored with forward slashes
  on Windows, e.g. `C:/laragon/...`). Absolute paths also appear inside message content
  (tool inputs such as `command`, `path`, `code`); those cannot be rewritten safely.
- One 126-message session exported to ~690 KB of JSON.
- The export contains no parent/child link, so a child session loses its parent reference.

## Import behaviour (tested in an isolated database)
| Case | Result |
|---|---|
| Import a new session | Works; **id preserved**. |
| Import the same id again | Prints `Session already exists`; **no change** (cannot be used to update). |
| New `info.id` only, original already in the DB | **Fails** (`Internal Server Error`, `insert into session_message` constraint): message ids are unique database-wide. |
| New `info.id` only, original not in the DB | Works. |
| New `info.id` **and** new message ids (rewrite one character of each `msg_` id, injective) | Works; both sessions listed. |
| `--directory DIR` with a new id | Works; the session is listed under `DIR`. |
| `--directory DIR` with an id that already exists | No effect (session already exists). |
Any session-id string was accepted (it did not have to match OpenCode's own id shape).

## Service interaction
Export worked against the user's real running setup (default, service-backed mode) and in
`--standalone` mode. Import was only tested with `--standalone` in the isolated environment,
not against the live service.

## Recommendation: GO, limited to create-only
An `OpenCodeSessions` adapter is feasible **without ever touching the database**, but with
different semantics from Claude/Codex because an existing session cannot be updated:
1. **New sessions** (an id the target device does not have): export on the source, translate
   `info.location.directory` (or pass `--directory`), write the JSON through the Syncthing
   exchange folder, `opencode session import --directory <local project dir>` on the target.
2. **Sessions that changed after their first sync**: not propagated by import. Options, in
   order of safety: (a) ignore (default); (b) opt-in fork: new session id **and** rewritten
   message ids, imported as a separate session each time the source changes (clutters the
   session list); never `session delete`.
3. Project matching: the session's `projectID` is a hash, and the directory maps to the
   registered project id exactly like Claude/Codex.
4. Risks to test before building: import against the live background service (not just
   `--standalone`); loss of child/parent links; very large sessions; whether OpenCode
   running in a project concurrently locks the database for export.
Effort estimate: about 3 tasks (adapter with JSON-document semantics, create-only import,
tests with a fake `opencode` command), plus a manual cross-device check.
