<p align="center">
  <img src="assets/banner.svg" alt="orca-sync: every device, in step" width="860">
</p>

<p align="center">
  <a href="https://github.com/GlensonAnsin/orca-sync/actions/workflows/test.yml"><img alt="CI" src="https://github.com/GlensonAnsin/orca-sync/actions/workflows/test.yml/badge.svg"></a>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white">
  <img alt="Windows, macOS, Linux" src="https://img.shields.io/badge/Windows%20%C2%B7%20macOS%20%C2%B7%20Linux-supported-0e7490">
  <img alt="Dependencies: none" src="https://img.shields.io/badge/dependencies-none%20(stdlib)-2ea44f">
  <img alt="Private by design" src="https://img.shields.io/badge/your%20data-private%20repo%20%2B%20Syncthing-0b2a4a">
</p>

<p align="center">
  Install Orca on a new computer and <b>pick up exactly where you left off</b>: your projects, your AI agents'
  skills and settings, project memory, and even your conversations. Nothing to set up twice.
</p>

---

## Contents
[What it does](#what-it-does) · [Quick start](#quick-start) · [Sessions](#sessions-needs-syncthing) ·
[Other agents](#other-ai-agents) · [Everyday use](#everyday-use) · [Safety](#safety-nets) ·
[Extras](#extras) · [Encryption](#encrypting-the-sync-repo) · [Command cheat sheet](#command-cheat-sheet) ·
[Cross-OS notes](#cross-os-notes)

## What it does

| | Synced | How |
|---|---|---|
| 🧰 **Config** | Claude skills, agents, commands, `CLAUDE.md`, keybindings; Codex and OpenCode settings | A **private** GitHub repo, merged three ways |
| 🧠 **Memory** | Per-project Claude memory | Same repo, mapped to each device's local paths |
| 📁 **Projects** | The project list and where each one lives | Project IDs and git URLs are shared; paths stay per device |
| 💬 **Sessions** | Claude, Codex and OpenCode conversations | Device to device through [Syncthing](https://syncthing.net/); nothing goes to the cloud |

It is a small Python 3.12 tool with **no dependencies** and runs the same on Windows, macOS and Linux.
Orca's own settings are left to Orca's cloud-linked profile.

## Quick start

> **First device**
> ```
> gh repo create orca-sync-config --private
> python -m orca_sync setup --remote https://github.com/<you>/orca-sync-config.git --auto-projects --yes
> ```
> `setup` is a dry run until you pass `--yes`. `--auto-projects` registers the projects your agents already know.

> **Every other device**
> ```
> git clone https://github.com/GlensonAnsin/orca-sync && cd orca-sync
> python -m orca_sync init --remote https://github.com/<you>/orca-sync-config.git
> python -m orca_sync bootstrap
> ```
> `bootstrap` syncs your config and clones any project that is missing. Projects live under `--base-dir`
> (default `~\orca\projects`) unless `device.json` has an override.

Prefer the long way? `init`, `add-project myapp --path <folder>`, `sync --dry-run`, `sync`.

## Sessions (needs Syncthing)

Sessions travel device to device through a shared folder, so conversations never touch the cloud.

1. Install [Syncthing](https://syncthing.net/) on every device and add the devices to each other.
2. Share the folder `~/.orca-sync/exchange` (send & receive) on every device.
3. Register your projects on every device so IDs map to local paths.
4. Run `python -m orca_sync doctor`, then `python -m orca_sync sessions-sync --dry-run`.
5. Keep it running with `python -m orca_sync watch` (every 30 s; config every 10 min), or install autostart.

<details>
<summary>How sessions behave</summary>

- Only the last 60 days are synced (`max_age_days` in `~/.orca-sync/device.json`).
- Only the `cwd` field of session lines is path-translated; paths inside message text stay as written.
- If two devices continue the same session, the other copy is imported as a separate **forked** session.
- A session still being written (quiet for less than 30 s) is skipped until the next pass.
- Sessions are never deleted by sync.
</details>

## Other AI agents

`python -m orca_sync agents` lists what it knows and what it would sync.

| Agent | Config | Sessions |
|---|---|---|
| **Claude** | skills, agents, commands, `CLAUDE.md`, keybindings, project memory | ✅ full sync (extend and fork) |
| **Codex** | `~/.codex`: skills, `AGENTS.md`, prompts, `config.toml` (machine-specific `[projects.*]` tables stay local) | ✅ full sync |
| **OpenCode** | `~/.config/opencode`: settings and plugins | ✅ **create-only**: copied once through OpenCode's own `session export` / `import`; later edits are not propagated |

Credentials, SQLite databases, logs, caches and sandbox folders are **never** synced, for any agent. OpenCode's
database is never opened. Set `ORCA_SYNC_OPENCODE` to point at a specific `opencode` binary.

Add another agent in `~/.orca-sync/agents.json`:
```json
{"agents": {"myagent": {"home": "~/.myagent", "allow": ["AGENTS.md", "skills/**"], "deny": []}}}
```
A Codex session's project comes from the working directory recorded in the file, so register the project on every
device first. Whether Codex lists imported sessions without a rescan still has to be checked on a real second
device. Details: `docs/superpowers/notes/opencode-sessions.md`.

## Everyday use

### Setup, autostart and status
```
python -m orca_sync autostart status|install|uninstall
python -m orca_sync status [--check]
```
Autostart needs no admin rights: a hidden launcher in the Windows Startup folder, a LaunchAgent on macOS, a systemd
user unit (or XDG autostart) on Linux. The watcher holds a lock so only one copy runs, and logs to
`~/.orca-sync/watch.log`.

### A readable terminal
In a real terminal the commands use colour, boxes and symbols: `status`, `sync`, `sessions-sync`, `health`, `doctor`,
`projects discover`, `backups list`, `conflicts list`, `trash list` and `search`. Long steps show a spinner.

<p align="center"><img src="assets/cli-preview.png" alt="orca-sync terminal output: status, sync and health" width="720"></p>

When output goes to a pipe or file, or `NO_COLOR` is set, you get the plain text exactly as before, so scripts keep
working. `ORCA_SYNC_COLOR=always|never` overrides the detection. Without UTF-8 support it falls back to ASCII symbols.

### Finding and registering projects
`projects discover` lists folders your agents already know (Claude's `.claude.json`, Codex's `config.toml` and
session working directories) and changes nothing. `projects add --all` (or `--only ID,ID`, with `--dry-run`)
registers them in **one** commit. Git remotes are detected with credentials stripped.

### Notifications and health
- `notify on|off|test`: the watcher shows an OS toast (Windows, macOS, Linux `notify-send`) when something new needs
  attention: conflict copies, blocked secrets, forked sessions, sync errors. Each is announced once.
- `health [--notify]` checks the watcher, last sync times, other devices, the git remote, the exchange folder and open
  conflicts. Exit code 0 ok, 1 warning, 2 failing. `health-task install|uninstall|status` runs it hourly with no
  admin rights (Task Scheduler / LaunchAgent / systemd timer), so a dead watcher is still noticed.

## Safety nets

### Conflicts, deletions and trash
- When both devices change the same file, **your local version wins**; the other version is saved under
  `~/.orca-sync/conflicts/<time>/...`. Review with `conflicts list|diff KEY|restore KEY|clear`.
- Deleting a file on one device deletes it on the others, with safeguards: an edit always beats a deletion, files
  deleted by another device go to `~/.orca-sync/trash` (kept 30 days; `trash list|restore KEY|purge`), nothing is
  deleted if an agent's folder is missing, and more than `max(10, 20% of tracked files)` deletions in one run are
  blocked unless you pass `sync --allow-mass-delete`.

### Backups and restore
The sync repo is a full history.
```
python -m orca_sync backups list
python -m orca_sync backups snapshot before-cleanup        # a pushed tag
python -m orca_sync restore --at 2026-11-30 --all --dry-run
python -m orca_sync restore --at <commit|tag|date> --key files/skills/x.md
```
Restore first saves your current file under `~/.orca-sync/restore-backups/<time>/`, never deletes anything, and the
next sync publishes the restored files.

## Extras

### Profiles ("work" and "personal")
`add-project myapp --profile work` tags a project and `profile set work` makes a device take only matching (or
untagged) projects. Global config is unaffected. `profile show` lists what is active.

### Searching sessions
```
python -m orca_sync search "rotate the key" --since 30 --agent claude
```
Searches message text in this device's sessions **and** every other device's exchange folder, listing which devices
hold each session. Everything stays local. Flags: `--regex`, `--agent claude|codex`, `--project ID`, `--since DAYS`,
`--limit N`. A search with no match across ~460 MB of sessions took about 16 seconds; one with hits returns in under a
second.

## Encrypting the sync repo

Optional, using the [`age`](https://github.com/FiloSottile/age) tool (`winget install FiloSottile.age`,
`brew install age`, `apt install age`).

```
python -m orca_sync encrypt init          # create the key (never synced)
python -m orca_sync encrypt enable        # dry run
python -m orca_sync encrypt enable --yes  # encrypt file contents in the repo
python -m orca_sync encrypt import-key PATH   # on every other device, before its next sync
python -m orca_sync encrypt status
```

> [!WARNING]
> **Back up `~/.orca-sync/age-key.txt`.** Losing it means losing the encrypted repo contents. A device without the
> key refuses to sync; it never falls back to plaintext.

- File **contents** are encrypted. File names and `projects.json` stay readable.
- Git history keeps any plaintext from before you enabled it; use a fresh repo if that matters.
- Encryption has been exercised with a stand-in program in tests; try it with the real `age` binary on a throwaway
  repo before relying on it.

## Command cheat sheet

| I want to… | Run |
|---|---|
| Set up this device | `setup --remote URL [--auto-projects] [--yes]` |
| Sync config now | `sync [--dry-run]` |
| Sync sessions now | `sessions-sync [--dry-run]` |
| Keep it syncing | `watch` or `autostart install` |
| See what is happening | `status [--check]`, `health` |
| Register projects | `projects discover`, `projects add --all` |
| Undo something | `restore --at …`, `conflicts restore KEY`, `trash restore KEY` |
| Find an old conversation | `search "text"` |
| Limit a device to some projects | `profile set work` |
| Get toasts for problems | `notify on` |
| Encrypt the repo | `encrypt init`, `encrypt enable --yes` |

All commands are run as `python -m orca_sync <command>` from this folder.

## Cross-OS notes
- Project IDs and git URLs are shared; local clone locations are per device (`device.json`, never synced).
- Files are stored byte for byte (`core.autocrlf=false`, `.gitattributes` with `* -text`).
- Scripts starting with `#!` are made executable when synced onto macOS/Linux.
- Skills or hooks that hard-code Windows paths or PowerShell commands will not work on other systems; sync cannot
  fix that.
- Tested in CI on Windows, Ubuntu and macOS (`.github/workflows/test.yml`).

## Notes
- Only an allowlist is synced; credentials and keys are never included, and a secret scan blocks pushes.
- Sessions are never deleted by sync; only config files follow deletions (see above).
- Tests: `python -m unittest discover -s tests -v`

<p align="center"><sub>Built for people who use more than one computer. 🐋</sub></p>
