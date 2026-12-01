# orca-sync — Multi-Agent Support Design

Status: draft for review. Extends the config-sync design (2026-11-28) and the
session-sync design (2026-12-01). Scope chosen with the user: **agent registry (config
for any agent) + full Codex session sync**. Claude behaviour must not change.

## Goal

The same "install on a new device and continue" experience for the other AI agents the user
runs, not only Claude: instructions, skills, settings and (where verified) sessions follow
the user across devices.

## Findings (this machine, structure only; no conversation content read)

| Agent | Found | Notes |
|---|---|---|
| Claude Code | `~/.claude` | already supported |
| Codex CLI | `~/.codex` (840 MB) | `config.toml`, `skills/`, `session_index.jsonl`, `sessions/YYYY/MM/DD/rollout-<time>-<id>.jsonl` (53 files, 257 MB, max 23 MB), SQLite state (`state_5.sqlite`, `logs_2.sqlite`), `auth.json` (credential), sandbox/cache/tmp dirs |
| OpenCode | config `~/.config/opencode` (62 MB, mostly `node_modules`); data `~/.local/share/opencode` (`opencode.db` SQLite + WAL, `log/`), state `~/.local/state/opencode` (`prompt-history.jsonl`, `model.json`, ...) | CLI on PATH. Sessions are **rows in `opencode.db`** (`session`, `session_v2`, `session_message`, ...), in the same database as credential tables (`account`, `credential`, `session_share.secret`); schema is mid-migration (50 migrations, both `session` and `session_v2`). The CLI offers `opencode session export` (JSON) and `opencode session import` (file or URL) |
| Antigravity (shown as `~/.gemini`) | IDE data and a browser profile | no CLI session format; **out of scope** |
| Cursor, Aider, Copilot CLI, Amp, Goose, others | not present | covered only through the registry (user-added entries), unverified |

Codex session file: append-only JSONL; first line `session_meta` with `payload.session_id`,
`payload.id`, `payload.cwd`; later lines (`turn_context`, etc.) may repeat `cwd`. The
working directory lives **inside** the file, not in a project folder name. Codex also keeps
a `threads` table in `state_5.sqlite` (`id`, `rollout_path`, `cwd`, `title`, ...) and
`session_index.jsonl` (`id`, `thread_name`, `updated_at`). `config.toml` holds per-project
trust tables keyed by absolute path (`[projects.'c:\laragon\www\...']`).

## Architecture

### 1. Agent registry (config sync for any agent)
An `AgentSpec` describes one agent: `id`, `home` (e.g. `~/.codex`), `allow` globs, `deny`
globs, and optional per-file `transforms`. Built-in specs: `claude` (existing rules,
unchanged), `codex`, `opencode`. A user file `~/.orca-sync/agents.json` can add or
override entries, so an unlisted agent needs a few lines, not code. Deny rules always win
and a global deny list is applied to every agent: `auth*`, `*token*`, `*secret*`,
`*credential*`, `*.key`, `*.pem`, `*.sqlite*`, `logs*`, `cache/`, `tmp/`, `.tmp/`,
`node_modules/`, `sessions/`, `archived_sessions/` (sessions are handled by Layer 3, never
by the file mirror).

Repo layout stays backward compatible: Claude keys remain `files/<rel>` and
`memory/<project-id>/...`; every other agent uses `agents/<agent-id>/<rel>`. The existing
three-way merge, conflict policy and secret scan are reused unchanged.

Built-in specs (verified names only):
- `codex`: allow `skills/**` (excluding `.system`), `AGENTS.md`, `prompts/**`, `config.toml`
  (with the `projects-table` transform below).
- `opencode`: allow `opencode.jsonc`, `tui.json`, `cli.json`, `package.json`, `plugins/**`.
  (Sessions and other files are unknown, so nothing else is synced.)

**`projects-table` transform** (Codex `config.toml`): on push, drop `[projects.'<path>']`
tables (machine-specific absolute paths); on pull, merge incoming non-project text with the
local file's own project tables. Line-based section splitting, stdlib only; if a file cannot
be parsed into sections it is not synced (reported).

