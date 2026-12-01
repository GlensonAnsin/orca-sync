# orca-sync — Setup/Autostart, Status/Conflicts, Safe Deletions

Status: draft for review. Extends all earlier specs. Delivery order chosen by the user:
**(1) one-command setup + autostart, (3) status + conflict review, (2) safe deletions.**
Windows, macOS and Linux; stdlib only; existing behaviour must stay unchanged unless stated.

---

## 1. One-command setup and autostart

### Problem
The watcher only runs while a terminal is open, there is no guard against two copies, and
first-time setup is a list of manual README steps.

### `watch` hardening
- **Single instance:** `watch` takes an exclusive lock on `~/.orca-sync/watch.lock`
  (`msvcrt.locking` on Windows, `fcntl.flock` on POSIX), held for the process lifetime.
  A second `watch` exits with "already running". `status` probes the same lock.
- **Log file:** `watch --log-file PATH` appends timestamped lines to a file (truncated
  to its last 200 KB when it exceeds 1 MB) because background launchers have no console.

### `autostart install | uninstall | status`
Installs a per-user launcher that runs `python -m orca_sync watch --log-file ...` at login
using the exact interpreter and the non-default `--root/--claude-home/--exchange` values
the user passed. No administrator rights.
| OS | Mechanism |
|---|---|
| Windows | `orca-sync.vbs` in the user's Startup folder; it runs `pythonw.exe` hidden |
| macOS | LaunchAgent `~/Library/LaunchAgents/com.orca-sync.watch.plist` (`RunAtLoad`, `KeepAlive`), loaded with `launchctl bootstrap gui/<uid>` |
| Linux | systemd user unit `~/.config/systemd/user/orca-sync.service` enabled with `systemctl --user enable --now`; if `systemctl` is missing, an XDG autostart `.desktop` file |
File contents come from pure functions (testable on any OS); the OS commands go through
an injectable runner. `install` is idempotent, `uninstall` removes exactly what was
installed, `status` reports installed/not and whether the watcher is running.

### `setup`
`orca_sync setup [--remote URL] [--project ID=PATH ...] [--no-autostart] [--yes]`:
1. checks prerequisites (git; `gh` auth when the remote is a GitHub URL; Syncthing
   marker `.stfolder`; Python path) and prints a checklist;
2. `init` if the root is not initialised (requires `--remote`; private-repo check as before);
3. registers each `--project ID=PATH` (remote auto-detected from git);
4. runs a **dry-run** sync and prints what would happen; the real first sync runs only with
   `--yes` (otherwise it prints the exact command);
5. installs autostart unless `--no-autostart`;
6. finishes with `doctor` and the remaining manual steps (share the exchange folder in Syncthing).
Nothing destructive happens without `--yes`.

## 2 (delivered third). Status and conflict review

### `status`
A `status.json` in the root is updated by every config sync, session sync and watcher
tick (time, counts, last error, blocked files). `orca_sync status` prints: this device id;
watcher running (lock probe) and autostart installed; last config sync and last session sync
(with age) and last error; other devices seen in the exchange folder with their last export
time; counts needing attention (unresolved conflicts, blocked secrets, forked sessions,
trash size). `status --check` additionally runs dry-runs and shows pending push/pull counts.
Exit code 0 normally, 1 when something needs attention.

### Conflicts
Conflict copies move from `conflicts/<key with __>/<time>` (ambiguous for names containing
`__`) to **`conflicts/<YYYYmmdd-HHMMSS>/<key>`**; nothing has depended on the old layout.
- `conflicts list`: timestamp, key, and whether it differs from the current local file.
- `conflicts diff KEY [--at TIMESTAMP]`: unified diff of the saved version vs the local file.
- `conflicts restore KEY [--at TIMESTAMP]`: first saves the current local file as a new
  conflict entry (so a restore can itself be undone), then copies the saved version into
  place; the next sync publishes it.
- `conflicts clear [--older-than DAYS]`.
`Engine.key_to_path` becomes public (maps a repo key to its local path).

## 3 (delivered last). Safe deletions

### Problem
A file deleted on one device is restored on the next sync.

### Decision table (config files; sessions are never deleted)
`l` = local view hash, `r` = repo hash, `b` = hash at last successful sync.
| Situation | Action |
|---|---|
| local missing, `b` known, `r == b` (remote unchanged) | **delete from repo** (the user deleted it; git history keeps it) |
| local missing, `r != b` or `b` unknown | pull (edit wins over delete; new files arrive) |
| repo missing, `b` known, `l == b` (local unchanged) | **move local file to trash**, forget `b` |
| repo missing, `l != b` or `b` unknown | push (edit wins over delete; new local files go up) |
Rule of thumb: **an edit always beats a deletion.**

### Safeguards
- **Trash, never unlink:** a deletion arriving from another device moves the local file to
  `~/.orca-sync/trash/<YYYYmmdd-HHMMSS>/<key>`. Remote-side deletions stay recoverable
  through the sync repo's git history.
- **Missing home folder:** if an agent's home folder does not exist (unmounted drive,
  wrong user), no deletion is derived for its files.
- **Mass-deletion guard:** more than `max(10, 20% of tracked files)` deletions in one run
  are all blocked and reported ("mass deletion blocked: N files"); `sync --allow-mass-delete`
  overrides for one run.
- Engines created without a trash directory behave exactly as today (no deletions).
- Dry-run reports deletions without applying them.

### Trash commands
`trash list`, `trash restore KEY [--at TIMESTAMP]` (puts the file back; the next sync
treats it as a new local file and republishes it), `trash purge [--older-than DAYS]`.
Entries older than 30 days are purged automatically after each real config sync.

## Components
| Unit | Purpose |
|---|---|
| `lock.py` | `acquire_singleton(path)` context manager |
| `logfile.py` | size-capped append logger |
| `autostart.py` | content generators, `install/uninstall/status`, runner injection |
| `setup_cmd.py` | the `setup` orchestration |
| `status.py` | `status.json` read/write, `status` report |
| `conflicts.py` | list/diff/restore/clear |
| `trash.py` | list/restore/purge |
| `engine.py` (modified) | decision table, deferred deletions, guard, public `key_to_path` |
| `sync.py`, `watch.py`, `cli.py` (modified) | wiring, new commands |

## Testing
Unit tests for every pure function; lock test acquiring twice; autostart tests with a fake
runner and temp directories (no real startup entries are created by tests); engine tests for
each row of the decision table, the guard, the missing-home rule and dry-run; two-device
integration tests (delete on A reaches B's trash; edit-beats-delete both ways); CI matrix
unchanged. A manual smoke test of `autostart install/uninstall` on this Windows machine
is part of delivery (it creates and then removes one file in the Startup folder).

## Risks
- Deletion propagation is the most dangerous feature in the tool; it ships last, behind the
  guard, with git history and the trash as safety nets.
- Startup mechanisms are OS-specific; macOS and Linux paths are covered by generated-file
  tests and CI but cannot be exercised for real on this machine.
- `status` ages and device list depend on Syncthing delivering the exchange folder.

## Out of scope
GUI/tray notifications, deletion of sessions, encryption of the repo, scheduled health
alerts (separate ideas from the earlier list).
