"""Regenerate the README screenshots in assets/ from sample data (no real machine data).

Needs a Chromium-based browser (Edge or Chrome) for the final PNG. Run from the repository root:
    python tools/render_screenshots.py
"""
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from orca_sync import ui, views                         # noqa: E402
from orca_sync.engine import Report                     # noqa: E402
from orca_sync.health import Check                      # noqa: E402
from orca_sync.session_search import Hit                # noqa: E402
from orca_sync.sessions.export import ExportReport      # noqa: E402
from orca_sync.sessions.importer import ImportReport    # noqa: E402

NOW = 1_800_000_000.0
INFO = {"now": NOW, "device_id": "a1b2c3d4e5f6", "watcher_running": True, "autostart_installed": True,
        "config": {"at": NOW - 180, "pushed": 3, "pulled": 1, "deleted": 0, "trashed": 0, "conflicts": 1,
                   "blocked": [], "error": ""},
        "sessions": {"at": NOW - 40, "exported": 4, "created": 2, "extended": 1, "forked": 0, "error": ""},
        "devices": [{"id": "7f3e9d1c0b2a", "last_export": NOW - 5400}], "conflicts": 1, "forks": 0, "trash": 2}


def prompt(cmd):
    return ui.paint("$ ", "teal", "bold") + ui.paint(cmd, "bold")


def shots():
    cands = [NS(id="web-app", path="C:/work/web-app", remote="https://github.com/acme/web-app.git",
                sources=["claude", "codex"], registered=False, nested_in=""),
             NS(id="mobile-app", path="C:/work/web-app/mobile", remote="https://github.com/acme/mobile.git",
                sources=["claude"], registered=False, nested_in="web-app"),
             NS(id="api", path="C:/work/api", remote="", sources=["claude"], registered=True, nested_in="")]
    commits = [NS(commit="3f9c2a1b7e44", when="2026-11-30T21:14:00+00:00", files=3, subject="sync"),
               NS(commit="a07d55c91e02", when="2026-11-30T09:02:00+00:00", files=12, subject="sync"),
               NS(commit="9be12a07d4c1", when="2026-11-28T18:40:00+00:00", files=1, subject="manifest: add 2 project(s)")]
    hit = Hit("claude", "web-app", "3fa3caca-1c2d", ["a1b2c3d4e5f6", "7f3e9d1c0b2a"], "2026-11-24T06:48:00Z", "user",
              "...how do I rotate the key without logging everyone out?...")
    hit2 = Hit("codex", "api", "01a148eb-e4e1", ["7f3e9d1c0b2a"], "2026-11-20T10:11:00Z", "assistant",
               "...rotate the key by adding the new one first, then retiring the old...")
    return {
        "shot-welcome": [prompt("python -m orca_sync")] + views.home_view(None),
        "shot-home": [prompt("python -m orca_sync")] + views.home_view(INFO),
        "cli-preview": (
            [prompt("python -m orca_sync status")] + views.status_view(INFO) + [""]
            + [prompt("python -m orca_sync sync")]
            + views.report_view(Report(pushed=["files/skills/review.md", "memory/web-app/MEMORY.md", "files/CLAUDE.md"],
                                       pulled=["files/commands/ship.md"], conflicts=["files/skills/notes.md"]), False)),
        "shot-projects": (
            [prompt("python -m orca_sync projects discover")] + views.candidates_view(cands) + [""]
            + [prompt("python -m orca_sync doctor")]
            + views.doctor_view([(True, "exchange folder exists: ~/.orca-sync/exchange"),
                                 (True, "Syncthing marker (.stfolder) present"), (True, "device id set"),
                                 (True, "3 project(s) registered"), (True, "session sync enabled for: claude, codex")])),
        "shot-search": (
            [prompt('python -m orca_sync search "rotate the key"')]
            + views.search_view([hit, hit2], "rotate the key", False, 50)
            + [""] + [prompt("python -m orca_sync backups list")] + views.backups_view(commits)),
        "shot-health": (
            [prompt("python -m orca_sync health")]
            + views.health_view([Check("watcher", 0, "running"), Check("config sync", 0, "last sync 0.1 h ago"),
                                 Check("session sync", 0, "last sync 0.0 h ago"),
                                 Check("device 7f3e9d1c0b2a", 0, "last export 0.1 d ago"),
                                 Check("sync remote", 0, "reachable"), Check("exchange folder", 0, "writable"),
                                 Check("conflicts", 1, "1 saved copy/copies to review")])
            + [""] + [prompt("python -m orca_sync sessions-sync")]
            + views.sessions_view(ExportReport(exported=["a", "b", "c", "d"]),
                                  ImportReport(created=["x", "y"], forked=["z"]), False)),
    }


