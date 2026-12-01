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

## The short version

**Set it up once per device. After that it runs by itself.** The same few commands work on your first computer and
on every new one.

| Step | You want to… | Run |
|---|---|---|
| 1 | Install what is needed (Git, GitHub CLI, Python), then sign in to GitHub | `python -m orca_sync install-prereqs --yes` and `gh auth login` |
| 2 | Make a private home for your settings (**first device only**) | `gh repo create orca-sync-config --private` |
| 3 | Set this device up (**every device, the same command**) | `python -m orca_sync setup --remote <your-repo-url> --auto-projects --yes` |

On a new computer, step 3 also downloads the projects you already have on your other devices. That is the whole
setup. Day to day you only need:

| You want to… | Run |
|---|---|
| Know if everything is fine | `python -m orca_sync status` |
| Sync right now (it also happens automatically) | `python -m orca_sync sync` |
| Find an old conversation | `python -m orca_sync search "some words"` |

The guides below are the same steps with more explanation, not different commands.

Not sure what to do next? Run `python -m orca_sync` with nothing after it. It looks at this device and tells you.

<p align="center"><img src="assets/shot-welcome.png" alt="Running orca_sync with no command on a new device shows the two setup steps" width="760"></p>

<p align="center"><img src="assets/shot-home.png" alt="On a set-up device it shows the only commands you need" width="760"></p>

> Run commands from the `orca-sync` folder (that is where `python -m orca_sync` works).

