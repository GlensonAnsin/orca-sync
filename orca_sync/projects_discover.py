"""Find project folders the user's agents already know about. Read-only."""
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .sessions.adapters import CodexSessions
from .sync import detect_remote

_SLUG = re.compile(r"[^A-Za-z0-9._-]+")
_CODEX_TABLE = re.compile(r"""^\s*\[projects\.(?:'([^']*)'|"((?:[^"\\]|\\.)*)")\]""")
_CREDS = re.compile(r"(https?://)[^@/\s]+@")
_DRIVE_ONLY = re.compile(r"^[A-Za-z]:$")


@dataclass
class Candidate:
    id: str
    path: str
    remote: str
    sources: list = field(default_factory=list)
    registered: bool = False
    excluded: bool = False
    nested_in: str = ""


def _norm(path: str) -> str:
    return str(path).replace("\\", "/").rstrip("/")


def _key(path: str) -> str:
    n = _norm(path)
    return n.lower() if re.match(r"^[A-Za-z]:", n) else n


def claude_json_paths(claude_home) -> list:
    for f in (Path(claude_home) / ".claude.json", Path(claude_home).parent / ".claude.json"):
        if f.is_file():
            try:
                return list((json.loads(f.read_text(encoding="utf-8")).get("projects") or {}).keys())
            except (OSError, ValueError):
                return []
    return []


def claude_session_paths(claude_home, per_dir=40) -> list:
    """Folders Claude has actually been used in, read from each session's recorded cwd."""
    base = Path(claude_home) / "projects"
    out = []
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir()):
        if not d.is_dir():
            continue
        files = sorted(d.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)[:3]
        for f in files:
            cwd = ""
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh):
                        if i >= per_dir:
                            break
                        if '"cwd"' in line:
                            try:
                                cwd = json.loads(line).get("cwd") or ""
                            except ValueError:
                                cwd = ""
                            if cwd:
                                break
            except OSError:
                continue
            if cwd:
                out.append(cwd)
                break
    return out


def codex_paths(codex_home) -> list:
    out = []
    home = Path(codex_home)
    cfg = home / "config.toml"
    if cfg.is_file():
        for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _CODEX_TABLE.match(line)
            if not m:
                continue
            if m.group(1) is not None:
                out.append(m.group(1))
            else:
                try:
                    out.append(json.loads('"' + m.group(2) + '"'))
                except ValueError:
                    out.append(m.group(2))
    base = home / "sessions"
    if base.is_dir():
        for i, f in enumerate(sorted(base.rglob("rollout-*.jsonl"))):
            if i >= 500:
                break
            cwd = CodexSessions._first_cwd(f)
            if cwd:
                out.append(cwd)
    return out


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-") or "project"


def discover(paths, manifest, device, home=None) -> list:
    home_key = _key(str(home if home is not None else Path.home()))
    found: dict = {}

    def add(raw, source):
        if not isinstance(raw, str) or not raw.strip():
            return
        n = _norm(raw)
        e = found.setdefault(_key(n), {"path": n, "sources": set()})
        e["sources"].add(source)

    for p in claude_json_paths(paths.claude_home):
        add(p, "claude")
    for p in claude_session_paths(paths.claude_home):
        add(p, "claude")
    for p in codex_paths(paths.codex):
        add(p, "codex")

    registered = {_key(device.local_path(p)): p.id for p in manifest.projects}
    used = {p.id for p in manifest.projects}
    entries = []
    for k, e in found.items():
        n = e["path"]
        if k == home_key or n in ("", "/") or _DRIVE_ONLY.match(n) or not os.path.isdir(n):
            continue
        entries.append((k, e))
    entries.sort(key=lambda kv: kv[1]["path"].lower())

    from collections import Counter
    dup = Counter(_slug(Path(e["path"]).name) for k, e in entries if k not in registered)
    cands = []
    for k, e in entries:
        n = e["path"]
        if k in registered:
            cid = registered[k]
        else:
            base = _slug(Path(n).name)
            cid = base
            if cid in used or dup[base] > 1:
                cid = _slug(f"{Path(n).parent.name}-{base}")
            i = 2
            while cid in used:
                cid = f"{_slug(f'{Path(n).parent.name}-{base}')}-{i}"
                i += 1
            used.add(cid)
        remote = _CREDS.sub(r"\1", detect_remote(n))
        cands.append(Candidate(cid, n, remote, sorted(e["sources"]), k in registered, cid in (device.exclude or [])))

    for c in cands:
        ck = _key(c.path)
        parents = [o for o in cands if o is not c and ck.startswith(_key(o.path) + "/")]
        if parents:
            c.nested_in = max(parents, key=lambda o: len(o.path)).id
    return cands


def format_candidates(cands) -> list:
    lines = []
    for c in cands:
        tags = ["registered" if c.registered else "new"]
        if c.excluded:
            tags.append("excluded: kept on this device")
        if c.nested_in:
            tags.append(f"inside {c.nested_in}")
        lines.append(f"{c.id:<28} {c.path}  [{', '.join(tags)}; {'+'.join(c.sources)}]"
                     + (f"  {c.remote}" if c.remote else ""))
    return lines
