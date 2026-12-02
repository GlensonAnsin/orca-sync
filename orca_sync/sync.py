"""Orchestration: fetch -> merge -> commit -> push, plus new-device bootstrap."""
import subprocess
from . import procs
from dataclasses import dataclass, field
from pathlib import Path

from . import gitops, status, trash
from .engine import Engine, Report
from .pathmap import Device, Manifest, PathMapper, Project

BRANCH = "main"
TRASH_KEEP_DAYS = 30


@dataclass
class Paths:
    claude_home: Path
    root: Path
    exchange_dir: Path | None = None
    agents: list = field(default_factory=list)
    session_agents: tuple = ("claude",)
    codex_home: Path | None = None

    def __post_init__(self):
        self.claude_home = Path(self.claude_home)
        self.root = Path(self.root)
        if self.exchange_dir is not None:
            self.exchange_dir = Path(self.exchange_dir)
        if self.codex_home is not None:
            self.codex_home = Path(self.codex_home)

    @property
    def repo(self) -> Path: return self.root / "repo"
    @property
    def state(self) -> Path: return self.root / "state.json"
    @property
    def conflicts(self) -> Path: return self.root / "conflicts"
    @property
    def device(self) -> Path: return self.root / "device.json"
    @property
    def manifest(self) -> Path: return self.repo / "projects.json"
    @property
    def exchange(self) -> Path: return self.exchange_dir or self.root / "exchange"
    @property
    def codex(self) -> Path: return self.codex_home or Path.home() / ".codex"
    @property
    def tmp_dir(self) -> Path: return self.root / "tmp"
    @property
    def import_state(self) -> Path: return self.root / "import_state.json"
    @property
    def lock_file(self) -> Path: return self.root / "watch.lock"
    @property
    def watch_log(self) -> Path: return self.root / "watch.log"
    @property
    def status_file(self) -> Path: return self.root / "status.json"
    @property
    def trash_dir(self) -> Path: return self.root / "trash"
    @property
    def restore_backups_dir(self) -> Path: return self.root / "restore-backups"
    @property
    def identity_file(self) -> Path: return self.root / "age-key.txt"
    @property
    def crypto_cache(self) -> Path: return self.root / "crypto-cache.json"


def init_repo(paths: Paths, remote: str, base_dir: str, check_private: bool = True) -> None:
    if check_private:
        gitops.assert_private(remote)
    paths.root.mkdir(parents=True, exist_ok=True)
    gitops.clone_or_init(remote, paths.repo, BRANCH)
    if not paths.device.exists():
        Device(base_dir=base_dir).save(paths.device)


def add_project(paths: Paths, project: Project, local_path: str | None = None) -> None:
    gitops.fetch_reset(paths.repo, BRANCH)
    gitops.ensure_exact_bytes(paths.repo)
    manifest = Manifest.load(paths.manifest)
    manifest.upsert(project)
    manifest.save(paths.manifest)
    if local_path:
        device = Device.load(paths.device)
        device.overrides[project.id] = local_path
        device.save(paths.device)
    gitops.commit_push(paths.repo, f"manifest: add {project.id}", BRANCH)


def remove_projects(paths: Paths, ids) -> list:
    """Stop sharing projects on every device. Their saved memory stays in the repo; no files are deleted."""
    gitops.fetch_reset(paths.repo, BRANCH)
    gitops.ensure_exact_bytes(paths.repo)
    manifest = Manifest.load(paths.manifest)
    gone = [i for i in ids if manifest.get(i)]
    if not gone:
        return []
    manifest.projects = [p for p in manifest.projects if p.id not in gone]
    manifest.save(paths.manifest)
    device = Device.load(paths.device)
    for i in gone:
        device.overrides.pop(i, None)
    device.save(paths.device)
    gitops.commit_push(paths.repo, f"manifest: remove {', '.join(gone)}", BRANCH)
    return gone


def add_projects(paths: Paths, items) -> None:
    """Register several projects with a single manifest commit. items: [(Project, local_path|None)]."""
    gitops.fetch_reset(paths.repo, BRANCH)
    gitops.ensure_exact_bytes(paths.repo)
    manifest = Manifest.load(paths.manifest)
    device = Device.load(paths.device)
    for project, local_path in items:
        manifest.upsert(project)
        if local_path:
            device.overrides[project.id] = local_path
    manifest.save(paths.manifest)
    device.save(paths.device)
    gitops.commit_push(paths.repo, f"manifest: add {len(items)} project(s)", BRANCH)


def detect_remote(path: str) -> str:
    r = procs.run(["git", "-C", path, "remote", "get-url", "origin"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def build_engine(paths: Paths, allow_mass_delete: bool = False) -> Engine:
    from . import crypto
    device = Device.load(paths.device)
    mapper = PathMapper(Manifest.load(paths.manifest).active(device), device)
    return Engine(paths.claude_home, paths.repo, paths.state, paths.conflicts, mapper,
                  agents=paths.agents, trash_dir=paths.trash_dir,
                  allow_mass_delete=allow_mass_delete, codec=crypto.get_codec(paths))


PROJECT_MARKER = ".orca-project"


def _mark_projects(paths: Paths) -> None:
    """Give every shared project a folder in the repo, even before it has any memory."""
    device = Device.load(paths.device)
    for p in Manifest.load(paths.manifest).active(device).projects:
        marker = paths.repo / "memory" / p.id / PROJECT_MARKER
        if not marker.exists():
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("This project is shared by orca-sync.\n", encoding="utf-8")


def sync_once(paths: Paths, dry_run: bool = False, allow_mass_delete: bool = False) -> Report:
    last_error = None
    for _ in range(2):
        gitops.fetch_reset(paths.repo, BRANCH)
        gitops.ensure_exact_bytes(paths.repo)
        engine = build_engine(paths, allow_mass_delete)
        report = engine.run(dry_run=dry_run)
        if dry_run:
            return report
        _mark_projects(paths)
        try:
            gitops.commit_push(paths.repo, "sync", BRANCH)
        except gitops.PushRejected as e:
            last_error = e
            continue
        engine.save_state()
        status.record_config(paths, report)
        try:
            trash.purge(paths, older_than_days=TRASH_KEEP_DAYS)
        except OSError:
            pass
        return report
    raise last_error


def projects_to_clone(paths: Paths) -> list:
    """Projects in the manifest that have a git remote but no folder on this device (respecting profiles)."""
    device = Device.load(paths.device)
    manifest = Manifest.load(paths.manifest).active(device)
    return [pr for pr in manifest.projects if pr.remote and not Path(device.local_path(pr)).exists()]


def clone_missing(paths: Paths, strict: bool = True):
    """Clone every project from projects_to_clone. Returns (cloned_ids, [(id, error)]).
    With strict=True the first failure raises; otherwise failures are collected and the rest still run."""
    device = Device.load(paths.device)
    cloned, failed = [], []
    for pr in projects_to_clone(paths):
        target = Path(device.local_path(pr))
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            procs.run(["git", "clone", "--branch", pr.branch, pr.remote, str(target)],
                           check=True, capture_output=True, text=True)
            cloned.append(pr.id)
        except subprocess.CalledProcessError as e:
            if strict:
                raise
            lines = (e.stderr or "").strip().splitlines()
            failed.append((pr.id, lines[-1] if lines else "git clone failed"))
    return cloned, failed


def bootstrap(paths: Paths) -> list[str]:
    """Sync, clone any project from the manifest that is missing locally, sync again."""
    sync_once(paths)
    cloned, _ = clone_missing(paths)
    if cloned:
        sync_once(paths)
    return cloned