## Contents
[Guides](#guides) · [What is synced](#what-is-synced) · [Safety](#safety-nets) · [All commands](#all-commands) ·
[Encryption](#guide-8-encrypt-the-settings-repo-optional) · [Cross-OS notes](#cross-os-notes)

---

## Guides

### Guide 1: Set up your first device
You need Python 3.12+, Git, and the [GitHub CLI](https://cli.github.com/) (`gh`) signed in.

**One command installs whatever is missing** and skips what you already have:
```
python -m orca_sync install-prereqs          # shows what it would install
python -m orca_sync install-prereqs --yes    # installs it
```
It uses `winget` on Windows, `brew` on macOS, or `apt-get`/`dnf`/`pacman`/`zypper` on Linux, and reminds you to run
`gh auth login` if GitHub is not signed in yet. Add `--syncthing` to include Syncthing (Guide 3). Because orca-sync
itself is a Python program, a brand-new computer needs Python and Git once, by hand, to download it; after that this
command covers the rest.

1. **Make a private repo** to hold your settings. It must be private; orca-sync refuses to use a public one.
   ```
   gh repo create orca-sync-config --private
   ```
2. **Get orca-sync** and open a terminal in its folder.
   ```
   git clone https://github.com/GlensonAnsin/orca-sync
   cd orca-sync
   ```
3. **Preview the setup.** Without `--yes` it changes nothing and shows what would happen.
   ```
   python -m orca_sync setup --remote https://github.com/<you>/orca-sync-config.git --auto-projects
   ```
4. **Do it.** Add `--yes`. This syncs your settings, registers the projects your agents already know, and installs
   autostart so syncing continues in the background.
   ```
   python -m orca_sync setup --remote https://github.com/<you>/orca-sync-config.git --auto-projects --yes
   ```
5. **Check.** `python -m orca_sync status` should say everything is in order.

<p align="center"><img src="assets/cli-preview.png" alt="status and sync output" width="760"></p>

### Guide 2: Add another device
This is the whole point: the new computer picks up everything from the first.

1. Install Python and Git by hand if the computer has neither, then clone orca-sync (Guide 1, step 2) and run
   `python -m orca_sync install-prereqs --yes` and `gh auth login`.
2. Run **the same setup command** you used on the first device (skip creating the repo; it already exists):
   ```
   python -m orca_sync setup --remote https://github.com/<you>/orca-sync-config.git --auto-projects --yes
   ```
   It downloads your settings, **downloads the projects you have on your other devices** (into `~\orca\projects`
   unless `device.json` says otherwise), registers any projects already on this computer, and turns on background
   syncing. Leave off `--yes` to preview first.

Want conversations on the new device too? Continue with Guide 3.

### Guide 3: Sync conversations between devices
Conversations travel device to device through [Syncthing](https://syncthing.net/), so they never touch the cloud.

1. Install Syncthing on every device, then open it and add the devices to each other (each device shows a Device ID
   to paste into the other). Let orca-sync do the install for you:
   ```
   python -m orca_sync install-syncthing          # shows the command it would run
   python -m orca_sync install-syncthing --yes    # installs it
   ```
   It picks `winget` on Windows, `brew` on macOS, or `apt`/`dnf`/`pacman`/`zypper` on Linux (Linux asks for your
   `sudo` password). Or run the package manager yourself:

   | System | Install command |
   |---|---|
   | Windows | `winget install Syncthing.Syncthing` |
   | macOS | `brew install syncthing` |
   | Linux | `sudo apt install syncthing` (Debian/Ubuntu) or `sudo dnf install syncthing` (Fedora) |

   Start it with `syncthing` and open the page it prints (usually http://127.0.0.1:8384). On Windows,
   `winget install Martchus.syncthingtray` adds a tray icon that starts it at login.
2. Share the folder `~/.orca-sync/exchange` (send and receive) on every device.
3. Make sure your projects are registered on every device (Guide 1 step 4 does this).
4. Check the setup, then do a dry run:
   ```
   python -m orca_sync doctor
   python -m orca_sync sessions-sync --dry-run
   ```
5. Leave it to the background watcher (`autostart install`), or run `python -m orca_sync watch` in a terminal.

<p align="center"><img src="assets/shot-health.png" alt="health and sessions-sync output" width="760"></p>

<details>
<summary>How conversation sync behaves</summary>

- Only the last 60 days are synced (`max_age_days` in `~/.orca-sync/device.json`).
- Only the `cwd` field is translated between machines; paths inside message text stay as written.
- If two devices continue the same conversation, the other copy is imported as a separate **forked** session.
- A conversation still being written (quiet for less than 30 s) is skipped until the next pass.
- Sessions are never deleted by sync.
</details>

### Guide 4: Undo a mistake
Nothing is lost silently. Pick the one that matches what happened:

| What happened | What to do |
|---|---|
| Two devices changed the same file | Yours won. The other version is saved: `conflicts list`, then `conflicts diff KEY` or `conflicts restore KEY` |
| A file vanished after a sync on another device | It is in the trash for 30 days: `trash list`, then `trash restore KEY` |
| You want last week's settings back | `restore --at 2026-11-24 --all --dry-run` to preview, then without `--dry-run` |
| You want one file from the past | `restore --at <commit-or-date> --key files/skills/x.md` |
| You are about to try something risky | `backups snapshot before-cleanup` first (a named, pushed marker) |

Restore saves your current file to `~/.orca-sync/restore-backups/<time>/` first, never deletes anything, and the next
sync publishes the restored files. All commands are `python -m orca_sync <command>`.

### Guide 5: Find an old conversation
```
python -m orca_sync search "rotate the key" --since 30
```
It searches the message text on this device **and** on every other device's exchange folder, and tells you which
devices hold each conversation. Everything stays local. Useful flags: `--regex`, `--agent claude|codex`,
`--project ID`, `--limit N`.

<p align="center"><img src="assets/shot-search.png" alt="search results and backups list" width="760"></p>

### Guide 6: Keep an eye on it
You normally do not need to. If you want to:

- **Background alerts:** `notify on` shows a desktop notification when something needs you (conflict copy, a blocked
  secret, a forked conversation, a sync error). `notify test` shows one now.
- **Health check:** `health` checks the watcher, last syncs, other devices, the git remote and the exchange folder.
  `health-task install` runs it every hour with no admin rights, so even a dead watcher gets noticed.
- **Look:** `status` is the one-screen summary.

### Guide 7: Choose which projects and agents sync
**Register projects.** `projects discover` lists folders your agents already know (read-only). `projects add --all`
registers them in one commit; `--only web-app,api` picks some; `--dry-run` previews.

<p align="center"><img src="assets/shot-projects.png" alt="projects discover and doctor output" width="760"></p>

**Limit a device ("work" and "personal").** Tag a project with `add-project web-app --profile work`, then on a device
run `profile set work`. That device takes only matching (and untagged) projects. `profile show` lists what is active.
Global settings are unaffected.

**Other agents.** `agents` lists what is synced. Add your own in `~/.orca-sync/agents.json`:
```json
{"agents": {"myagent": {"home": "~/.myagent", "allow": ["AGENTS.md", "skills/**"], "deny": []}}}
```

### Guide 8: Encrypt the settings repo (optional)
Uses the [`age`](https://github.com/FiloSottile/age) tool (`winget install FiloSottile.age`, `brew install age`,
`apt install age`).

1. `python -m orca_sync encrypt init` creates your key at `~/.orca-sync/age-key.txt` (never synced).
2. **Back that file up.** Losing it means losing the repo contents.
3. `python -m orca_sync encrypt enable` previews; `encrypt enable --yes` encrypts file contents.
4. On every other device, copy the key over and run `encrypt import-key PATH` before its next sync.

> [!WARNING]
> A device without the key refuses to sync; it never falls back to plaintext. File names and `projects.json` stay
> readable, and git history keeps any plaintext from before you enabled it (use a fresh repo if that matters).
> Encryption has been tested with a stand-in program; try it with the real `age` on a throwaway repo first.

---

## What is synced

| | Synced | How |
|---|---|---|
| 🧰 **Config** | Claude skills, agents, commands, `CLAUDE.md`, keybindings; Codex and OpenCode settings | A **private** GitHub repo, merged three ways |
| 🧠 **Memory** | Per-project Claude memory | Same repo, mapped to each device's local paths |
| 📁 **Projects** | The project list and where each one lives | Project IDs and git URLs are shared; paths stay per device |
| 💬 **Sessions** | Claude, Codex and OpenCode conversations | Device to device through Syncthing; nothing goes to the cloud |

| Agent | Config | Sessions |
|---|---|---|
| **Claude** | skills, agents, commands, `CLAUDE.md`, keybindings, project memory | ✅ full sync (extend and fork) |
| **Codex** | `~/.codex`: skills, `AGENTS.md`, prompts, `config.toml` (machine-specific `[projects.*]` tables stay local) | ✅ full sync |
| **OpenCode** | `~/.config/opencode`: settings and plugins | ✅ **create-only**: copied once through OpenCode's own `session export` / `import`; later edits are not propagated |

Credentials, SQLite databases, logs, caches and sandbox folders are **never** synced, for any agent. OpenCode's
database is never opened. Set `ORCA_SYNC_OPENCODE` to use a specific `opencode` binary. A Codex session's project comes
from the working directory recorded in the file, so register the project on every device first. Whether Codex lists
imported sessions without a rescan still has to be checked on a real second device. Details:
`docs/superpowers/notes/opencode-sessions.md`.

## Safety nets
- **Your local version always wins** a conflict; the other version is saved under `~/.orca-sync/conflicts/<time>/`.
- **Edits beat deletions.** Files deleted by another device go to `~/.orca-sync/trash` (kept 30 days).
- **Nothing is deleted** if an agent's folder is missing, and more than `max(10, 20% of tracked files)` deletions in
  one run are blocked unless you pass `sync --allow-mass-delete`.
- **Secrets are scanned.** Only an allowlist is synced, credentials and keys are never included, and a secret scan
  blocks pushes.
- **Sessions are never deleted** by sync; only config files follow deletions.
- **The settings repo is a full history**, so you can always go back (Guide 4).

## All commands

Everything is `python -m orca_sync <command>`. Run it with no command for a "start here" screen, or `--help` for the
grouped list.

<details open>
<summary><b>Start here</b></summary>

| Command | What it does |
|---|---|
| *(none)* | Shows the next step for this device |
| `setup --remote URL [--auto-projects] [--yes]` | Sets up this device. A dry run until `--yes` |
| `status [--check]` | One-screen summary; `--check` adds what a sync would do |
| `sync [--dry-run] [--allow-mass-delete]` | Syncs your settings now |
| `search TEXT [--regex] [--agent] [--project] [--since DAYS] [--limit N]` | Searches conversations on all devices |
</details>

<details>
<summary><b>When something goes wrong</b></summary>

| Command | What it does |
|---|---|
| `conflicts list \| diff KEY \| restore KEY \| clear` | Reviews saved conflict copies |
| `trash list \| restore KEY \| purge` | Recovers files deleted by another device |
| `backups list \| snapshot [NAME]` | Shows history; tags a snapshot |
| `restore --at COMMIT\|TAG\|DATE (--key KEY \| --all) [--dry-run]` | Brings an old version back |
| `doctor` | Checks that everything is set up |
| `health [--notify]` | Checks that syncing is actually happening (exit 0/1/2) |
</details>

<details>
<summary><b>Optional extras</b></summary>

| Command | What it does |
|---|---|
| `projects discover \| add --all \| add --only ID,ID` | Finds and registers your projects |
| `profile show \| set NAME...` | Limits a device to some projects |
| `encrypt init \| enable [--yes] \| import-key PATH \| status` | Encrypts the settings repo |
| `notify on \| off \| test` | Desktop alerts |
| `health-task install \| uninstall \| status` | Hourly health check |
| `autostart install \| uninstall \| status` | Starts syncing at login |
| `agents` | Lists the AI agents and what is synced |
| `install-prereqs [--yes] [--syncthing]` | Installs Git, GitHub CLI and Python 3.12+ if missing; skips what is installed (a dry run until `--yes`) |
| `install-syncthing [--yes]` | Installs Syncthing with your package manager (a dry run until `--yes`) |
</details>

<details>
<summary><b>Plumbing (you rarely need these)</b></summary>

| Command | What it does |
|---|---|
| `init --remote URL` | Connects a device to the settings repo (`setup` does this for you) |
| `add-project ID [--path] [--remote] [--profile]` | Registers one project |
| `bootstrap` | Syncs, then downloads projects missing on this device (`setup` already does this) |
| `sessions-sync [--dry-run]` | Syncs conversations now |
| `watch [--no-config]` | The background loop (autostart runs this) |
</details>

### A readable terminal
In a real terminal the commands use colour, boxes and symbols, and long steps show a spinner. When output goes to a
pipe or file, or `NO_COLOR` is set, you get plain text, so scripts keep working. `ORCA_SYNC_COLOR=always|never`
overrides the detection; without UTF-8 support it falls back to ASCII symbols. Regenerate the screenshots in this
file with `python tools/render_screenshots.py`.

## Cross-OS notes
- Project IDs and git URLs are shared; local clone locations are per device (`device.json`, never synced).
- Files are stored byte for byte (`core.autocrlf=false`, `.gitattributes` with `* -text`).
- Scripts starting with `#!` are made executable when synced onto macOS/Linux.
- Skills or hooks that hard-code Windows paths or PowerShell commands will not work on other systems; sync cannot
  fix that.
- Tested in CI on Windows, Ubuntu and macOS (`.github/workflows/test.yml`). Tests: `python -m unittest discover -s tests -v`

<p align="center"><sub>Built for people who use more than one computer. 🐋</sub></p>
