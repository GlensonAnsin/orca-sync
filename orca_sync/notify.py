"""OS-native desktop notifications. Never fatal."""
import subprocess
from . import procs
import time
from xml.sax.saxutils import escape as xml_escape

from . import autostart, status
from .sessions.common import read_json, write_json

_AUMID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def _ps(s: str) -> str:
    return s.replace("'", "''")


def toast_command(system: str, title: str, message: str) -> list:
    if system == "windows":
        xml = ('<toast><visual><binding template="ToastText02">'
               f'<text id="1">{xml_escape(title)}</text><text id="2">{xml_escape(message)}</text>'
               "</binding></visual></toast>")
        script = (
            "$ErrorActionPreference='Stop';"
            "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]|Out-Null;"
            "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime]|Out-Null;"
            "$x=New-Object Windows.Data.Xml.Dom.XmlDocument;"
            f"$x.LoadXml('{_ps(xml)}');"
            "$n=[Windows.UI.Notifications.ToastNotification]::new($x);"
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_ps(_AUMID)}').Show($n)")
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    if system == "darwin":
        def q(s):
            return s.replace("\\", "\\\\").replace('"', '\\"')
        return ["osascript", "-e", f'display notification "{q(message)}" with title "{q(title)}"']
    return ["notify-send", title, message]


def _default_runner(argv) -> int:
    return procs.run(argv, capture_output=True, timeout=15).returncode


def send(title: str, message: str, system=None, runner=None) -> bool:
    try:
        argv = toast_command(system or autostart.detect_system(), title, message)
        return (runner or _default_runner)(argv) == 0
    except (OSError, subprocess.SubprocessError):
        return False


def attention_items(info: dict) -> dict:
    items = {}
    cfg, ses = info.get("config") or {}, info.get("sessions") or {}
    err = cfg.get("error") or ses.get("error")
    if err:
        items["error"] = err
    if cfg.get("blocked"):
        items["blocked"] = ",".join(sorted(k for k, _ in cfg["blocked"]))
    if info.get("conflicts"):
        items["conflicts"] = str(info["conflicts"])
    if info.get("forks"):
        items["forks"] = str(info["forks"])
    return items


_MESSAGES = {
    "error": "Sync error: {sig}",
    "blocked": "A file was blocked (looks like a secret): {sig}",
    "conflicts": "{sig} saved conflict copy/copies need review (`orca_sync conflicts list`)",
    "forks": "{sig} session(s) were forked because two devices changed the same session",
}


def notify_new(paths, info: dict, send_fn=None, now=None, min_interval: int = 600) -> list:
    send_fn = send_fn or send
    now = time.time() if now is None else now
    data = read_json(paths.status_file)
    notified = data.get("notified", {})
    items = attention_items(info)
    sent = []
    for kind in list(notified):
        if kind not in items:
            del notified[kind]                     # resolved: a recurrence will announce again
    for kind, sig in items.items():
        prev = notified.get(kind)
        if prev and (prev["sig"] == sig or now - prev["at"] < min_interval):
            continue
        if send_fn("orca-sync", _MESSAGES[kind].format(sig=sig)):
            notified[kind] = {"sig": sig, "at": now}
            sent.append(kind)
    data["notified"] = notified
    write_json(paths.status_file, data)
    return sent


def default_notifier(paths) -> list:
    from .pathmap import Device
    if not paths.device.is_file() or not Device.load(paths.device).notify:
        return []
    info = status.build_status(paths, autostart_installed=False)
    return notify_new(paths, info)
