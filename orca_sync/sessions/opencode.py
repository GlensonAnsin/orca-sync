"""OpenCode sessions through its own `session export` / `session import` commands. Create-only.
opencode.db is never opened; `session delete` is never used."""
import json
import os
import shlex
import shutil
import subprocess
from .. import procs
import time
from pathlib import Path

from .common import read_json, write_atomic, write_json
from .export import ExportReport
from .importer import ImportReport
from .pathrewrite import PLACEHOLDER, localise_path, normalise_path


def find_command():
    env = os.environ.get("ORCA_SYNC_OPENCODE")
    if env:
        parts = shlex.split(env, posix=(os.name != "nt"))
        if os.name == "nt":                  # non-POSIX splitting keeps the surrounding quotes
            parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
        return parts
    exe = shutil.which("opencode")
    return [exe] if exe else None


class Client:
    def __init__(self, argv_prefix, env=None, runner=None):
        self.prefix = list(argv_prefix)
        self.env = env
        self.runner = runner or self._run

    def _run(self, argv, cwd):
        try:
            r = procs.run(argv, cwd=cwd, env=self.env, capture_output=True, timeout=120)
            return r.returncode, r.stdout, r.stderr
        except (OSError, subprocess.TimeoutExpired) as e:
            return 127, b"", str(e).encode()

    def list_sessions(self, cwd) -> list:
        rc, out, _ = self.runner([*self.prefix, "session", "list", "--format", "json", "-n", "1000"], cwd)
        if rc != 0:
            return []
        try:
            data = json.loads(out.decode("utf-8", "replace") or "[]")
        except ValueError:
            return []
        return data if isinstance(data, list) else []

    def export(self, sid, cwd):
        rc, out, _ = self.runner([*self.prefix, "session", "export", sid], cwd)
        if rc != 0:
            return None
        try:
            return json.loads(out.decode("utf-8"))
        except ValueError:
            return None

    def import_doc(self, path, directory) -> str:
        rc, out, _ = self.runner([*self.prefix, "session", "import", "--directory", str(directory), str(path)], directory)
        text = out.decode("utf-8", "replace")
        if rc == 0 and "already exists" in text:
            return "exists"
        return "imported" if rc == 0 else "error"


def _updated_s(d: dict) -> float:
    t = ((d.get("info") or {}).get("time") or {}).get("updated")
    return t / 1000.0 if isinstance(t, (int, float)) else 0.0


def export_opencode(client, exchange, tmp_dir, device_id, manifest, device, max_age_days=60,
                    quiet_secs=30, now=None, dry_run=False) -> ExportReport:
    now = time.time() if now is None else now
    rep = ExportReport()
    out_root = Path(exchange) / device_id
    man_path = out_root / ".manifest.json"
    sigs = read_json(man_path)
    for project in manifest.projects:
        root = device.local_path(project)
        if not os.path.isdir(root):
            continue
        for item in client.list_sessions(root):
            sid = item.get("id") if isinstance(item, dict) else None
            key = f"opencode/{project.id}/{sid}.json"
            if not sid or key in sigs:
                continue                                   # create-only: exported once, never again
            d = client.export(sid, root)
            if d is None:
                continue
            age = now - _updated_s(d)
            if age > max_age_days * 86400:
                rep.skipped_old += 1
                continue
            if age < quiet_secs:
                rep.skipped_live.append(f"{sid}.json")
                continue
            rep.exported.append(key)
            if dry_run:
                continue
            loc = (d.get("info") or {}).get("location") or {}
            if isinstance(loc.get("directory"), str):
                loc["directory"] = normalise_path(loc["directory"], root)
            payload = json.dumps(d, ensure_ascii=False).encode("utf-8")
            write_atomic(tmp_dir, out_root / "opencode" / project.id / f"{sid}.json", [payload])
            sigs[key] = len(payload)
    if not dry_run and sigs:
        write_json(man_path, sigs)
    return rep


def import_opencode(client, exchange, tmp_dir, own_device_id, manifest, device, state_path,
                    dry_run=False) -> ImportReport:
    rep = ImportReport()
    exchange = Path(exchange)
    if not exchange.is_dir():
        return rep
    state = read_json(state_path)
    seen = state.setdefault("opencode_seen", {})
    for dev_dir in sorted(p for p in exchange.iterdir() if p.is_dir() and not p.name.startswith(".")
                          and p.name != own_device_id):
        adir = dev_dir / "opencode"
        if not adir.is_dir():
            continue
        for pdir in sorted(p for p in adir.iterdir() if p.is_dir()):
            project = manifest.get(pdir.name)
            if project is None:
                rep.skipped_unknown.append(pdir.name)
                continue
            root = device.local_path(project)
            for f in sorted(pdir.glob("*.json")):
                key = f"{dev_dir.name}/opencode/{pdir.name}/{f.name}"
                if key in seen:
                    continue
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except ValueError:
                    rep.errors.append(key)
                    continue
                sid = (d.get("info") or {}).get("id")
                loc = (d.get("info") or {}).get("location") or {}
                directory = localise_path(loc.get("directory", PLACEHOLDER), root) if isinstance(loc.get("directory"), str) else root
                if not os.path.isdir(directory):
                    directory = root
                if not os.path.isdir(directory):
                    rep.errors.append(key)
                    continue
                present = {i.get("id") for i in client.list_sessions(directory) if isinstance(i, dict)}
                if sid in present:
                    if not dry_run:
                        seen[key] = 1
                    continue
                if dry_run:
                    rep.created.append(key)
                    continue
                loc["directory"] = directory
                tmp = Path(tmp_dir) / f"opencode-{f.stem}.json"
                tmp.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
                try:
                    result = client.import_doc(tmp, directory)
                finally:
                    tmp.unlink(missing_ok=True)
                if result == "imported":
                    rep.created.append(key)
                    seen[key] = 1
                elif result == "exists":
                    seen[key] = 1
                else:
                    rep.errors.append(key)
    if not dry_run:
        write_json(state_path, state)
    return rep
