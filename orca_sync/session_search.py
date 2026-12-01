"""Search conversation text across this device and the other devices' exchange folders. Local only."""
import json
import re
import time
from dataclasses import dataclass

from .pathmap import Device, Manifest, PathMapper
from .sessions.adapters import _UUID_TAIL, CodexSessions
from .sessions.common import iter_lines


@dataclass
class Hit:
    agent: str
    project: str
    session_id: str
    devices: list
    timestamp: str
    role: str
    snippet: str
    source: str = ""


def messages(agent: str, obj) -> list:
    """[(role, text)] for the message-bearing parts of one session line."""
    out = []
    if not isinstance(obj, dict):
        return out
    if agent == "claude":
        if obj.get("type") in ("user", "assistant"):
            content = (obj.get("message") or {}).get("content")
            if isinstance(content, str):
                out.append((obj["type"], content))
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                        out.append((obj["type"], part["text"]))
    elif agent == "codex":
        p = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
        if obj.get("type") == "response_item" and p.get("type") == "message":
            for part in p.get("content") or []:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    out.append((p.get("role", "?"), part["text"]))
        elif obj.get("type") == "event_msg" and p.get("type") == "user_message" and isinstance(p.get("message"), str):
            out.append(("user", p["message"]))
    return out


def _snippet(text: str, m, context: int) -> str:
    a, b = max(0, m.start() - context), min(len(text), m.end() + context)
    s = re.sub(r"\s+", " ", text[a:b]).strip()
    return ("…" if a else "") + s + ("…" if b < len(text) else "")


def _sources(paths, device_id, mapper):
    """Yield (agent, project, session_id, device, file); Codex local files come as (file, cwd)."""
    projects = paths.claude_home / "projects"
    if projects.is_dir():
        for d in sorted(p for p in projects.iterdir() if p.is_dir()):
            pid = mapper.id_for_encoded(d.name) or d.name
            for f in sorted(d.glob("*.jsonl")):
                yield "claude", pid, f.stem, device_id, f
    base = paths.codex / "sessions"
    if base.is_dir():
        for f in sorted(base.rglob("rollout-*.jsonl")):
            m = _UUID_TAIL.search(f.name)
            if m:
                yield "codex", "?", m.group(1), device_id, (f, CodexSessions._first_cwd(f))
    ex = paths.exchange
    if ex.is_dir():
        for dev in sorted(p for p in ex.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != device_id):
            for adir in sorted(p for p in dev.iterdir() if p.is_dir()):
                if adir.name not in ("claude", "codex"):
                    continue
                for pdir in sorted(p for p in adir.iterdir() if p.is_dir()):
                    files = pdir.glob("*.jsonl") if adir.name == "claude" else pdir.rglob("*.jsonl")
                    for f in sorted(files):
                        m = _UUID_TAIL.search(f.name)
                        sid = f.stem if adir.name == "claude" else (m.group(1) if m else f.stem)
                        yield adir.name, pdir.name, sid, dev.name, f


def _norm(p: str) -> str:
    return p.replace("\\", "/").lower().rstrip("/")


def search(paths, query: str, regex=False, agent=None, project=None, since_days=None,
           limit=50, context=80, now=None) -> list:
    now = time.time() if now is None else now
    try:
        rx = re.compile(query if regex else re.escape(query), re.IGNORECASE)
    except re.error as e:
        raise RuntimeError(f"bad regular expression: {e}")
    device = Device.load(paths.device) if paths.device.is_file() else Device("", {})
    manifest = Manifest.load(paths.manifest)
    mapper = PathMapper(manifest, device)
    device_id = device.device_id or "this device"
    needle = None if regex else query.lower().encode()
    roots = [(p.id, _norm(device.local_path(p))) for p in manifest.projects]

    # pass 1: which devices hold which session, and the first (preferred) file for each
    holders: dict = {}
    chosen: dict = {}
    for ag, pid, sid, dev, f in _sources(paths, device_id, mapper):
        if isinstance(f, tuple):
            f, cwd = f
            if cwd:
                c = _norm(cwd)
                best = [(len(r), i) for i, r in roots if c == r or c.startswith(r + "/")]
                if best:
                    pid = max(best)[1]
        key = (ag, sid)
        holders.setdefault(key, [])
        if dev not in holders[key]:
            holders[key].append(dev)
        if key not in chosen:
            chosen[key] = (pid, f)

    hits = []
    for (ag, sid), (pid, f) in chosen.items():
        if agent and ag != agent:
            continue
        if project and pid != project:
            continue
        if since_days is not None and now - f.stat().st_mtime > since_days * 86400:
            continue
        for line in iter_lines(f):
            if needle is not None and needle not in line.lower():
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            for role, text in messages(ag, obj):
                m = rx.search(text)
                if m:
                    hits.append(Hit(ag, pid, sid, list(holders[(ag, sid)]), str(obj.get("timestamp", "")),
                                    role, _snippet(text, m, context), str(f)))
                    if len(hits) >= limit:
                        return hits
    return hits


def format_hits(hits) -> list:
    return [f"[{h.agent}] {h.project} {h.session_id[:8]} {h.timestamp} ({', '.join(h.devices)}) "
            f"{h.role}: {h.snippet}" for h in hits]
