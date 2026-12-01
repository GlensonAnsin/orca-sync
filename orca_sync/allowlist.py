"""What may leave this machine. Allowlist only; everything else is ignored."""
import re

ALLOW_PREFIXES = ("skills/", "agents/", "commands/")
ALLOW_FILES = {"CLAUDE.md", "keybindings.json"}
DENY_PARTS = {".git", "node_modules", "__pycache__"}
DENY_SUFFIXES = (".key", ".pem")
# Managed by Claude itself and re-created on every device; syncing only causes conflicts.
DENY_PREFIXES = ("skills/synced/",)
_MEMORY_RE = re.compile(r"^projects/([^/]+)/memory/(.+)$")


def _safe(rel: str) -> bool:
    if not rel or rel.startswith("/") or "\\" in rel or ":" in rel:
        return False
    if rel.startswith(DENY_PREFIXES):
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    if any(p in DENY_PARTS for p in parts):
        return False
    name = parts[-1].lower()
    return not (name.endswith(DENY_SUFFIXES) or "credentials" in name)


def is_allowed(rel: str) -> bool:
    if not _safe(rel):
        return False
    return rel in ALLOW_FILES or rel.startswith(ALLOW_PREFIXES)


def memory_match(rel: str):
    if not _safe(rel):
        return None
    m = _MEMORY_RE.match(rel)
    return (m.group(1), m.group(2)) if m else None
