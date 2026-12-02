"""Hourly per-user scheduled run of `orca_sync health --notify`. No administrator rights."""
import subprocess
from . import procs
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from . import autostart

TASK_NAME = "orca-sync-health"
LABEL = "com.orca-sync.health"


@dataclass
class SchedPlan:
    system: str
    files: list = field(default_factory=list)         # [(Path, text)]
    install_cmds: list = field(default_factory=list)  # [(argv, must_succeed)]
    uninstall_cmds: list = field(default_factory=list)
    fallback: object = None                            # AutostartPlan used when schtasks refuses


def build_sched_plan(system, home, appdata, python, python_w, args, root, cwd, uid=0,
                     has_systemctl=True, loop_args=None) -> SchedPlan:
    home, root = Path(home), Path(root)
    if system == "windows":
        vbs = root / "health.vbs"
        startup = (Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
                   / "orca-sync-health.vbs")
        fallback = autostart.AutostartPlan(
            "windows", startup, autostart.windows_vbs(python_w, loop_args or args, cwd))
        tr = f'wscript.exe //B //nologo "{vbs}"'
        return SchedPlan(
            "windows", files=[(vbs, autostart.windows_vbs(python_w, args, cwd))],
            install_cmds=[(["schtasks", "/Create", "/F", "/SC", "HOURLY", "/TN", TASK_NAME, "/TR", tr], True)],
            uninstall_cmds=[["schtasks", "/Delete", "/F", "/TN", TASK_NAME]], fallback=fallback)
    if system == "darwin":
        path = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        domain = f"gui/{uid}"
        items = "".join(f"    <string>{escape(a)}</string>\n" for a in [python, *args])
        plist = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0">\n<dict>\n'
            f"  <key>Label</key><string>{LABEL}</string>\n  <key>ProgramArguments</key>\n  <array>\n{items}  </array>\n"
            f"  <key>WorkingDirectory</key><string>{escape(str(cwd))}</string>\n"
            "  <key>StartInterval</key><integer>3600</integer>\n</dict>\n</plist>\n")
        return SchedPlan(
            "darwin", files=[(path, plist)],
            install_cmds=[(["launchctl", "bootout", f"{domain}/{LABEL}"], False),
                          (["launchctl", "bootstrap", domain, str(path)], True)],
            uninstall_cmds=[["launchctl", "bootout", f"{domain}/{LABEL}"]])
    base = home / ".config" / "systemd" / "user"
    service = ("[Unit]\nDescription=orca-sync health check\n\n"
               f"[Service]\nType=oneshot\nWorkingDirectory=\"{cwd}\"\n"
               f"ExecStart={autostart._quoted(python, args)}\n")
    timer = ("[Unit]\nDescription=orca-sync hourly health check\n\n"
             "[Timer]\nOnCalendar=hourly\nPersistent=true\n\n[Install]\nWantedBy=timers.target\n")
    return SchedPlan(
        "linux", files=[(base / "orca-sync-health.service", service), (base / "orca-sync-health.timer", timer)],
        install_cmds=[(["systemctl", "--user", "daemon-reload"], True),
                      (["systemctl", "--user", "enable", "--now", "orca-sync-health.timer"], True)],
        uninstall_cmds=[["systemctl", "--user", "disable", "--now", "orca-sync-health.timer"]])


def _default_runner(argv) -> int:
    try:
        return procs.run(argv, capture_output=True).returncode
    except FileNotFoundError:
        return 127


def install(plan: SchedPlan, runner=None) -> str:
    runner = runner or _default_runner
    for path, text in plan.files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
    for argv, must in plan.install_cmds:
        if runner(argv) != 0:
            if plan.fallback is not None:
                autostart.install(plan.fallback, runner)
                return "fallback"
            if must:
                raise RuntimeError(f"command failed: {' '.join(argv)}")
    return "scheduled"


def uninstall(plan: SchedPlan, runner=None) -> bool:
    runner = runner or _default_runner
    for argv in plan.uninstall_cmds:
        runner(argv)
    removed = False
    for path, _ in plan.files:
        if path.is_file():
            path.unlink()
            removed = True
    if plan.fallback is not None and autostart.uninstall(plan.fallback, runner):
        removed = True
    return removed


def status(plan: SchedPlan) -> dict:
    files = all(p.is_file() for p, _ in plan.files)
    fb = plan.fallback is not None and plan.fallback.path.is_file()
    return {"installed": files or fb, "via": "startup loop" if fb and not files else "scheduler"}


def make_plan_for_paths(paths, system=None, home=None, appdata=None, python=None, python_w=None,
                        uid=None, has_systemctl=None, cwd=None) -> SchedPlan:
    import os
    import shutil
    import sys
    system = system or autostart.detect_system()
    python = python or sys.executable
    if python_w is None:
        cand = Path(python).with_name("pythonw.exe")
        python_w = str(cand) if cand.is_file() else python
    appdata = appdata or os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    uid = uid if uid is not None else (os.getuid() if hasattr(os, "getuid") else 0)
    if has_systemctl is None:
        has_systemctl = shutil.which("systemctl") is not None
    args = autostart.cli_args(paths.root, paths.claude_home, paths.exchange_dir, paths.codex_home,
                              ["health", "--notify"])
    loop = autostart.cli_args(paths.root, paths.claude_home, paths.exchange_dir, paths.codex_home,
                              ["health", "--loop", "--notify"])
    return build_sched_plan(system, home or Path.home(), appdata, python, python_w, args, paths.root,
                            str(cwd or autostart.package_dir()), uid=uid, has_systemctl=has_systemctl,
                            loop_args=loop)
