import json
import os
import shutil
import uuid
from pathlib import Path


def iter_lines(path):
    with open(path, "rb") as f:
        yield from f


def write_atomic(tmp_dir, dest, chunks) -> None:
    """Write to a temp file, then move into place so readers never see a partial file."""
    tmp_dir, dest = Path(tmp_dir), Path(dest)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / (uuid.uuid4().hex + ".tmp")
    with open(tmp, "wb") as f:
        for chunk in chunks:
            f.write(chunk)
    try:
        os.replace(tmp, dest)
    except OSError:  # different filesystem
        shutil.move(str(tmp), str(dest))


def read_json(path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(path, data) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=1), encoding="utf-8")
