import argparse
import subprocess
import sys
from pathlib import Path

from .doctor import run_doctor
from .pathmap import Project
from .sessions.run import sessions_sync
from .sync import Paths, add_project, bootstrap, init_repo, sync_once
from .watch import run_watch


def _detect_remote(path: str) -> str:
    r = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def _print_report(rep, dry_run: bool) -> None:
    tag = "[dry-run] " if dry_run else ""
    print(f"{tag}pushed {len(rep.pushed)}, pulled {len(rep.pulled)}, "
          f"conflicts {len(rep.conflicts)}, blocked {len(rep.blocked)}")
    for key in rep.conflicts:
        print(f"  conflict (local kept, other version saved to conflicts dir): {key}")
    for key, why in rep.blocked:
        print(f"  BLOCKED (looks like a secret: {', '.join(why)}): {key}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="orca_sync")
    ap.add_argument("--claude-home", default=str(Path.home() / ".claude"))
    ap.add_argument("--root", default=str(Path.home() / ".orca-sync"))
    ap.add_argument("--exchange", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init")
    p.add_argument("--remote", required=True)
    p.add_argument("--base-dir", default=str(Path.home() / "orca" / "projects"))
    p.add_argument("--skip-private-check", action="store_true")

    p = sub.add_parser("add-project")
    p.add_argument("id")
    p.add_argument("--path")
    p.add_argument("--remote")
    p.add_argument("--branch", default="main")

    p = sub.add_parser("sync")
    p.add_argument("--dry-run", action="store_true")

    sub.add_parser("bootstrap")

    p = sub.add_parser("sessions-sync")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("watch")
    p.add_argument("--interval", type=int, default=30)
    p.add_argument("--config-every", type=int, default=600)
    p.add_argument("--no-config", action="store_true")

    sub.add_parser("doctor")

    a = ap.parse_args(argv)
    paths = Paths(Path(a.claude_home), Path(a.root), Path(a.exchange) if a.exchange else None)
    try:
        if a.cmd == "init":
            init_repo(paths, a.remote, a.base_dir, check_private=not a.skip_private_check)
            print(f"initialised {paths.root}")
        elif a.cmd == "add-project":
            remote = a.remote or (_detect_remote(a.path) if a.path else "")
            add_project(paths, Project(a.id, remote, a.branch), a.path)
            print(f"added {a.id} (remote: {remote or 'none'})")
        elif a.cmd == "sync":
            _print_report(sync_once(paths, dry_run=a.dry_run), a.dry_run)
        elif a.cmd == "bootstrap":
            cloned = bootstrap(paths)
            print("cloned: " + (", ".join(cloned) or "nothing new"))
        elif a.cmd == "sessions-sync":
            exp, imp = sessions_sync(paths, dry_run=a.dry_run)
            tag = "[dry-run] " if a.dry_run else ""
            print(f"{tag}exported {len(exp.exported)}, created {len(imp.created)}, "
                  f"extended {len(imp.extended)}, forked {len(imp.forked)}, "
                  f"live-skipped {len(exp.skipped_live) + len(imp.skipped_live)}")
            for name in sorted(set(exp.skipped_unknown) | set(imp.skipped_unknown)):
                print(f"  skipped unregistered project: {name}")
        elif a.cmd == "watch":
            print("watching (Ctrl+C to stop)")
            try:
                run_watch(paths, interval=a.interval, config_every=a.config_every,
                          with_config=not a.no_config)
            except KeyboardInterrupt:
                print("stopped")
        elif a.cmd == "doctor":
            ok = True
            for good, msg in run_doctor(paths):
                print(("[ok]   " if good else "[todo] ") + msg)
                ok = ok and good
            return 0 if ok else 1
    except (RuntimeError, subprocess.CalledProcessError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0
