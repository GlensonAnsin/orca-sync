"""Per-file text transforms applied when syncing machine-specific config files."""
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class Transform:
    push: Callable[[bytes], bytes]
    pull: Callable[[bytes, Optional[bytes]], bytes]


def _header_name(line: str):
    s = line.strip()
    if not s.startswith("["):
        return None
    end = s.rfind("]")
    if end < 1:
        raise ValueError(f"unparseable TOML table header: {s!r}")
    return s[: end + 1].lstrip("[").rstrip("]").strip()


def _split_blocks(text: str):
    blocks, name, buf = [], None, []
    for line in text.splitlines(keepends=True):
        header = _header_name(line)
        if header is not None:
            blocks.append((name, "".join(buf)))
            name, buf = header, [line]
        else:
            buf.append(line)
    blocks.append((name, "".join(buf)))
    return [b for b in blocks if b[1]]


def _is_project(name) -> bool:
    return name is not None and (name == "projects" or name.startswith("projects."))


def _canon(text: str) -> str:
    text = text.rstrip()
    return text + "\n" if text else ""


def _projects_push(data: bytes) -> bytes:
    text = data.decode("utf-8")
    return _canon("".join(t for n, t in _split_blocks(text) if not _is_project(n))).encode("utf-8")


def _projects_pull(remote: bytes, local: Optional[bytes]) -> bytes:
    base = _projects_push(remote).decode("utf-8")
    keep = ""
    if local:
        keep = _canon("".join(t for n, t in _split_blocks(local.decode("utf-8"))
                              if _is_project(n)))
    if base and keep:
        return (base + "\n" + keep).encode("utf-8")
    return (base + keep).encode("utf-8")


TRANSFORMS = {"projects-table": Transform(_projects_push, _projects_pull)}
