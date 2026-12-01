# orca-sync

Sync Claude skills, agents, commands, CLAUDE.md, keybindings and per-project memory
between Windows, macOS and Linux devices through a **private** GitHub repo, and re-create your project
list on a new device. Settings are left to Orca's own cloud-linked profile.
Sessions are not synced yet (planned as a follow-up).

## First device
```
gh repo create orca-sync-config --private
python -m orca_sync init --remote https://github.com/<you>/orca-sync-config.git
python -m orca_sync add-project myapp --path C:\Users\<you>\orca\projects\myapp
python -m orca_sync sync --dry-run
python -m orca_sync sync
```

## New device
```
git clone <this repo> && cd orca-sync
python -m orca_sync init --remote https://github.com/<you>/orca-sync-config.git
python -m orca_sync bootstrap
```
Projects live under `--base-dir` (default `~\orca\projects`) unless `device.json` has an override.

## Sessions (needs Syncthing)
Sessions are synced device to device through a shared folder; nothing goes to the cloud.
1. Install [Syncthing](https://syncthing.net/) on every device and add the devices to each other.
2. Share the folder `~/.orca-sync/exchange` (send & receive) in Syncthing on every device.
3. Register your projects on every device (`add-project`, then `sync`) so ids map to local paths.
4. Run `python -m orca_sync doctor`, then `python -m orca_sync sessions-sync --dry-run`.
5. Keep it running: `python -m orca_sync watch` (every 30 s; config every 10 min, `--no-config` to skip).

Only the last 60 days of sessions are synced (`max_age_days` in `~/.orca-sync/device.json`).
Only the `cwd` field of session lines is path-translated; paths inside message text stay as written.
If two devices continue the same session, the other copy is imported as a separate forked session.

## Other AI agents
`python -m orca_sync agents` lists the agents it knows and what it would sync. Built in: **Claude**
(everything described above), **Codex** (`~/.codex`: skills, AGENTS.md, prompts, config.toml with the
machine-specific `[projects.*]` tables kept local) and **OpenCode** (`~/.config/opencode`: settings and
plugins). Credentials, SQLite databases, logs, caches and sandbox folders are never synced, for any agent.

Add another agent in `~/.orca-sync/agents.json`:
```json
{"agents": {"myagent": {"home": "~/.myagent", "allow": ["AGENTS.md", "skills/**"], "deny": []}}}
```
**Codex sessions** sync like Claude's (same Syncthing exchange folder; `sessions-sync` and `watch` pick
Codex up automatically when `~/.codex/sessions` exists). The project of a Codex session is taken from the
working directory recorded in the file, so register the project (`add-project`) on every device first.
Imported Codex sessions are plain files; whether Codex lists them without rescanning has to be checked on a
real second device. OpenCode sessions are **not** synced (they live in a SQLite database that also holds
credentials); see `docs/superpowers/notes/opencode-sessions.md`.

## Setup, autostart and status
```
python -m orca_sync setup --remote https://github.com/<you>/orca-sync-config.git --project myapp=C:\path\to\myapp
python -m orca_sync setup ... --yes            # perform the first real sync and install autostart
python -m orca_sync autostart status|install|uninstall
python -m orca_sync status [--check]
```
`setup` is a dry run until you pass `--yes`. Autostart needs no admin rights: a hidden launcher in the
Windows Startup folder, a LaunchAgent on macOS, a systemd user unit (or XDG autostart) on Linux. The watcher
holds a lock, so only one copy runs, and logs to `~/.orca-sync/watch.log`.

## Conflicts, deletions and trash
- When both devices change the same file, your local version wins; the other version is saved under
  `~/.orca-sync/conflicts/<time>/...`. Review with `conflicts list|diff KEY|restore KEY|clear`.
- Deleting a file on one device deletes it on the others, with safeguards: an edit always beats a deletion, files
  deleted by another device are moved to `~/.orca-sync/trash` (kept 30 days; `trash list|restore KEY|purge`),
  nothing is deleted if an agent's folder is missing, and more than `max(10, 20% of tracked files)` deletions in one
  run are blocked unless you pass `sync --allow-mass-delete`. Files you delete yourself stay recoverable from the
  sync repo's git history.

## Finding and registering projects
`projects discover` lists folders your agents already know (Claude's `.claude.json`, Codex's `config.toml` and session
working directories) without changing anything. `projects add --all` (or `--only ID,ID`, with `--dry-run`) registers
them in one commit; `setup --auto-projects` does the same during setup. Git remotes are detected with credentials
stripped.

## Notifications and health
- `notify on|off|test`: the watcher shows an OS toast (Windows, macOS, Linux `notify-send`) when something new needs
  attention: conflict copies, blocked secrets, forked sessions, sync errors. Each is announced once.
- `health [--notify]` checks the watcher, last sync times, other devices, the git remote, the exchange folder and
  open conflicts; exit code 0 ok, 1 warning, 2 failing. `health-task install|uninstall|status` runs it hourly with no
  admin rights (Task Scheduler / LaunchAgent / systemd timer), so a dead watcher is still noticed.

## Backups, restore and profiles
- The sync repo is a full history. `backups list`, `backups snapshot [NAME]` (pushed tag) and
  `restore --at COMMIT|TAG|DATE (--key KEY | --all) [--dry-run]`. Restore first saves your current file under
  `~/.orca-sync/restore-backups/<time>/`, never deletes anything, and the next sync publishes the restored files.
- Profiles: `add-project ID --profile work` and `profile set work` make a device take only matching (or untagged)
  projects. Global config is unaffected.

## Searching sessions
`search QUERY [--regex] [--agent claude|codex] [--project ID] [--since DAYS] [--limit N]` searches message text in
this device's sessions and in every other device's exchange folder, listing which devices hold each session.
Everything stays local. A search that finds nothing across ~460 MB of sessions took about 16 seconds here.

## OpenCode sessions (create-only)
When `opencode` is installed, its sessions for registered projects are exported and imported with OpenCode's own
`session export` / `session import` (its database is never opened). A session is copied once; later changes to it are
not propagated, and existing sessions are never overwritten. Set `ORCA_SYNC_OPENCODE` to point at a specific binary.

## Encrypting the sync repo
Optional, using the `age` tool (`winget install FiloSottile.age`, `brew install age`, `apt install age`).
- `encrypt init` creates the key at `~/.orca-sync/age-key.txt` (never synced). **Back it up: losing it means losing the
  repo contents.** `encrypt enable --yes` encrypts file contents (file names and `projects.json` stay readable);
  without `--yes` it is a dry run. Copy the key to each other device and run `encrypt import-key PATH` before that
  device's next sync. A device without the key refuses to sync, it never falls back to plaintext.
- Git history keeps the old plaintext from before you enabled it; use a fresh repo if that matters.
- `encrypt status` shows whether the repo is encrypted and whether `age` and the key are present.

## Cross-OS notes
- Project IDs and git URLs are shared; local clone locations are per device (`device.json`, never synced).
- Files are stored byte for byte (`core.autocrlf=false`, `.gitattributes` with `* -text`).
- Scripts starting with `#!` are made executable when synced onto macOS/Linux.
- Skills or hooks that hard-code Windows paths or PowerShell commands will not work on other systems; sync cannot fix that.
- Tested in CI on Windows, Ubuntu and macOS (`.github/workflows/test.yml`).

## Notes
- Only an allowlist is synced; credentials/keys are never included, and a secret scan blocks pushes.
- Sessions are never deleted by sync; only config files follow deletions (see above).
- Tests: `python -m unittest discover -s tests -v`
