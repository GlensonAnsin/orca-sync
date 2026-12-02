"""Per-user autostart for `orca_sync watch`. No administrator rights."""
import os
import platform
import shlex
import shutil
import subprocess
from . import procs
import sys
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

LABEL = "com.orca-sync.watch"


def watch_args(root, claude_home, exchange_dir, codex_home, log_file) -> list:
    args = ["-m", "orca_sync", "--root", str(root), "--claude-home", str(claude_home)]
    if exchange_dir:
        args += ["--exchange", str(exchange_dir)]
    if codex_home:
        args += ["--codex-home", str(codex_home)]
    return args + ["watch", "--log-file", str(log_file)]


def cli_args(root, claude_home, exchange_dir, codex_home, tail) -> list:
    args = ["-m", "orca_sync", "--root", str(root), "--claude-home", str(claude_home)]
    if exchange_dir:
        args += ["--exchange", str(exchange_dir)]
    if codex_home:
        args += ["--codex-home", str(codex_home)]
    return args + list(tail)


def package_dir() -> Path:
    """Folder that contains the orca_sync package; launchers start there so `-m orca_sync` resolves."""
    return Path(__file__).resolve().parent.parent


def windows_vbs(python_w: str, args: list, cwd=None) -> str:
    parts = " ".join('""' + p + '""' for p in [python_w, *args])
    lines = ['Set sh = CreateObject("WScript.Shell")']
    if cwd:
        lines.append('sh.CurrentDirectory = "' + str(cwd) + '"')
    lines.append('sh.Run "' + parts + '", 0, False')
    return "\r\n".join(lines) + "\r\n"


def launchd_plist(python: str, args: list, log_path: str, cwd=None) -> str:
    workdir = (f"  <key>WorkingDirectory</key><string>{escape(str(cwd))}</string>\n"
               if cwd else "")
    items = "".join(f"    <string>{escape(a)}</string>\n" for a in [python, *args])
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n<dict>\n'
        f"  <key>Label</key><string>{LABEL}</string>\n"
        "  <key>ProgramArguments</key>\n  <array>\n"
        f"{items}  </array>\n"
        f"{workdir}"
        "  <key>RunAtLoad</key><true/>\n"
        "  <key>KeepAlive</key><true/>\n"
        f"  <key>StandardOutPath</key><string>{escape(log_path)}</string>\n"
        f"  <key>StandardErrorPath</key><string>{escape(log_path)}</string>\n"
        "</dict>\n</plist>\n")


def _quoted(python: str, args: list) -> str:
    return " ".join(shlex.quote(a) for a in [python, *args])


def systemd_unit(python: str, args: list, cwd=None) -> str:
    wd = f'WorkingDirectory="{cwd}"\n' if cwd else ""
    return ("[Unit]\nDescription=orca-sync watcher\n\n"
            f"[Service]\n{wd}ExecStart={_quoted(python, args)}\nRestart=on-failure\nRestartSec=30\n\n"
            "[Install]\nWantedBy=default.target\n")


def xdg_desktop(python: str, args: list, cwd=None) -> str:
    path = f"Path={cwd}\n" if cwd else ""
    return ("[Desktop Entry]\nType=Application\nName=orca-sync\n"
            f"{path}Exec={_quoted(python, args)}\nX-GNOME-Autostart-enabled=true\n")


@dataclass
class AutostartPlan:
    system: str
    path: Path
    content: str
    post_install: list = field(default_factory=list)    # [(argv, must_succeed)]
    pre_uninstall: list = field(default_factory=list)   # [argv] (failures ignored)


def build_plan(system, home, appdata, python, python_w, args, log_path, uid=0,
               has_systemctl=True, cwd=None) -> AutostartPlan:
    home = Path(home)
    if system == "windows":
        path = (Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
                / "Startup" / "orca-sync.vbs")
        return AutostartPlan(system, path, windows_vbs(python_w, args, cwd))
    if system == "darwin":
        path = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        domain = f"gui/{uid}"
        return AutostartPlan(
            system, path, launchd_plist(python, args, log_path, cwd),
            post_install=[(["launchctl", "bootout", f"{domain}/{LABEL}"], False),
                          (["launchctl", "bootstrap", domain, str(path)], True)],
            pre_uninstall=[["launchctl", "bootout", f"{domain}/{LABEL}"]])
    if has_systemctl:
        path = home / ".config" / "systemd" / "user" / "orca-sync.service"
        return AutostartPlan(
            system, path, systemd_unit(python, args, cwd),
            post_install=[(["systemctl", "--user", "daemon-reload"], True),
                          (["systemctl", "--user", "enable", "--now", "orca-sync.service"], True)],
            pre_uninstall=[["systemctl", "--user", "disable", "--now", "orca-sync.service"]])
    path = home / ".config" / "autostart" / "orca-sync.desktop"
    return AutostartPlan(system, path, xdg_desktop(python, args, cwd))


def _default_runner(argv) -> int:
    try:
        return procs.run(argv, capture_output=True).returncode
    except FileNotFoundError:
        return 127


def install(plan: AutostartPlan, runner=None) -> None:
    runner = runner or _default_runner
    plan.path.parent.mkdir(parents=True, exist_ok=True)
    plan.path.write_text(plan.content, encoding="utf-8", newline="")
    for argv, must in plan.post_install:
        if runner(argv) != 0 and must:
            raise RuntimeError(f"command failed: {' '.join(argv)}")


def uninstall(plan: AutostartPlan, runner=None) -> bool:
    runner = runner or _default_runner
    for argv in plan.pre_uninstall:
        runner(argv)
    if plan.path.is_file():
        plan.path.unlink()
        return True
    return False


def status(plan: AutostartPlan) -> dict:
    installed = plan.path.is_file()
    current = installed and plan.path.read_bytes().decode("utf-8") == plan.content
    return {"installed": installed, "path": str(plan.path), "current": current}


def detect_system() -> str:
    return {"Windows": "windows", "Darwin": "darwin"}.get(platform.system(), "linux")


def make_plan_for_paths(paths, system=None, home=None, appdata=None, python=None,
                        python_w=None, uid=None, has_systemctl=None, cwd=None) -> AutostartPlan:
    system = system or detect_system()
    python = python or sys.executable
    if python_w is None:
        cand = Path(python).with_name("pythonw.exe")
        python_w = str(cand) if cand.is_file() else python
    if appdata is None:
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    if uid is None:
        uid = os.getuid() if hasattr(os, "getuid") else 0
    if has_systemctl is None:
        has_systemctl = shutil.which("systemctl") is not None
    args = watch_args(paths.root, paths.claude_home, paths.exchange_dir, paths.codex_home,
                      paths.watch_log)
    return build_plan(system, home or Path.home(), appdata, python, python_w, args,
                      str(paths.watch_log), uid=uid, has_systemctl=has_systemctl,
                      cwd=str(cwd or package_dir()))
