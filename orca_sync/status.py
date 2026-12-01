"""status.json bookkeeping and the `status` report."""
import time
from pathlib import Path

from .sessions.common import read_json, write_json


def _load(paths) -> dict:
    return read_json(paths.status_file)


def _save(paths, data: dict) -> None:
    write_json(paths.status_file, data)


def record_config(paths, rep) -> None:
    data = _load(paths)
    data["config"] = {
        "at": time.time(), "pushed": len(rep.pushed), "pulled": len(rep.pulled),
        "deleted": len(getattr(rep, "deleted", [])), "trashed": len(getattr(rep, "trashed", [])),
        "conflicts": len(rep.conflicts),
        "blocked": [[k, list(w)] for k, w in rep.blocked], "error": ""}
    _save(paths, data)


def record_sessions(paths, exp, imp) -> None:
    data = _load(paths)
    data["sessions"] = {
        "at": time.time(), "exported": len(exp.exported), "created": len(imp.created),
        "extended": len(imp.extended), "forked": len(imp.forked), "error": ""}
    _save(paths, data)


def record_error(paths, section: str, message: str) -> None:
    data = _load(paths)
    data[section] = {**data.get(section, {}), "error": message, "error_at": time.time()}
    _save(paths, data)


def _count_files(root) -> int:
    root = Path(root)
    return sum(1 for p in root.rglob("*") if p.is_file()) if root.is_dir() else 0


def build_status(paths, now=None, autostart_installed=None) -> dict:
    from . import autostart
    from .lock import is_running
    from .pathmap import Device
    now = time.time() if now is None else now
    data = _load(paths)
    device_id = Device.load(paths.device).device_id if paths.device.is_file() else ""
    if autostart_installed is None:
        autostart_installed = autostart.status(autostart.make_plan_for_paths(paths))["installed"]
    devices = []
    ex = paths.exchange
    if ex.is_dir():
        for d in sorted(ex.iterdir()):
            if d.is_dir() and not d.name.startswith(".") and d.name != device_id:
                man = d / ".manifest.json"
                devices.append({"id": d.name,
                                "last_export": man.stat().st_mtime if man.is_file() else None})
    return {"now": now, "device_id": device_id,
            "watcher_running": is_running(paths.lock_file),
            "autostart_installed": bool(autostart_installed),
            "config": data.get("config"), "sessions": data.get("sessions"),
            "devices": devices, "conflicts": _count_files(paths.conflicts),
            "forks": len(read_json(paths.import_state).get("forks", {})),
            "trash": _count_files(paths.trash_dir)}


def needs_attention(info: dict) -> bool:
    cfg, ses = info.get("config") or {}, info.get("sessions") or {}
    return bool(cfg.get("error") or ses.get("error") or cfg.get("blocked") or info.get("conflicts"))


def _ago(seconds: float) -> str:
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    return f"{int(seconds // 86400)} d ago"


def format_status(info: dict) -> list:
    now = info["now"]
    cfg, ses = info.get("config"), info.get("sessions")
    lines = [f"Device: {info['device_id'] or '(not initialised)'}",
             f"Watcher: {'running' if info['watcher_running'] else 'not running'}",
             f"Autostart: {'installed' if info['autostart_installed'] else 'not installed'}"]
    if cfg:
        lines.append(f"Config sync: {_ago(now - cfg['at'])} (pushed {cfg['pushed']}, pulled {cfg['pulled']}, "
                     f"deleted {cfg.get('deleted', 0)}, trashed {cfg.get('trashed', 0)}, "
                     f"conflicts {cfg['conflicts']})")
    else:
        lines.append("Config sync: never")
    if ses and "at" in ses:
        lines.append(f"Session sync: {_ago(now - ses['at'])} (exported {ses['exported']}, "
                     f"created {ses['created']}, extended {ses['extended']}, forked {ses['forked']})")
    else:
        lines.append("Session sync: never")
    if info["devices"]:
        for d in info["devices"]:
            seen = _ago(now - d["last_export"]) if d["last_export"] else "never exported"
            lines.append(f"Other device {d['id']}: last export {seen}")
    else:
        lines.append("Other devices: none seen in the exchange folder")
    todo = []
    for section, label in ((cfg, "config sync"), (ses, "session sync")):
        if section and section.get("error"):
            todo.append(f"{label} error: {section['error']}")
    for key, why in (cfg or {}).get("blocked", []):
        todo.append(f"blocked ({', '.join(why)}): {key}")
    if info["conflicts"]:
        todo.append(f"{info['conflicts']} saved conflict copy/copies (run `conflicts list`)")
    if todo:
        lines.append("Needs attention:")
        lines += [f"  - {t}" for t in todo]
    lines.append(f"Info: {info['forks']} forked session(s), {info['trash']} file(s) in trash")
    return lines


def check_pending(paths) -> list:
    from .sessions.run import sessions_sync
    from .sync import sync_once
    rep = sync_once(paths, dry_run=True)
    exp, imp = sessions_sync(paths, dry_run=True)
    return [f"Pending config: push {len(rep.pushed)}, pull {len(rep.pulled)}, "
            f"delete {len(getattr(rep, 'deleted', []))}, trash {len(getattr(rep, 'trashed', []))}",
            f"Pending sessions: export {len(exp.exported)}, "
            f"import {len(imp.created) + len(imp.extended) + len(imp.forked)}"]
