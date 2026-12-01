"""Append-only log with a size cap, for background runs that have no console."""
import time
from pathlib import Path


def make_logger(path, max_bytes: int = 1_000_000, keep_bytes: int = 200_000):
    path = Path(path)

    def log(message: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > max_bytes:
            data = path.read_bytes()[-keep_bytes:]
            nl = data.find(b"\n")
            path.write_bytes(data[nl + 1:] if nl != -1 else data)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")

    return log
