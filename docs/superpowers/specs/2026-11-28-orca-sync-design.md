# orca-sync — Design

Status: draft for review. Target: Windows only. Backend: private GitHub repo(s).

## Goal

Install Orca on a new Windows device and continue where the other devices left off:
same projects, same Claude skills/plugins/memory, same sessions. Work done on any
device appears on the others shortly after.

## Findings that shape the design (verified 2026-11-28 on the first device)

- Orca's Claude profile lives at `%APPDATA%\orca\claude-profiles\<id>\home\`.
- Inside it, `skills`, `plugins`, `projects`, `todos` are **junctions** to
  `C:\Users\<user>\.claude\...`, and `history.jsonl` is a **hard link**. The real
  data is in the normal `~/.claude`, so that is the sync root. (Junction/hard-link
  targets must be recreated by Orca on the new device; we sync the targets only.)
- Orca already has a cloud-linked profile (`orca-profile-index.json`,
  `settings-sync.json` with hashes for permissions, model, hooks, statusLine,
  enabledPlugins, marketplaces, theme, autoMode). Settings sync is therefore
  delegated to Orca (Layer 0) and not rebuilt here.
- Session folders are keyed by encoded absolute path
  (`C--Users-COMPUTER-orca-projects-myapp`); some projects live in
  `C:\laragon\www\...`. Paths differ per device. ~520 MB of sessions today.
- Secrets sit beside the data: `.credentials.json`, `orca-e2ee-keypair.json`,
  `agent-session-authority.key`, `orca-devices.json` tokens. Never synced.
- Unverified: where Orca stores its own project list / workspace layout
  (likely `Local Storage`, `IndexedDB`, or `agent-session-domain.db`).

## Architecture

One CLI/daemon, `orca-sync`, with four layers. Each layer is independently useful and
shippable in order.

### Layer 0 — Orca's built-in sync
Sign in to the same Orca cloud account on each device. Settings are handled by Orca.
Task: document exactly what it covers so Layers 1–4 do not duplicate it.

### Layer 1 — Config sync (private repo `orca-sync-config`)
Allowlist (never blocklist) of paths under `~/.claude`:
`skills/`, `agents/`, `plugins/` (manifest + marketplace list, not caches),
`CLAUDE.md`, `keybindings.json`, per-project `memory/` folders, `commands/`.
Commits are made automatically on change (debounced); pull on start and on interval.
Merge conflicts: last-writer-wins per file, with the losing version kept in
`.conflicts/`.
Plugin manifests (`installed_plugins.json`, `known_marketplaces.json`) are deferred
in v1: they embed absolute install paths and Orca's Layer 0 already syncs
enabledPlugins/marketplaces.

### Layer 2 — Project manifest
`projects.json` in the config repo: for each project, `id`, git remote URL, and
default branch. Per-device local file `device.json` holds the base clone folder and
overrides (e.g. `C:\laragon\www`). `orca-sync bootstrap` clones missing repos to the
resolved path and registers them in Orca (mechanism depends on the unverified Orca
project store; fall back to printing the paths to add manually).

### Layer 3 — Session sync (private repo `orca-sync-sessions`)
- Session files are append-only JSONL, named by session UUID.
- Canonical key = project `id` from the manifest (not the encoded path). On push,
  map local `projects/<encoded-path>/` → `<id>/`; on pull, map back using the
  device's resolved path, and rewrite `cwd` fields inside the JSONL.
- A session file is owned by the device that last wrote it. If both devices appended
  to the same session, the receiving side **forks** it to a new UUID instead of
  merging, so no history is lost or interleaved.
- Large history: git LFS or periodic squash; revisit if the repo exceeds ~2 GB.
- `history.jsonl` (hard-linked): merge by timestamp-sorted union of lines.

### Layer 4 — Live sync
File watcher on the allowlisted paths → debounced push (seconds); pull on a timer
(30–60 s) and on Orca start. No server component; GitHub is the transport.

## Safety rules
- Credentials/keys/device tokens are excluded by the allowlist; a pre-push scanner
  also rejects any file matching secret patterns (`token`, `credentials`, `.key`,
  `Bearer `, `sk-`).
- Repos must be private; `bootstrap` refuses to run if the remote is public.
- Never touch a session file Claude has open for writing (lock check / mtime quiet
  period).
- Dry-run mode for every operation.

## Components
| Unit | Purpose | Depends on |
|---|---|---|
| `allowlist` | Defines what is synced | none |
| `pathmap` | encoded-path ⇄ project id ⇄ local path | manifest, device.json |
| `config-sync` | Layer 1 git sync | allowlist, git |
| `session-sync` | Layer 3 merge/fork logic | pathmap, git |
| `watcher` | Layer 4 triggers | config-sync, session-sync |
| `bootstrap` | New-device setup | all of the above |
| `secret-scan` | Pre-push guard | none |

## Error handling
Offline: queue and retry. Push rejected: pull-rebase, then fork-on-conflict for
sessions. Any scanner hit aborts the push and reports the file.

## Testing
Unit tests for `pathmap`, fork/merge logic and `secret-scan` using fixture JSONL.
An integration test with two temp "device" directories and a local bare git repo
standing in for GitHub.

## Open questions
1. Exactly what Orca's cloud settings sync covers, and whether it also covers
   skills/plugins (would shrink Layer 1).
2. Where Orca stores its project list, and whether it can be written to externally.
3. Whether Orca recreates the junctions on a fresh install pointing at `~/.claude`.
4. Language/runtime for the tool (suggest Python or Node; decide at plan time).

## Out of scope (v1)
macOS/Linux, real-time co-editing of one session by two devices, syncing
credentials, syncing project source code (git already does that).
