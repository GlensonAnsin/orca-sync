"""Translate the `cwd` field of a session line between a device's real project path
and a device-neutral placeholder. Every other byte of the line is left untouched."""
import json
import re

PLACEHOLDER = "{{PROJECT_ROOT}}"
_CWD_RE = re.compile(r'("cwd"\s*:\s*)"((?:[^"\\]|\\.)*)"')
_WIN_ROOT = re.compile(r"^[A-Za-z]:|^\\\\")


def _is_windows(root: str) -> bool:
    return bool(_WIN_ROOT.match(root))


def normalise_path(path: str, root: str) -> str:
    p = path.replace("\\", "/")
    r = root.replace("\\", "/").rstrip("/")
    if not r:
        return path
    a, b = (p.lower(), r.lower()) if _is_windows(root) else (p, r)
    if a == b:
        return PLACEHOLDER
    if a.startswith(b + "/"):
        return PLACEHOLDER + p[len(r):]
    return path


def localise_path(path: str, root: str) -> str:
    if not path.startswith(PLACEHOLDER):
        return path
    rest = path[len(PLACEHOLDER):]
    if _is_windows(root):
        return root.rstrip("\\/") + rest.replace("/", "\\")
    return root.rstrip("/") + rest


def _rewrite(line: bytes, fn) -> bytes:
    if b'"cwd"' not in line:
        return line
    text = line.decode("utf-8", errors="surrogateescape")

    def sub(m):
        try:
            value = json.loads('"' + m.group(2) + '"')
        except ValueError:
            return m.group(0)
        new = fn(value)
        if new == value:
            return m.group(0)
        return m.group(1) + json.dumps(new, ensure_ascii=False)

    out = _CWD_RE.sub(sub, text)
    return line if out == text else out.encode("utf-8", errors="surrogateescape")


def normalise_line(line: bytes, project_root: str) -> bytes:
    return _rewrite(line, lambda v: normalise_path(v, project_root))


def localise_line(line: bytes, project_root: str) -> bytes:
    return _rewrite(line, lambda v: localise_path(v, project_root))
