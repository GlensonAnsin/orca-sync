"""Install Syncthing with the system's package manager (the sessions sync needs it)."""
import shutil
import subprocess

# (executable to look for, install command)
_LINUX = [
    ("apt-get", ["sudo", "apt-get", "install", "-y", "syncthing"]),
    ("dnf", ["sudo", "dnf", "install", "-y", "syncthing"]),
    ("pacman", ["sudo", "pacman", "-S", "--noconfirm", "syncthing"]),
    ("zypper", ["sudo", "zypper", "--non-interactive", "install", "syncthing"]),
]
NEXT_STEPS = [
    "Start it: run `syncthing` and open the page it prints (usually http://127.0.0.1:8384).",
    "Add your other devices there (each shows a Device ID to paste into the other).",
    "Share the folder ~/.orca-sync/exchange (send and receive) on every device.",
    "Then run `python -m orca_sync doctor`.",
]


def is_installed(which=shutil.which) -> bool:
    return bool(which("syncthing"))


def plan(system: str, which=shutil.which):
    """The install command for this system, or None when no supported package manager is found."""
    if system == "windows":
        if which("winget"):
            return ["winget", "install", "--id", "Syncthing.Syncthing", "-e",
                    "--accept-source-agreements", "--accept-package-agreements"]
        return None
    if system == "darwin":
        return ["brew", "install", "syncthing"] if which("brew") else None
    for exe, cmd in _LINUX:
        if which(exe):
            return cmd
    return None


def _default_runner(argv) -> int:
    try:
        return subprocess.run(argv).returncode          # inherit the terminal so a password prompt works
    except FileNotFoundError:
        return 127


def run_install(system: str, yes: bool, which=shutil.which, runner=None, out=print) -> int:
    """Returns 0 on success or dry run, 1 on failure, 2 when no package manager is available."""
    if is_installed(which):
        out("Syncthing is already installed.")
        for line in NEXT_STEPS:
            out("  - " + line)
        return 0
    cmd = plan(system, which)
    if cmd is None:
        hint = {"windows": "winget was not found (install 'App Installer' from the Microsoft Store)",
                "darwin": "Homebrew was not found (https://brew.sh)"}.get(
                    system, "no supported package manager found (apt, dnf, pacman, zypper)")
        out(f"Cannot install automatically: {hint}. Download Syncthing from https://syncthing.net/downloads/")
        return 2
    out("Command: " + " ".join(cmd))
    if not yes:
        out("Dry run only. Re-run with --yes to install.")
        return 0
    rc = (runner or _default_runner)(cmd)
    if rc != 0:
        out(f"The installer exited with code {rc}. Nothing else was changed.")
        return 1
    out("Installed. Open a new terminal if `syncthing` is not found yet.")
    for line in NEXT_STEPS:
        out("  - " + line)
    return 0
