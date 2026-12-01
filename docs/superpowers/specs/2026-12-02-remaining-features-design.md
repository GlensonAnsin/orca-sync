# orca-sync — Remaining Features Design

Status: draft for review. Extends all earlier specs. Windows, macOS, Linux; stdlib only
(except the `age` CLI for encryption). Existing behaviour must not change unless stated.
Decisions already made with the user: encryption via the **`age` CLI**; notifications are
**OS-native toasts** (no tray app); the previous branch was merged first.

## Scope decisions

| # | Feature | Verdict |
|---|---|---|
| 4 | Auto-register projects | build |
| 5 | Notifications | build (OS-native toasts) |
| 10 | Health check (scheduled) | build |
| 9 | Backup snapshots + restore | build |
| 6 | Selective sync profiles | build |
| 7 | Cross-device session search | build |
| 11 | OpenCode session adapter | build (create-only, per the investigation notes) |
| 8 | Encrypt the config repo | build; **untestable against real `age` on this machine** (not installed) |
| 12 | More agents | **not built**: none installed here; needs real files to inspect |
| 13 | Codex/OpenCode project memory | **nothing to build**: Codex memory DB has 0 rows in every table, no memory files exist for either |

Delivery order (each group ends with a green suite and a merge): **A** 4, 5, 10 · **B** 9, 6 ·
**C** 7, 11 · **D** 8.

---

