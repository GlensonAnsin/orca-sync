"""`orca_sync setup`: prerequisites, init, project registration, dry run, autostart."""
import re
import shutil
import sys

from .pathmap import Project
from .sync import add_project, clone_missing, detect_remote, init_repo, projects_to_clone, sync_once

_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def prerequisites(paths, remote) -> list:
    checks = [(shutil.which("git") is not None, "git is installed")]
    if remote and "github.com" in remote:
        checks.append((shutil.which("gh") is not None,
                       "gh CLI is installed (used to verify the repo is private)"))
    checks.append((True, f"python: {sys.executable}"))
    checks.append(((paths.exchange / ".stfolder").is_dir(),
                   "Syncthing is sharing the exchange folder (needed for sessions; can be done later)"))
    return checks


def parse_project(spec: str):
    if "=" not in spec:
        raise RuntimeError(f"--project must look like ID=PATH, got {spec!r}")
    pid, path = (s.strip() for s in spec.split("=", 1))
    if not _ID_RE.match(pid) or not path:
        raise RuntimeError(f"--project must look like ID=PATH (ID: letters, digits, . _ -), got {spec!r}")
    return pid, path


def run_setup(paths, *, remote="", projects=(), base_dir="", skip_private_check=False,
              autostart=True, yes=False, auto_projects=False, out=print, install_autostart=None, link_orca=None) -> int:
    out("Checking prerequisites:")
    for ok, msg in prerequisites(paths, remote):
        out(("  [ok]   " if ok else "  [todo] ") + msg)
    if not paths.device.exists():
        if not remote:
            raise RuntimeError("this device is not initialised: pass --remote <private repo URL>")
        init_repo(paths, remote, base_dir, check_private=not skip_private_check)
        out(f"Initialised {paths.root}")
    else:
        out("Already initialised.")
    for spec in projects:
        pid, path = parse_project(spec)
        add_project(paths, Project(pid, detect_remote(path)), path)
        out(f"Registered project {pid} -> {path}")
    if auto_projects:
        from .pathmap import Device, Manifest
        from .projects_discover import discover, format_candidates
        from .sync import add_projects
        found = [c for c in discover(paths, Manifest.load(paths.manifest), Device.load(paths.device))
                 if not c.registered and not c.excluded]
        for line in format_candidates(found):
            out("  found: " + line)
        if found:
            add_projects(paths, [(Project(c.id, c.remote), c.path) for c in found])
            out(f"Registered {len(found)} discovered project(s).")
        else:
            out("No new projects discovered.")
    rep = sync_once(paths, dry_run=True)
    out(f"Dry run: would push {len(rep.pushed)}, pull {len(rep.pulled)}, "
        f"conflicts {len(rep.conflicts)}, blocked {len(rep.blocked)}")
    for key, why in rep.blocked:
        out(f"  BLOCKED ({', '.join(why)}): {key}")
    todo = projects_to_clone(paths)
    if todo:
        out(("Will download" if yes else "Would download") + f" {len(todo)} project(s) from your other devices: "
            + ", ".join(p.id for p in todo))
    if yes:
        rep = sync_once(paths)
        out(f"Synced: pushed {len(rep.pushed)}, pulled {len(rep.pulled)}")
        cloned, failed = clone_missing(paths, strict=False)
        if cloned:
            out(f"Downloaded {len(cloned)} project(s): " + ", ".join(cloned))
            sync_once(paths)
        for pid, why in failed:
            out(f"  could not download {pid}: {why} (fix the problem, then run `bootstrap`)")
    else:
        out("Nothing was synced. Re-run with --yes to perform the first real sync.")
    if yes and link_orca is not None:
        for line in link_orca(paths):
            out(line)
    if autostart and install_autostart is not None:
        out(install_autostart(paths))
    out("Next: share the exchange folder in Syncthing on every device "
        f"({paths.exchange}), then run `python -m orca_sync doctor`.")
    return 0
