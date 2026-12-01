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

## Cross-OS notes
- Project IDs and git URLs are shared; local clone locations are per device (`device.json`, never synced).
- Files are stored byte for byte (`core.autocrlf=false`, `.gitattributes` with `* -text`).
- Scripts starting with `#!` are made executable when synced onto macOS/Linux.
- Skills or hooks that hard-code Windows paths or PowerShell commands will not work on other systems; sync cannot fix that.
- Tested in CI on Windows, Ubuntu and macOS (`.github/workflows/test.yml`).

## Notes
- Only an allowlist is synced; credentials/keys are never included, and a secret scan blocks pushes.
- Deleted files are not propagated yet. Conflicts: local wins, other version kept in `~\.orca-sync\conflicts`.
- Tests: `python -m unittest discover -s tests -v`