### 2. Session adapters (Layer 3 generalised)
A `SessionAdapter` provides, per agent: discovery of session files, mapping a session to a
project id, normalise/localise of working-directory fields, session-id rewriting for forks,
and where to write an imported session locally. Existing export/import/fork/state logic
becomes agent-neutral and is driven by the adapter. Exchange layout becomes
`exchange/<device>/<agent>/<project-id>/<relative path>`; nothing has been exported yet, so
no migration is needed.

- `ClaudeSessions`: the current behaviour, moved behind the interface (all existing tests
  must stay green).
- `CodexSessions`: files under `sessions/**/rollout-*.jsonl` (not `archived_sessions`).
  Project = the registered project whose root is a prefix of the file's first
  `session_meta` `cwd` (read the first line only); no match → skipped and reported. The
  relative path under `sessions/` is preserved. All `"cwd"` values are rewritten with the
  existing path-rewrite function. Fork = new UUID replacing the session id in every line
  **and** in the file name. Same append-only / extend / fork-on-divergence / 30-second
  quiet rules as Claude.

### 3. Codex visibility after import (risk, v1 behaviour)
Codex lists threads from `state_5.sqlite`. v1 **does not write to Codex's SQLite** (schema
is versioned and the file is live). Imported rollouts are written to `sessions/`; whether
Codex's own scan (`backfill_state`) lists them must be verified on a real second device.
If it does not, a follow-up adds an opt-in step that appends to `session_index.jsonl` and,
only when Codex is not running, inserts `threads` rows via SQLite's own API.

### 4. OpenCode sessions (investigation first, adapter gated on its result)
`opencode.db` is never copied or opened for writing (credential tables live in it). The only
supported route is OpenCode's own `session export` / `session import`. This round delivers
an **investigation task**, not an adapter: using a throwaway session, record (a) the exported
JSON shape and where the working directory / project is stored, (b) how `session import`
treats an id that already exists (replace, duplicate or fail) and whether it keeps the
original id, (c) whether export works while OpenCode's background service is running. The
result is written to `docs/superpowers/notes/opencode-sessions.md`. An adapter is built only
if import is non-destructive and id-preserving or id-rewritable; its unit would be a whole
JSON document (replace-or-fork), not an append-only log. Config for OpenCode is synced
through the registry as above.

## Safety
- Credentials, SQLite files, logs, caches and sandbox folders are denied for every agent by
  the global list; a registry entry cannot allow them.
- Config files still pass the secret scan before any push; sessions travel only through
  the Syncthing exchange folder (no cloud).
- Unverified agents are config-only by design; they need an explicit registry entry.
- Dry-run everywhere; import never deletes or truncates local files.

## Components
| Unit | Purpose |
|---|---|
| `agents/spec.py` | `AgentSpec`, glob matching, global deny list, loading `agents.json` |
| `agents/builtin.py` | `claude`, `codex`, `opencode` specs |
| `agents/transforms.py` | `projects-table` TOML section transform |
| `engine.py` (modified) | iterate all agents' specs; keys `files/`, `memory/`, `agents/<id>/` |
| `sessions/adapter.py` | `SessionAdapter` interface and `SessionRef` |
| `sessions/claude.py`, `sessions/codex.py` | adapters |
| `sessions/export.py`, `importer.py` (modified) | agent-neutral, adapter-driven |
| `cli.py` (modified) | `agents` command (list detected agents and what is synced) |

## Testing
Existing 78 tests are the regression net for Claude. New: registry allow/deny and global
deny precedence; `projects-table` transform round trip; engine with two agents and key
layout; Codex adapter (project detection from first line, cwd rewrite, rename-on-fork,
date-path preservation, archived/unknown skipped) and a two-device Codex integration test
(Windows ⇄ POSIX) mirroring the Claude one. CI matrix unchanged.

## Open questions
1. Does Codex list an imported rollout without touching its SQLite? (needs a real
   two-device test; see section 3.)
2. Is OpenCode's `session export`/`import` safe and id-preserving enough to build an adapter
   on? (answered by the investigation task in section 4).
3. Does Codex resume a rollout whose `cwd` was localised for another OS? Expected yes.

## Out of scope
Antigravity/IDE data, writing to or copying any agent's SQLite file (v1; this includes
`opencode.db`), an OpenCode session adapter (only the investigation is in scope), agents not present here beyond
registry entries, syncing credentials, `history`-style prompt histories.
