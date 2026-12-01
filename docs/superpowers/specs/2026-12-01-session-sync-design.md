# orca-sync — Session Sync Design (Layers 3 + 4)

Status: draft for review. Extends `2026-11-28-orca-sync-design.md`.
Decisions made with the user: Windows/macOS/Linux; **Syncthing** (device to device,
no cloud); sync **recent sessions only** (default last 60 days, configurable).

## Goal

Continue a Claude session (and see its history) on another device: sessions created or
continued on device A appear on device B within about a minute, with project paths
translated to B's layout.

## Findings (measured on the first device, structure only)

- 23 session files, 465 MB total, largest 71 MB. All were modified within 30 days, so an
  age filter alone does not shrink the set; disk and Syncthing handle the size fine.
- A session is `~/.claude/projects/<encoded-project-path>/<session-uuid>.jsonl` plus an
  optional folder `<session-uuid>/` (sub-agent output etc.). Files are append-only JSONL.
- Most lines carry `sessionId`; about half carry a `cwd` field holding an absolute path
  (e.g. `C:\...`). Absolute paths also appear inside message text and tool calls; those
  cannot be rewritten safely and are left as they are.
- Why not git: GitHub rejects files over 100 MB and the repo would outgrow its
  recommended size within weeks.

## Architecture

```
~/.claude/projects/<enc>/<sid>.jsonl      (local, read/written by Claude)
        │  export (path-normalise)                ▲ import (path-localise)
        ▼                                         │
~/.orca-sync/exchange/<device-id>/<project-id>/<sid>.jsonl   ← Syncthing syncs this folder
```

`exchange/` is the only folder Syncthing shares. Claude's real folders are never shared
directly, so Syncthing never sees a half-translated file and never edits live sessions.

### Single-writer export directories
Each device writes only to `exchange/<its-device-id>/`. Syncthing therefore never has two
writers for a file, so `.sync-conflict` files cannot occur. Every device reads all other
devices' directories.

### Export (local → exchange)
For each project in the manifest (id ⇄ local path via the existing `PathMapper`), for each
session file modified within `max_age_days` and **not modified in the last 30 seconds**
(guards live sessions): stream the file line by line and replace the leading project-root
prefix of each `cwd` value with the placeholder `{{PROJECT_ROOT}}` (path separators
normalised to `/`). Bytes of every other line are copied unchanged (regex replace on the
raw line; no JSON re-serialisation). Write to a temp name then rename, so Syncthing never
sees a partial file. Skip if the exported file is already up to date (size + mtime +
content hash of the source recorded in `exchange/<device-id>/.manifest.json`).
Session sub-folders are copied whole.

### Import (exchange → local)
For each other device's directory, for each project id known on this device and each
session `sid` (the newest version across devices wins, by last-line timestamp):
1. No local copy → localise (`{{PROJECT_ROOT}}` → this device's project root with this
   OS's separators) and write it atomically into the local project folder.
2. Local copy exists and the incoming file **extends** it (the localised local file is a
   byte prefix of the incoming one) → replace it. Safe because logs are append-only.
3. Local copy has content the incoming file lacks (diverged: both devices appended) →
   never overwrite. Import the incoming one as a **fork**: new UUID, `sessionId` fields
   rewritten, so both histories survive and resume independently.
4. Incoming file modified in the last 30 s, or local file open for writing (mtime within
   30 s) → skip this round.
Local files are never deleted by sync.

### Layer 4 — watcher
`orca-sync watch` polls every 30 s (stdlib only; no watcher dependency): export, then
import. `orca-sync sessions sync` does one pass. Optional Windows Task Scheduler /
launchd / systemd-user snippets are documented in the README, not installed by the tool.

### Syncthing setup (documented, done by the user)
Install Syncthing on each device, add the devices to each other, share
`~/.orca-sync/exchange` (send & receive). `orca-sync doctor` checks that the folder exists
and warns if Syncthing's own `.stfolder` marker is missing.

## Safety
- Sessions can contain pasted secrets or tool output. They travel only device to device
  (Syncthing encrypts the transport) and are never uploaded to a third party.
- Only `projects/<enc>/<sid>.jsonl` and `<sid>/` are touched; `.credentials.json`,
  settings and everything else are out of scope by construction.
- Every operation supports `--dry-run`; import never deletes or truncates local files.
- Unknown projects (not in the manifest) are skipped and reported.

## Components (new, in `orca_sync/`)
| Unit | Purpose | Depends on |
|---|---|---|
| `sessions/pathrewrite.py` | `cwd` normalise/localise on a raw line, separator handling | none |
| `sessions/export.py` | local → exchange | pathmap, pathrewrite |
| `sessions/import_.py` | exchange → local incl. prefix check and fork | pathmap, pathrewrite |
| `sessions/fork.py` | new UUID + `sessionId` rewrite | none |
| `watch.py` | polling loop | export, import |
| `cli.py` | `sessions sync`, `watch`, `doctor` | all of the above |

## Testing
Unit tests on fixture JSONL: path rewrite both directions (Windows ⇄ POSIX, paths inside
message text untouched), prefix detection, fork. Integration test with two temp
"devices" sharing one temp exchange folder (a plain directory stands in for Syncthing),
covering: new session appears, append extends, divergence forks, live-file skip, unknown
project skipped, dry-run. CI matrix already covers Windows, Ubuntu and macOS.

## Open questions
1. Does Claude resume a session whose folder name (encoded path) differs from the one it
   was created under? Expected yes (it keys on the current project folder and the
   `sessionId`); must be verified with a real cross-device resume before release.
2. Orca keeps its own session database (`agent-session-domain.db`). Imported sessions
   may be visible to Claude's `--resume` but not appear in Orca's session list until Orca
   indexes them. Unverified; may need a follow-up if Orca does not pick them up.
3. `history.jsonl` (prompt history for the up-arrow) is out of scope for v1.

## Out of scope (v1)
Real-time co-editing of one session by two devices, `history.jsonl`, rewriting paths
inside message text, any cloud backend, mobile devices.
