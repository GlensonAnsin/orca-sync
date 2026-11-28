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
