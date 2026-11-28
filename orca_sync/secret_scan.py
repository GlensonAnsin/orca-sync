"""Pre-push guard: reject files that look like they contain secrets."""
import re
from pathlib import Path

MAX_BYTES = 2_000_000

PATTERNS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer token", re.compile(r"Bearer\s+[A-Za-z0-9._\-]{20,}")),
    ("api key", re.compile(r"sk-[A-Za-z0-9_\-]{20,}")),
    ("github token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}")),
    ("aws key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("secret assignment", re.compile(
        r"(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"\s]{12,}['\"]")),
]


def scan_text(text: str) -> list[str]:
    return [name for name, rx in PATTERNS if rx.search(text)]


def scan_file(path: Path) -> list[str]:
    try:
        if path.stat().st_size > MAX_BYTES:
            return []
        return scan_text(path.read_bytes().decode("utf-8", errors="ignore"))
    except OSError:
        return []