def c256(n):
    base = [(0, 0, 0), (205, 49, 49), (13, 188, 121), (229, 229, 16), (36, 114, 200), (188, 63, 188), (17, 168, 205),
            (229, 229, 229), (102, 102, 102), (241, 76, 76), (35, 209, 139), (245, 245, 67), (59, 142, 234),
            (214, 112, 214), (41, 184, 219), (255, 255, 255)]
    if n < 16:
        return base[n]
    if n < 232:
        n -= 16
        lv = [0, 95, 135, 175, 215, 255]
        return lv[n // 36], lv[(n // 6) % 6], lv[n % 6]
    v = 8 + (n - 232) * 10
    return v, v, v


NAMED = {"31": (241, 76, 76), "32": (35, 209, 139), "33": (245, 245, 67), "34": (59, 142, 234),
         "35": (214, 112, 214), "36": (41, 184, 219), "97": (255, 255, 255), "90": (130, 130, 130)}


def to_html(raw):
    out, st, pos = [], {"b": False, "d": False, "c": None}, 0

    def span(t):
        css = []
        if st["c"]:
            css.append("color:rgb(%d,%d,%d)" % st["c"])
        if st["b"]:
            css.append("font-weight:700")
        if st["d"]:
            css.append("opacity:.6")
        return '<span style="%s">%s</span>' % (";".join(css), html.escape(t))

    for m in re.finditer(r"\x1b\[([0-9;]*)m", raw):
        out.append(span(raw[pos:m.start()]))
        pos = m.end()
        codes, i = m.group(1).split(";"), 0
        while i < len(codes):
            c = codes[i]
            if c in ("0", ""):
                st.update(b=False, d=False, c=None)
            elif c == "1":
                st["b"] = True
            elif c == "2":
                st["d"] = True
            elif c == "38" and codes[i + 1] == "5":
                st["c"] = c256(int(codes[i + 2]))
                i += 2
            elif c in NAMED:
                st["c"] = NAMED[c]
            i += 1
    out.append(span(raw[pos:]))
    return ('<html><meta charset="utf-8"><body style="margin:0;background:#0c1620"><pre style="margin:0;padding:20px;'
            "color:#d6e2ea;font:15px/1.4 Consolas,'Cascadia Mono','DejaVu Sans Mono',monospace\">"
            + "".join(out) + "</pre></body></html>")


def browser():
    for c in (os.environ.get("BROWSER_BIN"), shutil.which("msedge"), shutil.which("google-chrome"),
              shutil.which("chromium"), r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if c and Path(c).exists():
            return c
    raise SystemExit("no Edge/Chrome found; set BROWSER_BIN")


def main():
    ui.set_mode(color=True, unicode=True)
    exe = browser()
    tmp = Path(tempfile.mkdtemp())
    for name, lines in shots().items():
        text = "\n".join(lines)
        page = tmp / f"{name}.html"
        page.write_text(to_html(text), encoding="utf-8")
        height = 60 + 21 * (len(ui.strip(text).splitlines()) + 1)
        out = ROOT / "assets" / f"{name}.png"
        subprocess.run([exe, "--headless", "--disable-gpu", f"--screenshot={out}", f"--window-size=980,{height}",
                        page.as_uri()], capture_output=True)
        print("wrote", out.relative_to(ROOT))
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
