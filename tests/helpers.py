from pathlib import Path


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


import subprocess

from orca_sync.sync import Paths, init_repo


def git(*args, cwd=None) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_remote(tmp: Path) -> str:
    remote = tmp / "remote.git"
    git("init", "--bare", "-b", "main", str(remote))
    return str(remote)


def make_device(tmp: Path, name: str, remote: str) -> Paths:
    home = tmp / name / "claude"
    root = tmp / name / "orca-sync"
    home.mkdir(parents=True)
    root.mkdir(parents=True)
    paths = Paths(claude_home=home, root=root)
    init_repo(paths, remote, base_dir=str(tmp / name / "projects"), check_private=False)
    return paths
