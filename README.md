<p align="center">
  <img src="assets/banner.svg" alt="orca-sync: every device, in step" width="860">
</p>

<p align="center">
  <a href="https://github.com/GlensonAnsin/orca-sync/actions/workflows/test.yml"><img alt="CI" src="https://github.com/GlensonAnsin/orca-sync/actions/workflows/test.yml/badge.svg"></a>
  <img alt="Windows, macOS, Linux" src="https://img.shields.io/badge/Windows%20%C2%B7%20macOS%20%C2%B7%20Linux-supported-0e7490">
  <img alt="No dependencies" src="https://img.shields.io/badge/dependencies-none-2ea44f">
</p>

<h3 align="center">Same projects, skills, memory and chats on every computer.</h3>

---

## Set up

Do this on **each computer**. Run the commands in a terminal.

**1. Get orca-sync** (needs Git and Python 3.12+)
```
git clone https://github.com/GlensonAnsin/orca-sync
cd orca-sync
```

**2. Install the tools it needs** (skips what you already have)
```
python -m orca_sync install-prereqs --yes
gh auth login
```
This installs Git, the GitHub CLI, Python and **Syncthing** (Syncthing is what syncs your chats). Add
`--no-syncthing` if you only want settings and memory.

**3. Make a private repo for your settings** (first computer only)
```
gh repo create orca-sync-config --private
```

**4. Connect** (same command on every computer)
```
python -m orca_sync setup --remote https://github.com/<you>/orca-sync-config.git --auto-projects --yes
```

**Done.** Your settings and memory now sync by themselves, and a new computer also downloads your projects and
adds them to Orca's sidebar (keep Orca open while you run it).
Leave off `--yes` to preview first. If Orca was closed, open it and run `python -m orca_sync orca-link`.

> **Want your chats synced too?** Syncthing was installed in step 2, but it still needs one setup in its web page.
> See [Sync chats between computers](#optional) below.

<p align="center"><img src="assets/shot-welcome.png" alt="Run orca_sync with no command to see the next step" width="720"></p>

> Lost? Run `python -m orca_sync` with nothing after it. It tells you the next step.

## Every day

| | |
|---|---|
| Is everything fine? | `python -m orca_sync status` |
| Sync now (it also happens on its own) | `python -m orca_sync sync` |
| Find an old chat | `python -m orca_sync search "words"` |

<p align="center"><img src="assets/cli-preview.png" alt="status and sync" width="720"></p>

## Something went wrong?

| Problem | Run |
|---|---|
| Two computers changed the same file | `python -m orca_sync conflicts list` |
| A file disappeared | `python -m orca_sync trash list` |
| I want last week's settings back | `python -m orca_sync restore --at 2026-11-24 --all --dry-run` |
| Is it set up right? | `python -m orca_sync doctor` |

Nothing is deleted silently. A computer's first sync never overwrites the shared setup: it takes the shared copy and keeps its own aside. After that, your latest edit wins and the other copy is saved.

## What it syncs

| | |
|---|---|
| 🧰 **Settings** | Claude, Codex and OpenCode skills, agents, commands, config |
| 🧠 **Memory** | Per-project Claude memory |
| 📁 **Projects** | The list, downloaded onto each new computer |
| 💬 **Chats** | Claude, Codex and OpenCode conversations (needs Syncthing, below) |

Passwords, keys and databases are never synced.

## Keep a project private

Don't want one project shared with your other computers? Exclude it **on the computer that has it**.

```
python -m orca_sync projects discover                  # 1. find the project's ID
python -m orca_sync projects exclude my-project        # 2. keep it on this computer only
```

From then on its memory and chats are not sent to your other computers, and not taken from them. It is also skipped
when you set up or add projects automatically.

| | |
|---|---|
| Share it again | `python -m orca_sync projects include my-project` |
| See what is excluded | `python -m orca_sync projects list` |

This applies to **this computer only**; your other computers are not changed. Anything you shared before excluding it
stays where it is.

## Optional

<details>
<summary><b>Sync chats between computers</b></summary>

Chats go straight from computer to computer with [Syncthing](https://syncthing.net/). They never touch the cloud.

```
python -m orca_sync install-syncthing --yes     # only needed if you used --no-syncthing in step 2
```
Then open Syncthing (http://127.0.0.1:8384), add your other computers, and share the folder
`~/.orca-sync/exchange`. Check with `python -m orca_sync doctor`.

<p align="center"><img src="assets/shot-health.png" alt="health and sessions" width="680"></p>
</details>

<details>
<summary><b>Encrypt your settings repo</b></summary>

```
python -m orca_sync encrypt init            # makes your key
python -m orca_sync encrypt enable --yes    # encrypts the repo
python -m orca_sync encrypt import-key KEYFILE   # on your other computers
```
> **Back up `~/.orca-sync/age-key.txt`.** If you lose it, the repo cannot be read. Needs the
> [`age`](https://github.com/FiloSottile/age) tool. Tested with a stand-in only, so try it on a spare repo first.
</details>

<details>
<summary><b>Alerts, health check, work/personal profiles</b></summary>

| | |
|---|---|
| Desktop alerts when something needs you | `python -m orca_sync notify on` |
| Hourly health check | `python -m orca_sync health-task install` |
| A computer takes only some projects | `python -m orca_sync profile set work` |
| See your projects | `python -m orca_sync projects discover` |

<p align="center"><img src="assets/shot-projects.png" alt="projects discover and doctor" width="680"></p>
</details>

## More

**[Full guide and every command](docs/GUIDE.md)** · Windows, macOS and Linux · tested in CI ·
`python -m unittest discover -s tests`

<p align="center"><sub>Built for people who use more than one computer. 🐋</sub></p>
