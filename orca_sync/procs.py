"""Run child processes without flashing a console window on Windows.

The background watcher runs under pythonw, which has no console, so every
child process (git, opencode, ...) would otherwise open its own window.
"""
import subprocess
import sys

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def run(*args, **kwargs):
    if _NO_WINDOW:
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | _NO_WINDOW
    return subprocess.run(*args, **kwargs)
