"""Thin wrappers over git and gh."""
import subprocess
from . import procs
from pathlib import Path

IDENT = ["-c", "user.name=orca-sync", "-c", "user.email=orca-sync@localhost"]


class PushRejected(RuntimeError):
    pass


def _git(repo, *args, check=True):
    return procs.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, check=check)


def clone_or_init(remote: str, repo: Path, branch: str = "main") -> None:
    repo = Path(repo)
    if not (repo / ".git").exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        procs.run(["git", "clone", "-c", "core.autocrlf=false", remote, str(repo)],
                       check=True, capture_output=True, text=True)
        _git(repo, "checkout", "-B", branch)
    ensure_exact_bytes(repo)


def ensure_exact_bytes(repo: Path) -> None:
    """Store and restore files byte for byte: no CRLF/LF conversion on any OS."""
    repo = Path(repo)
    _git(repo, "config", "core.autocrlf", "false")
    attrs = repo / ".gitattributes"
    if not attrs.exists():
        attrs.write_bytes(b"* -text\n")


def fetch_reset(repo: Path, branch: str = "main") -> None:
    """The clone is a staging mirror: always match origin exactly."""
    _git(repo, "fetch", "origin", check=False)
    if _git(repo, "rev-parse", "--verify", f"origin/{branch}", check=False).returncode == 0:
        _git(repo, "reset", "--hard", f"origin/{branch}")


def commit_push(repo: Path, message: str, branch: str = "main") -> bool:
    _git(repo, "add", "-A")
    if not _git(repo, "status", "--porcelain").stdout.strip():
        return False
    _git(repo, *IDENT, "commit", "-m", message)
    r = _git(repo, "push", "-u", "origin", branch, check=False)
    if r.returncode != 0:
        raise PushRejected(r.stderr.strip())
    return True


def assert_private(remote: str) -> None:
    if Path(remote).exists():  # local path (tests, bare repos)
        return
    try:
        r = procs.run(
            ["gh", "repo", "view", remote, "--json", "isPrivate", "-q", ".isPrivate"],
            capture_output=True, text=True)
    except FileNotFoundError:
        raise RuntimeError("gh CLI not found; cannot verify the repo is private "
                           "(install gh or pass --skip-private-check)")
    if r.returncode != 0:
        raise RuntimeError(f"could not verify repo privacy: {r.stderr.strip()}")
    if r.stdout.strip() != "true":
        raise RuntimeError("refusing to use a public repo; make it private first")
