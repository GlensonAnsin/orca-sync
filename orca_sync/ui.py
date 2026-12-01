"""Terminal styling for the CLI. Standard library only.

Colour and box drawing are used only when output goes to a real terminal. Pipes, files, CI and
`NO_COLOR` get the plain text unchanged. `ORCA_SYNC_COLOR=always|never` overrides the detection.
"""
import contextlib
import os
import re
import shutil
import sys
import threading
import time

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_STYLES = {
    "bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "blue": "34",
    "magenta": "35", "cyan": "36", "white": "97", "gray": "90",
    "teal": "38;5;44", "sky": "38;5;81", "ocean": "38;5;31", "deep": "38;5;24",
}
_forced = {"color": None, "unicode": None}
_vt_done = False


def set_mode(color=None, unicode=None) -> None:
    """Force colour / unicode on or off (None = auto). Used by tests."""
    _forced["color"], _forced["unicode"] = color, unicode


def _enable_vt() -> None:
    global _vt_done
    if _vt_done or os.name != "nt":
        return
    _vt_done = True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        for std in (-11, -12):                                   # stdout, stderr
            h = k.GetStdHandle(std)
            mode = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)
    except Exception:
        pass


def rich(stream=None) -> bool:
    if _forced["color"] is not None:
        return _forced["color"]
    env = os.environ.get("ORCA_SYNC_COLOR", "").lower()
    if env == "never" or os.environ.get("NO_COLOR"):
        return False
    stream = stream or sys.stdout
    if env != "always":
        if not getattr(stream, "isatty", lambda: False)() or os.environ.get("TERM") == "dumb":
            return False
    _enable_vt()
    return True


def unicode_ok(stream=None) -> bool:
    if _forced["unicode"] is not None:
        return _forced["unicode"]
    enc = (getattr(stream or sys.stdout, "encoding", "") or "").lower()
    return "utf" in enc


def paint(text: str, *names: str) -> str:
    if not names or not rich():
        return text
    codes = ";".join(_STYLES[n] for n in names if n in _STYLES)
    return f"\x1b[{codes}m{text}\x1b[0m" if codes else text


def strip(text: str) -> str:
    return _ANSI.sub("", text)


def vlen(text: str) -> int:
    return len(strip(text))


def width() -> int:
    return max(40, min(shutil.get_terminal_size((100, 24)).columns, 110))


def clip(text: str, n: int) -> str:
    """Shorten plain text to n visible characters."""
    if n <= 1 or len(text) <= n:
        return text
    return text[:n - 1] + ("…" if unicode_ok() else "~")


def pad(text: str, n: int) -> str:
    return text + " " * max(0, n - vlen(text))


# ---- symbols ---------------------------------------------------------------
def sym(kind: str) -> str:
    u = unicode_ok()
    table = {
        "ok": ("✔", "+"), "warn": ("▲", "!"), "fail": ("✖", "x"), "info": ("•", "*"),
        "dot": ("●", "*"), "ring": ("○", "o"), "arrow": ("›", ">"), "up": ("↑", "^"),
        "down": ("↓", "v"), "sync": ("↻", "~"),
    }
    return table[kind][0 if u else 1]


_KIND_STYLE = {"ok": ("green",), "warn": ("yellow",), "fail": ("red", "bold"), "info": ("sky",)}


def mark(kind: str) -> str:
    return paint(sym(kind), *_KIND_STYLE.get(kind, ()))


def line(kind: str, text: str) -> str:
    return f"{mark(kind)} {text}"


# ---- layout ----------------------------------------------------------------
def _box_chars():
    if unicode_ok():
        return "╭╮╰╯─│"
    return "++++-|"


def box(lines, title: str = "", tone=("ocean",)) -> list:
    tl, tr, bl, br, h, v = _box_chars()
    inner = max([vlen(l) for l in lines] + [vlen(title) + 2, 30])
    inner = min(inner, width() - 6)
    head = f" {title} " if title else ""
    out = [_edge(tl, head, h, inner + 2 - len(head), tr, tone)]
    for l in lines:
        out.append(paint(v, *tone) + " " + pad(l, inner) + " " + paint(v, *tone))
    out.append(paint(bl + h * (inner + 2) + br, *tone))
    return out


def _edge(left, head, h, fill, right, tone):
    return (paint(left, *tone) + (paint(head, "bold", "sky") if head else "")
            + paint(h * max(0, fill), *tone) + paint(right, *tone))


def rule(label: str = "") -> str:
    h = "─" if unicode_ok() else "-"
    if not label:
        return paint(h * min(width(), 72), "gray")
    return paint(h * 2 + " ", "gray") + paint(label, "bold", "sky") + paint(" " + h * max(2, min(width(), 72) - vlen(label) - 4), "gray")


def table(headers, rows, max_col: int = 48) -> list:
    """Left-aligned table; cells are plain strings or already-painted strings."""
    cols = len(headers)
    widths = [vlen(str(h)) for h in headers]
    cells = []
    for r in rows:
        row = []
        for i in range(cols):
            c = str(r[i]) if i < len(r) else ""
            if vlen(c) > max_col:
                c = clip(strip(c), max_col)
            row.append(c)
            widths[i] = max(widths[i], vlen(c))
        cells.append(row)
    sep = "  "
    out = [sep.join(pad(paint(str(h), "bold", "sky"), widths[i]) for i, h in enumerate(headers))]
    out.append(paint(sep.join(("─" if unicode_ok() else "-") * w for w in widths), "gray"))
    for row in cells:
        out.append(sep.join(pad(c, widths[i]) for i, c in enumerate(row)))
    return out


def gradient(text: str) -> str:
    """Per-letter blue-to-teal gradient (plain text when colour is off)."""
    if not rich():
        return text
    ramp = [27, 33, 39, 45, 44, 43, 42, 49, 86]
    out = []
    for i, ch in enumerate(text):
        c = ramp[min(len(ramp) - 1, i * len(ramp) // max(1, len(text)))]
        out.append(f"\x1b[1;38;5;{c}m{ch}")
    return "".join(out) + "\x1b[0m"


def banner(tagline: str = "every device, in step") -> list:
    mark_ = paint(sym("sync"), "teal", "bold")
    title = f"{mark_} {gradient('orca-sync')}"
    return box([title + "   " + paint(tagline, "gray")], tone=("ocean",))


# ---- activity indicator ----------------------------------------------------
@contextlib.contextmanager
def working(message: str):
    """Show a spinner on stderr while a long step runs (nothing when not on a terminal)."""
    stream = sys.stderr
    if not rich(stream) or not getattr(stream, "isatty", lambda: False)():
        yield
        return
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if unicode_ok(stream) else "|/-\\"
    stop = threading.Event()

    def spin():
        i = 0
        while not stop.is_set():
            stream.write(f"\r{paint(frames[i % len(frames)], 'teal')} {message}  ")
            stream.flush()
            i += 1
            time.sleep(0.09)

    t = threading.Thread(target=spin, daemon=True)
    t.start()
    try:
        yield
    finally:
        stop.set()
        t.join()
        stream.write("\r" + " " * (len(message) + 6) + "\r")
        stream.flush()