## A1. Auto-register projects (`projects discover | add`)
Read-only discovery of candidate projects from: Claude's `.claude.json` `projects` keys
(25 paths here; `c:/` and `C:/` duplicates exist), Codex `config.toml` `[projects.'<path>']`
tables, and Codex session `cwd` values. Normalise (`\`→`/`, trim trailing `/`, case-insensitive
dedupe on Windows), keep only directories that exist, drop the user's home folder and drive roots.
Each candidate gets: suggested `id` (slug of the folder name; on collision `parent-name`;
must match `[A-Za-z0-9._-]+`), `path`, `remote` (`git remote get-url origin`, credentials in
URLs stripped), `sources`, `registered` (already in the manifest), `nested_in` (another candidate).
- `projects discover`: prints the table; changes nothing.
- `projects add --all | --only ID[,ID] [--dry-run]`: registers the chosen candidates with
  **one** manifest commit (not one per project). Nested projects are allowed (Codex matching
  already picks the longest root).
- `setup --auto-projects` registers every non-registered candidate after showing them.

## A2. Notifications
`notify.send(title, message)`: Windows toast via Windows PowerShell + `Windows.UI.Notifications`,
macOS `osascript`, Linux `notify-send`; failures are swallowed and logged, never fatal.
The watcher checks after each tick for **new** attention items (conflict copies, blocked
secrets, forked sessions, sync errors) compared with `status.json -> notified`, sends one
toast per kind at most every 10 minutes, and records what it announced so nothing repeats.
`orca_sync notify on|off|test`; the on/off flag lives in `device.json` (`notify`, default on).

## A3. Health check
`orca_sync health [--notify]` returns exit code 0 (ok), 1 (warning) or 2 (failing) and prints
one line per check: watcher running; last config sync age (warn > 6 h, fail > 48 h while
the watcher is installed); last session sync age; other devices' last export age (warn > 3
days) when others exist; sync remote reachable (`git ls-remote`, 15 s timeout);
exchange folder writable; unresolved conflicts / blocked secrets. `--notify` sends a toast when the
result is warning or failing and not the same as the last one.
`health install|uninstall` registers an **hourly** per-user scheduled run (so a *dead*
watcher is still noticed): Windows Task Scheduler (`schtasks /SC HOURLY`, current user, no
admin), macOS LaunchAgent with `StartInterval`, Linux systemd user timer (cron as fallback).
Generators are pure and tested; the real Windows task is created and removed once during delivery.
Risk: if `schtasks` refuses a non-elevated task on this machine, fall back to a second Startup
launcher that loops with a 1 h sleep, and say so in the output.

## B1. Backup snapshots and restore
The sync repo is already a git history; this adds an interface and safety.
- `backups list [--limit N]`: commit time, subject, files changed (from `git log --numstat`).
- `backups snapshot [NAME]`: creates and pushes tag `snap/<time>[-NAME]`.
- `restore --at COMMIT|SNAPSHOT|DATE [--key KEY | --all] [--dry-run]`: reads files from that
  commit (`git show`), maps keys to local paths with the engine, **first saves each current
  local file to `~/.orca-sync/restore-backups/<time>/<key>`**, then writes the old content
  (transformed files go through their `pull` transform so machine-specific tables stay).
  Files that exist now but not in the snapshot are left alone (restore never deletes).
  The next sync publishes the restored files as ordinary edits.

## B2. Selective sync profiles
- `projects.json`: each project may have `profiles: ["work"]` (default `[]` = everywhere).
- `device.json`: `profiles: []` (default = this device takes everything) or e.g. `["work"]`.
- A project is **active** on a device when the device has no profiles, the project has none,
  or they intersect. Inactive projects are ignored for: memory mapping, session export/import,
  Codex project matching and `bootstrap` cloning (reported as "inactive on this profile").
- Global config (skills, agents, CLAUDE.md, other agents' settings) is unaffected.
- CLI: `add-project --profile NAME` (repeatable), `profile set NAME...`, `profile show`.
- `Manifest.active(device) -> Manifest` is the single filter every caller uses.

## C1. Cross-device session search
`sessions search QUERY [--regex] [--agent claude|codex] [--project ID] [--since DAYS]
[--limit N] [--context N]` scans (a) this device's local session stores and (b) the exchange
folders of other devices (covers sessions not imported here), de-duplicating by session id
and listing every device a session exists on. Only message text is searched:
Claude `user`/`assistant` lines (`message.content` string or `text` parts), Codex
`response_item` messages and `event_msg` user messages. A cheap byte-level prefilter skips
lines that cannot match before any JSON parsing. Output: agent, project, session id, devices,
timestamp, role, snippet with the match. Everything stays local.

## C2. OpenCode session adapter (create-only)
Follows `docs/superpowers/notes/opencode-sessions.md`; `opencode.db` is never opened.
- Export: for each active project run `opencode session list --format json` in the project
  directory; for sessions idle for at least 30 s and newer than `max_age_days`, run
  `opencode session export <id>`, normalise only `$.info.location.directory` (placeholder),
  write `exchange/<device>/opencode/<project>/<session-id>.json` atomically.
- Import: for every incoming document whose session id is not yet present locally (checked
  with `session list` in the target directory), localise the directory and run
  `opencode session import --directory <local dir> <file>` (normal service-backed mode, not
  `--standalone`, so the session lands in the user's real OpenCode); the output `Session already
  exists` counts as skipped.
- **Create-only:** a session that changes after its first sync is not propagated (documented);
  `session delete` is never used.
- Tests use a fake `opencode` executable selected through the `ORCA_SYNC_OPENCODE`
  environment variable; the adapter is inactive when no `opencode` is found.
- Risks recorded in the notes remain: import against the live service was not tested,
  child/parent links are not preserved by export.

## D. Encrypting the config repo (`age`)
- **What is protected:** the *contents* of files in the sync repo (`files/`, `memory/`,
  `agents/`, `projects.json`). File names/paths stay visible. Sessions never enter the repo.
- **Keys:** `encrypt init` runs `age-keygen` into `~/.orca-sync/age-key.txt` (mode 600) and
  stores the public recipient in `device.json`; `encrypt import-key PATH` installs the same
  key on another device; `encrypt status` shows enabled/key present. The key is never synced.
  **Losing the key means losing the repo contents**; init prints that warning and the
  location to back up.
- **Format:** an encrypted repo file is the `age` ciphertext of the plaintext, stored at the
  same key path. A marker file `.orca-encrypted` at the repo root (plain) tells every device
  the repo is encrypted; a device without the key refuses to sync (clear error, no
  fallback to plaintext).
- **Engine integration:** a `RepoCodec` (plaintext by default) wraps every read/write of repo
  files. Hashes in the three-way merge are **plaintext** hashes; ciphertext is not
  deterministic, so unchanged files are never re-encrypted (a local cache maps ciphertext
  hash → plaintext hash, filled lazily by decrypting only files whose ciphertext changed).
- `encrypt enable`: re-encrypts every tracked file in one commit and writes the marker.
  **Git history still contains the old plaintext**; to remove it, create a fresh repo (the
  command says so and does not rewrite history).
- **Testability:** `age` is not installed here. Unit tests use a fake `age`/`age-keygen`
  pair selected with `ORCA_SYNC_AGE` / `ORCA_SYNC_AGE_KEYGEN` (reversible stand-in). A manual
  verification with the real binary is part of delivery once `age` is installed.

## Components (new unless noted)
`projects_discover.py`, `notify.py`, `health.py`, `scheduler.py` (hourly task generators),
`backups.py`, `profiles.py` + `pathmap.py`/`sync.py`/`sessions/run.py` (modified),
`session_search.py`, `sessions/opencode.py` (+ `sessions/run.py`), `crypto.py` (`RepoCodec`,
age wrapper) + `engine.py`/`sync.py` (modified), `cli.py` (new handlers).

## Testing
Pure generators and parsers are unit-tested on every OS. External programs (`opencode`, `age`,
toast tools, `schtasks`) are reached through injectable runners or env-selected fake
executables, so CI never touches real system state. Delivery adds manual checks on this
machine: a real toast, the real hourly task (created then removed), and `projects discover`
against the real `.claude.json` (read-only).

## Out of scope
Tray icon app, more agents (12), Codex/OpenCode memory (13), rewriting git history on enable,
updating existing OpenCode sessions, per-file profiles, key distribution/rotation tooling.
