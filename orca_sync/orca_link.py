"""Show synced projects in Orca's sidebar, using Orca's own `orca repo add` command."""
import json
import os
import shutil

from . import procs
from .pathmap import Device, Manifest


def find_orca() -> str:
    return os.environ.get("ORCA_SYNC_ORCA") or shutil.which("orca") or ""


def _norm(path: str) -> str:
    return os.path.normpath(path).replace("\\", "/").rstrip("/").lower()


def _run(argv):
    r = procs.run(argv, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout, r.stderr


def link_projects(paths, dry_run=False, runner=None) -> dict:
    """Register every shared project folder that exists here and is not yet in Orca.

    Returns {"added": [...], "present": [...], "missing": [...], "failed": [(id, why)], "error": str}.
    """
    out = {"added": [], "present": [], "missing": [], "failed": [], "error": ""}
    exe = find_orca()
    if not exe:
        out["error"] = "the `orca` command was not found"
        return out
    run = runner or _run
    code, stdout, stderr = run([exe, "repo", "list", "--json"])
    if code != 0:
        out["error"] = "Orca is not running (open Orca, then run `python -m orca_sync orca-link`)"
        return out
    try:
        known = {_norm(r["path"]) for r in json.loads(stdout)["result"]["repos"]}
    except (ValueError, KeyError, TypeError):
        out["error"] = "could not read Orca's project list"
        return out
    device = Device.load(paths.device)
    for p in Manifest.load(paths.manifest).active(device).projects:
        path = device.local_path(p)
        if not os.path.isdir(path):
            out["missing"].append(p.id)
        elif _norm(path) in known:
            out["present"].append(p.id)
        elif dry_run:
            out["added"].append(p.id)
        else:
            kind = "git" if os.path.exists(os.path.join(path, ".git")) else "folder"
            code, _, err = run([exe, "repo", "add", "--path", path, "--kind", kind, "--json"])
            if code == 0:
                out["added"].append(p.id)
            else:
                lines = (err or "").strip().splitlines()
                out["failed"].append((p.id, lines[-1][:120] if lines else "failed"))
    return out


def describe(res: dict, dry_run=False) -> list:
    if res["error"]:
        return [f"Orca: {res['error']}"]
    verb = "Would add" if dry_run else "Added"
    lines = [f"Orca: {verb} {len(res['added'])} project(s) to the sidebar"
             + (": " + ", ".join(res["added"]) if res["added"] else "")
             + f" ({len(res['present'])} already there)."]
    if res["missing"]:
        lines.append("  not on this computer yet: " + ", ".join(res["missing"]))
    for pid, why in res["failed"]:
        lines.append(f"  could not add {pid}: {why}")
    return lines
