"""`orca_sync health`: is sync actually working?"""
import subprocess
from . import procs
import tempfile
import time
from dataclasses import dataclass

from . import status
from .sessions.common import read_json, write_json

WARN_CONFIG_H, FAIL_CONFIG_H = 6, 48
WARN_SESSIONS_H, FAIL_SESSIONS_H = 1, 24
WARN_DEVICE_DAYS = 3


@dataclass
class Check:
    name: str
    level: int       # 0 ok, 1 warn, 2 fail
    message: str


def _remote_probe(paths):
    if not (paths.repo / ".git").exists():
        return True, "no sync repo yet"
    try:
        r = procs.run(["git", "-C", str(paths.repo), "ls-remote", "--exit-code", "origin", "HEAD"],
                           capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"cannot reach the remote ({type(e).__name__})"
    return (True, "reachable") if r.returncode == 0 else (False, "remote did not answer")


def _write_probe(paths) -> bool:
    ex = paths.exchange
    if not ex.is_dir():
        return True
    try:
        with tempfile.NamedTemporaryFile(dir=ex, prefix=".health-", delete=True):
            pass
        return True
    except OSError:
        return False


def _age(h: float) -> str:
    return f"{h:.1f} h" if h < 48 else f"{h / 24:.1f} d"


def run_health(paths, now=None, remote_probe=None, write_probe=None, info=None) -> list:
    now = time.time() if now is None else now
    info = info or status.build_status(paths, now=now)
    checks = []
    checks.append(Check("watcher", 0 if info["watcher_running"] else 1,
                        "running" if info["watcher_running"] else
                        "not running" + ("" if info["autostart_installed"] else " (autostart not installed)")))
    cfg = info.get("config")
    if not cfg:
        checks.append(Check("config sync", 1, "never synced"))
    else:
        h = (now - cfg["at"]) / 3600
        lvl = 2 if h > FAIL_CONFIG_H else 1 if h > WARN_CONFIG_H else 0
        checks.append(Check("config sync", lvl, f"last sync {_age(h)} ago"))
    ses = info.get("sessions")
    if not ses or "at" not in ses:
        checks.append(Check("session sync", 0, "no session sync yet"))
    else:
        h = (now - ses["at"]) / 3600
        lvl = 2 if h > FAIL_SESSIONS_H else 1 if h > WARN_SESSIONS_H else 0
        checks.append(Check("session sync", lvl, f"last sync {_age(h)} ago"))
    for d in info.get("devices", []):
        last = d.get("last_export")
        if last is None:
            checks.append(Check(f"device {d['id']}", 1, "never exported"))
        else:
            days = (now - last) / 86400
            checks.append(Check(f"device {d['id']}", 1 if days > WARN_DEVICE_DAYS else 0,
                                f"last export {days:.1f} d ago"))
    ok, msg = (remote_probe or _remote_probe)(paths)
    checks.append(Check("sync remote", 0 if ok else 2, msg))
    writable = (write_probe or _write_probe)(paths)
    checks.append(Check("exchange folder", 0 if writable else 2, "writable" if writable else "not writable"))
    if info.get("conflicts"):
        checks.append(Check("conflicts", 1, f"{info['conflicts']} saved copy/copies to review"))
    blocked = (cfg or {}).get("blocked") or []
    if blocked:
        checks.append(Check("blocked files", 1, ", ".join(k for k, _ in blocked)))
    errs = [e for e in ((cfg or {}).get("error"), (ses or {}).get("error")) if e]
    if errs:
        checks.append(Check("errors", 2, "; ".join(errs)))
    return checks


def overall(checks) -> int:
    return max((c.level for c in checks), default=0)


def format_checks(checks) -> list:
    tag = {0: "[ok]  ", 1: "[warn]", 2: "[FAIL]"}
    return [f"{tag[c.level]} {c.name}: {c.message}" for c in checks]


def notify_if_needed(paths, checks, send_fn=None) -> bool:
    from . import notify
    send_fn = send_fn or notify.send
    data = read_json(paths.status_file)
    problems = [c for c in checks if c.level > 0]
    sig = "|".join(f"{c.name}:{c.level}" for c in problems)
    if not problems:
        if data.get("health_notified"):
            data["health_notified"] = ""
            write_json(paths.status_file, data)
        return False
    if data.get("health_notified") == sig:
        return False
    worst = max(c.level for c in problems)
    text = f"{'FAILING' if worst == 2 else 'Warning'}: " + "; ".join(f"{c.name} ({c.message})" for c in problems)
    if send_fn("orca-sync health", text[:240]):
        data["health_notified"] = sig
        write_json(paths.status_file, data)
        return True
    return False
