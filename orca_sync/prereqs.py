"""`install-prereqs`: check for Python 3.12+, Git, the GitHub CLI and Syncthing, install what is missing with the
system's package manager, and skip what is already there."""
import shutil
import subprocess
from . import procs
import sys

MIN_PYTHON = (3, 12)
TOOLS = ("python", "git", "gh")                       # always checked
OPTIONAL = ("syncthing",)                              # checked unless --no-syncthing
LABELS = {"python": "Python 3.12+", "git": "Git", "gh": "GitHub CLI (gh)", "syncthing": "Syncthing"}

_WINGET = {"python": "Python.Python.3.12", "git": "Git.Git", "gh": "GitHub.cli", "syncthing": "Syncthing.Syncthing"}
_BREW = {"python": "python@3.12", "git": "git", "gh": "gh", "syncthing": "syncthing"}
_LINUX = {
    "apt-get": (["sudo", "apt-get", "install", "-y"], {"git": "git", "gh": "gh", "syncthing": "syncthing"}),
    "dnf": (["sudo", "dnf", "install", "-y"], {"git": "git", "gh": "gh", "syncthing": "syncthing"}),
    "pacman": (["sudo", "pacman", "-S", "--noconfirm"], {"git": "git", "gh": "github-cli", "syncthing": "syncthing"}),
    "zypper": (["sudo", "zypper", "--non-interactive", "install"], {"git": "git", "gh": "gh", "syncthing": "syncthing"}),
}


def detect(which=shutil.which, version=None) -> dict:
    """{tool: (installed, detail)}."""
    v = tuple(version or sys.version_info[:3])
    out = {"python": (v[:2] >= MIN_PYTHON, "{}.{}.{}".format(*(list(v) + [0, 0, 0])[:3]))}
    for tool, exe in (("git", "git"), ("gh", "gh"), ("syncthing", "syncthing")):
        path = which(exe)
        out[tool] = (bool(path), path or "")
    return out


def plan(system: str, missing, which=shutil.which):
    """(commands, notes): the install commands for the missing tools, and tools that cannot be automated."""
    commands, notes = [], []
    if system == "windows":
        if not which("winget"):
            return [], [f"{LABELS[t]}: winget was not found (install 'App Installer' from the Microsoft Store)" for t in missing]
        for t in missing:
            commands.append(["winget", "install", "--id", _WINGET[t], "-e",
                             "--accept-source-agreements", "--accept-package-agreements"])
        return commands, notes
    if system == "darwin":
        if not which("brew"):
            return [], [f"{LABELS[t]}: Homebrew was not found (https://brew.sh)" for t in missing]
        names = [_BREW[t] for t in missing]
        return ([["brew", "install", *names]] if names else []), notes
    for exe, (base, names) in _LINUX.items():
        if which(exe):
            pkgs = []
            for t in missing:
                if t in names:
                    pkgs.append(names[t])
                else:
                    notes.append(f"{LABELS[t]}: install Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ with your distribution "
                                 "or pyenv; it cannot be automated safely")
            return ([base + pkgs] if pkgs else []), notes
    return [], [f"{LABELS[t]}: no supported package manager found (apt-get, dnf, pacman, zypper)" for t in missing]


def _default_runner(argv) -> int:
    try:
        return subprocess.run(argv).returncode            # inherit the terminal: password and UAC prompts work
    except FileNotFoundError:
        return 127


def _gh_signed_in(which=shutil.which, runner=None) -> bool:
    if not which("gh"):
        return False
    try:
        return (runner or (lambda argv: procs.run(argv, capture_output=True).returncode))(["gh", "auth", "status"]) == 0
    except OSError:
        return False


def _fmt(kind: str, text: str) -> str:
    from . import ui
    if ui.rich():
        return ui.line({"ok": "ok", "missing": "fail", "warn": "warn", "info": "info"}[kind], text)
    return {"ok": "[ok]      ", "missing": "[missing] ", "warn": "[note]    ", "info": "          "}[kind] + text


def run_prereqs(system: str, yes: bool, with_syncthing: bool = True, which=shutil.which, runner=None,
                version=None, gh_auth=None, out=print) -> int:
    """0 = everything is (now) in place or this was a dry run, 1 = an install failed, 2 = cannot automate."""
    wanted = list(TOOLS) + (list(OPTIONAL) if with_syncthing else [])
    found = detect(which, version)
    missing = []
    for tool in wanted:
        ok, detail = found[tool]
        if ok:
            out(_fmt("ok", f"{LABELS[tool]}: already installed" + (f" ({detail})" if detail else "")))
        else:
            out(_fmt("missing", f"{LABELS[tool]}: " + ("found " + detail + ", need 3.12 or newer" if tool == "python" and detail
                                                       else "not installed")))
            missing.append(tool)
    if not missing:
        out("")
        out("Nothing to install.")
        _next_steps(which, gh_auth, out)
        return 0
    commands, notes = plan(system, missing, which)
    for n in notes:
        out(_fmt("warn", n))
    if not commands:
        return 2
    out("")
    for c in commands:
        out("Command: " + " ".join(c))
    if not yes:
        out("Dry run only. Re-run with --yes to install what is missing.")
        return 0
    run = runner or _default_runner
    failed = [c for c in commands if run(c) != 0]
    if failed:
        out(_fmt("warn", f"{len(failed)} install command(s) failed; the others were still attempted. "
                         "Fix the error above and run this command again (installed tools are skipped)."))
        return 1
    out("")
    out("Installed. Open a new terminal so the new programs are found, then continue.")
    _next_steps(which, gh_auth, out, after_install=True)
    return 0


def _next_steps(which, gh_auth, out, after_install=False) -> None:
    if after_install:
        out("  - If `git` or `gh` is still not found, close and reopen the terminal.")
        return
    if which("gh"):
        signed = gh_auth if gh_auth is not None else _gh_signed_in(which)
        if not signed:
            out("  - Sign in to GitHub: gh auth login")
