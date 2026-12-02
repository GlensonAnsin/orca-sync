import argparse
import subprocess
import sys
from pathlib import Path

from . import autostart as autostart_mod
from . import notify, ui, views
from .agents.spec import load_specs
from .doctor import run_doctor
from .logfile import make_logger
from .pathmap import Project
from .sessions.run import sessions_sync
from .setup_cmd import run_setup
from .sync import Paths, add_project, bootstrap, detect_remote, init_repo, sync_once
from .watch import run_watch

HANDLERS = {}


def handler(name):
    def deco(fn):
        HANDLERS[name] = fn
        return fn
    return deco


def _print_report(rep, dry_run: bool) -> None:
    tag = "[dry-run] " if dry_run else ""
    print(f"{tag}pushed {len(rep.pushed)}, pulled {len(rep.pulled)}, "
          f"deleted {len(rep.deleted)}, trashed {len(rep.trashed)}, "
          f"conflicts {len(rep.conflicts)}, blocked {len(rep.blocked)}")
    for key in rep.conflicts:
        print(f"  conflict (local kept, other version saved to conflicts dir): {key}")
    for key in rep.deleted:
        print(f"  deleted from the sync repo (you deleted it here): {key}")
    for key in rep.trashed:
        print(f"  moved to trash (deleted on another device): {key}")
    for key, why in rep.blocked:
        print(f"  BLOCKED ({', '.join(why)}): {key}")


HELP_EPILOG = """start here
  (no command)          show the next step for this device
  setup                 set this device up (dry run until --yes)
  status                is everything fine?
  sync                  sync config now
  search TEXT           find an old conversation on any device

when something goes wrong
  conflicts, trash      review saved copies and recover deleted files
  backups, restore      look at history and bring an old version back
  doctor, health        check that everything is set up and working

optional extras
  projects              find and register your projects; `projects exclude ID` keeps one private
  profile               limit a device to some projects (work / personal)
  encrypt               encrypt the settings repo with age
  notify, health-task   desktop alerts and an hourly check
  autostart             start syncing at login
  agents                see which AI agents are synced
  install-prereqs       install Git, GitHub CLI, Python 3.12+ and Syncthing if missing
  install-syncthing     install only Syncthing (needed to sync conversations)
  orca-link             show your synced projects in Orca's sidebar

plumbing (you rarely need these)
  init, add-project, bootstrap, sessions-sync, watch
"""


def cmd_home(paths) -> int:
    from . import status
    info = None
    if paths.device.is_file():
        info = status.build_status(paths)
    print("\n".join(views.home_view(info)))
    return 0


def build_paths(a) -> Paths:
    root = Path(a.root)
    codex_home = Path(a.codex_home) if a.codex_home else Path.home() / ".codex"
    specs = [s for s in load_specs(root / "agents.json") if s.home_path().is_dir()]
    if a.session_agents:
        session_agents = tuple(x.strip() for x in a.session_agents.split(",") if x.strip())
    else:
        from .sessions import opencode as _oc
        agents = (["claude"] + (["codex"] if (codex_home / "sessions").is_dir() else [])
                  + (["opencode"] if _oc.find_command() else []))
        session_agents = tuple(agents)
    return Paths(Path(a.claude_home), root, Path(a.exchange) if a.exchange else None,
                 agents=specs, session_agents=session_agents,
                 codex_home=codex_home if a.codex_home else None)


def _install_autostart(paths) -> str:
    plan = autostart_mod.make_plan_for_paths(paths)
    autostart_mod.install(plan)
    return f"Autostart installed: {plan.path}"


@handler("init")
def cmd_init(paths, a):
    init_repo(paths, a.remote, a.base_dir, check_private=not a.skip_private_check)
    print(views.message("ok", f"initialised {paths.root}") if ui.rich() else f"initialised {paths.root}")


@handler("add-project")
def cmd_add_project(paths, a):
    remote = a.remote or (detect_remote(a.path) if a.path else "")
    add_project(paths, Project(a.id, remote, a.branch, profiles=a.profile or []), a.path)
    text = f"added {a.id} (remote: {remote or 'none'})"
    print(views.message("ok", text) if ui.rich() else text)


@handler("sync")
def cmd_sync(paths, a):
    with ui.working("syncing config"):
        rep = sync_once(paths, dry_run=a.dry_run, allow_mass_delete=a.allow_mass_delete)
    if ui.rich():
        print("\n".join(views.report_view(rep, a.dry_run)))
    else:
        _print_report(rep, a.dry_run)


def _orca_lines(paths) -> list:
    from . import orca_link
    res = orca_link.link_projects(paths)
    return [] if res["error"] else orca_link.describe(res)


def _link_orca(paths, dry_run=False, quiet=True) -> None:
    from . import orca_link
    res = orca_link.link_projects(paths, dry_run=dry_run)
    if quiet and res["error"]:
        return
    for line in orca_link.describe(res, dry_run):
        print(line)


@handler("orca-link")
def cmd_orca_link(paths, a):
    _link_orca(paths, dry_run=a.dry_run, quiet=False)


@handler("bootstrap")
def cmd_bootstrap(paths, a):
    with ui.working("syncing and cloning projects"):
        cloned = bootstrap(paths)
    text = "cloned: " + (", ".join(cloned) or "nothing new")
    print(views.message("ok", text) if ui.rich() else text)
    _link_orca(paths)


@handler("sessions-sync")
def cmd_sessions_sync(paths, a):
    with ui.working("syncing sessions"):
        exp, imp = sessions_sync(paths, dry_run=a.dry_run)
    if ui.rich():
        print("\n".join(views.sessions_view(exp, imp, a.dry_run)))
        return
    tag = "[dry-run] " if a.dry_run else ""
    print(f"{tag}exported {len(exp.exported)}, created {len(imp.created)}, "
          f"extended {len(imp.extended)}, forked {len(imp.forked)}, "
          f"live-skipped {len(exp.skipped_live) + len(imp.skipped_live)}")
    for name in sorted(set(exp.skipped_unknown) | set(imp.skipped_unknown)):
        print(f"  skipped unregistered project: {name}")


@handler("watch")
def cmd_watch(paths, a):
    log = make_logger(a.log_file) if a.log_file else print
    log("watching (Ctrl+C to stop)")
    try:
        run_watch(paths, interval=a.interval, config_every=a.config_every,
                  with_config=not a.no_config, log=log, lock_path=paths.lock_file, notifier=notify.default_notifier)
    except KeyboardInterrupt:
        log("stopped")


@handler("agents")
def cmd_agents(paths, a):
    print("claude: built in (skills, agents, commands, CLAUDE.md, keybindings, memory)")
    for spec in load_specs(paths.root / "agents.json"):
        home = spec.home_path()
        n = sum(1 for _ in spec.iter_rel_files())
        state = f"{n} syncable file(s)" if home.is_dir() else "not installed"
        print(f"{spec.id}: {home} -> {state}")
    print("session sync enabled for: " + ", ".join(paths.session_agents))


@handler("doctor")
def cmd_doctor(paths, a):
    results = run_doctor(paths)
    if ui.rich():
        print("\n".join(views.doctor_view(results)))
    else:
        for good, msg in results:
            print(("[ok]   " if good else "[todo] ") + msg)
    return 0 if all(good for good, _ in results) else 1


@handler("autostart")
def cmd_autostart(paths, a):
    plan = autostart_mod.make_plan_for_paths(paths)
    if a.action == "install":
        autostart_mod.install(plan)
        print(f"installed: {plan.path}")
    elif a.action == "uninstall":
        print(("removed: " if autostart_mod.uninstall(plan) else "not installed: ") + str(plan.path))
    else:
        st = autostart_mod.status(plan)
        print(f"autostart: {'installed' if st['installed'] else 'not installed'}"
              f"{'' if st['current'] or not st['installed'] else ' (out of date: run install)'}"
              f" [{st['path']}]")


@handler("setup")
def cmd_setup(paths, a):
    if ui.rich():
        print("\n".join(ui.banner()) + "\n")
    return run_setup(paths, remote=a.remote or "", projects=a.project or [], base_dir=a.base_dir,
                     skip_private_check=a.skip_private_check, autostart=not a.no_autostart,
                     yes=a.yes, auto_projects=a.auto_projects, install_autostart=_install_autostart,
                     link_orca=_orca_lines)


@handler("status")
def cmd_status(paths, a):
    from . import status
    info = status.build_status(paths)
    if ui.rich():
        pending = status.check_pending(paths) if a.check else None
        print("\n".join(views.status_view(info, pending)))
    else:
        for line in status.format_status(info):
            print(line)
        if a.check:
            for line in status.check_pending(paths):
                print(line)
    return 1 if status.needs_attention(info) else 0


@handler("conflicts")
def cmd_conflicts(paths, a):
    from . import conflicts
    if a.action == "list":
        entries = conflicts.list_entries(paths)
        if ui.rich():
            print("\n".join(views.entries_view(
                entries, lambda e: ui.paint("differs", "yellow") if conflicts.differs(paths, e)
                else ui.paint("same as local", "gray"))))
        else:
            for e in entries:
                flag = "differs" if conflicts.differs(paths, e) else "same as local"
                print(f"{e.stamp}  {e.key}  [{flag}]")
        print(f"{len(entries)} saved conflict copy/copies")
    elif a.action == "diff":
        _need_key(a)
        print(conflicts.diff(paths, a.key, a.at) or "(no differences)")
    elif a.action == "restore":
        _need_key(a)
        print(f"restored {conflicts.restore(paths, a.key, a.at)} (previous file saved as a conflict copy)")
    else:
        print(f"removed {conflicts.clear(paths, a.older_than)} file(s)")


def _need_key(a):
    if not a.key:
        raise RuntimeError(f"`{a.cmd} {a.action}` needs a KEY (see `{a.cmd} list`)")


@handler("trash")
def cmd_trash(paths, a):
    from . import trash
    if a.action == "list":
        entries = trash.list_entries(paths)
        if ui.rich():
            print("\n".join(views.entries_view(entries)))
        else:
            for e in entries:
                print(f"{e.stamp}  {e.key}")
        print(f"{len(entries)} file(s) in trash")
    elif a.action == "restore":
        _need_key(a)
        print(f"restored {trash.restore(paths, a.key, a.at)} (the next sync republishes it)")
    else:
        print(f"removed {trash.purge(paths, a.older_than)} file(s)")


@handler("projects")
def cmd_projects(paths, a):
    from .pathmap import Device, Manifest, Project
    from .projects_discover import discover, format_candidates
    from .sync import add_projects
    if not paths.device.is_file():
        raise RuntimeError("not initialised: run `init` (or `setup`) first")
    cands = discover(paths, Manifest.load(paths.manifest), Device.load(paths.device))
    if a.action in ("exclude", "include"):
        from . import profiles
        if not a.ids:
            raise RuntimeError(f"`projects {a.action}` needs at least one project ID (see `projects discover`)")
        known = {c.id for c in cands} | {p.id for p in Manifest.load(paths.manifest).projects}
        if a.action == "exclude":
            unknown = [i for i in a.ids if i not in known]
            if unknown:
                raise RuntimeError("unknown project(s): " + ", ".join(unknown) + " (see `projects discover`)")
        changed = profiles.set_excluded(paths, a.ids, a.action == "exclude")
        done = "kept on this device only" if a.action == "exclude" else "shared again"
        text = (f"{', '.join(changed)}: {done}" if changed else "nothing changed")
        print(views.message("ok", text) if ui.rich() else text)
        if a.action == "exclude" and changed:
            print("From now on its memory and chats are neither sent to nor taken from other devices. "
                  "Anything already shared before stays where it is.")
        return
    if a.action == "remove":
        from .sync import remove_projects
        if not a.ids:
            raise RuntimeError("`projects remove` needs at least one project ID (see `projects list`)")
        gone = remove_projects(paths, a.ids)
        text = (f"{', '.join(gone)}: no longer synced" if gone else "nothing changed")
        print(views.message("ok", text) if ui.rich() else text)
        if gone:
            print("This applies to all your computers. Saved memory stays in the repo and no files were deleted.")
        return
    if a.action == "list":
        from . import profiles
        for line in profiles.describe(paths):
            print(line)
        return
    if a.action == "discover":
        if ui.rich():
            print("\n".join(views.candidates_view(cands)))
        else:
            for line in format_candidates(cands):
                print(line)
        print(f"{len(cands)} candidate(s), {sum(1 for c in cands if not c.registered)} not registered")
        return
    if not a.all and not a.only:
        raise RuntimeError("pass --all or --only ID[,ID]")
    wanted = None if a.all else {x.strip() for x in a.only.split(",") if x.strip()}
    if wanted:
        unknown = wanted - {c.id for c in cands}
        if unknown:
            raise RuntimeError("unknown candidate id(s): " + ", ".join(sorted(unknown)))
    chosen = [c for c in cands if not c.registered and not c.excluded and (wanted is None or c.id in wanted)]
    for line in format_candidates(chosen):
        print(("would add: " if a.dry_run else "adding:    ") + line)
    if chosen and not a.dry_run:
        add_projects(paths, [(Project(c.id, c.remote), c.path) for c in chosen])
    print(f"{len(chosen)} project(s) {'would be ' if a.dry_run else ''}registered")


@handler("notify")
def cmd_notify(paths, a):
    from .pathmap import Device
    if a.action == "test":
        ok = notify.send("orca-sync", "Test notification")
        print("notification sent" if ok else "could not send a notification on this system")
        return 0 if ok else 1
    if not paths.device.is_file():
        raise RuntimeError("not initialised: run `init` (or `setup`) first")
    dev = Device.load(paths.device)
    dev.notify = a.action == "on"
    dev.save(paths.device)
    print(f"notifications {'on' if dev.notify else 'off'}")


@handler("health")
def cmd_health(paths, a):
    import time
    from . import health
    from .lock import acquire_singleton

    def once():
        checks = health.run_health(paths)
        if ui.rich():
            print("\n".join(views.health_view(checks)))
        else:
            for line in health.format_checks(checks):
                print(line)
        if a.notify:
            health.notify_if_needed(paths, checks)
        return health.overall(checks)

    if not a.loop:
        return once()
    with acquire_singleton(paths.root / "health.lock"):
        while True:
            once()
            time.sleep(a.every)


@handler("health-task")
def cmd_health_task(paths, a):
    from . import scheduler
    plan = scheduler.make_plan_for_paths(paths)
    if a.action == "install":
        how = scheduler.install(plan)
        print("hourly health check scheduled" if how == "scheduled"
              else "the OS scheduler refused a non-admin task; installed a hidden startup loop instead")
    elif a.action == "uninstall":
        print("removed" if scheduler.uninstall(plan) else "not installed")
    else:
        st = scheduler.status(plan)
        print(f"health task: {'installed (' + st['via'] + ')' if st['installed'] else 'not installed'}")


@handler("backups")
def cmd_backups(paths, a):
    from . import backups
    if a.action == "list":
        items = backups.list_backups(paths, a.limit)
        if ui.rich():
            print("\n".join(views.backups_view(items)))
        else:
            for b in items:
                print(f"{b.commit[:10]}  {b.when}  {b.files:>3} file(s)  {b.subject}")
    else:
        print(f"snapshot created and pushed: {backups.snapshot(paths, a.name or '')}")


@handler("restore")
def cmd_restore(paths, a):
    from . import backups
    items = backups.restore(paths, a.at, key=a.key, all_=a.all, dry_run=a.dry_run)
    for i in items:
        if i.status != "same":
            print(f"{'would restore' if a.dry_run and i.status == 'restored' else i.status:<14} {i.key}")
    n = sum(1 for i in items if i.status == "restored")
    print(f"{n} file(s) {'would be ' if a.dry_run else ''}restored; originals saved under {paths.restore_backups_dir}"
          if n and not a.dry_run else f"{n} file(s) {'would be ' if a.dry_run else ''}restored")


@handler("profile")
def cmd_profile(paths, a):
    from . import profiles
    if not paths.device.is_file():
        raise RuntimeError("not initialised: run `init` (or `setup`) first")
    if a.action == "set":
        profiles.set_device_profiles(paths, a.names)
    for line in profiles.describe(paths):
        print(line)


@handler("search")
def cmd_search(paths, a):
    from . import session_search
    hits = session_search.search(paths, a.query, regex=a.regex, agent=a.agent, project=a.project,
                                 since_days=a.since, limit=a.limit, context=a.context)
    if ui.rich():
        print("\n".join(views.search_view(hits, a.query, a.regex, a.limit)))
        return
    for line in session_search.format_hits(hits):
        print(line)
    print(f"{len(hits)} match(es)" + (" (limit reached)" if len(hits) >= a.limit else ""))


@handler("encrypt")
def cmd_encrypt(paths, a):
    from . import crypto
    if a.action == "init":
        print(f"key created at {paths.identity_file}\npublic key: {crypto.init_key(paths)}\n"
              "BACK UP THIS FILE: without it the encrypted repo cannot be read. Never put it in the sync repo.")
    elif a.action == "import-key":
        if not a.path:
            raise RuntimeError("usage: encrypt import-key PATH")
        crypto.import_key(paths, a.path, force=a.force)
        print(f"key installed at {paths.identity_file}")
    elif a.action == "enable":
        for line in crypto.enable(paths, dry_run=not a.yes):
            print(line)
        if not a.yes:
            print("Dry run only. Re-run with --yes to encrypt the repo contents (every other device then needs the key).")
    else:
        for line in crypto.status_lines(paths):
            print(line)


@handler("install-prereqs")
def cmd_install_prereqs(paths, a):
    from . import prereqs
    return prereqs.run_prereqs(autostart_mod.detect_system(), a.yes, with_syncthing=not a.no_syncthing)


@handler("install-syncthing")
def cmd_install_syncthing(paths, a):
    from . import syncthing
    return syncthing.run_install(autostart_mod.detect_system(), a.yes)


# <<handlers>>


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="orca_sync", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Keep your projects, AI-agent settings, memory and sessions in step across devices.",
        epilog=HELP_EPILOG)
    ap.add_argument("--claude-home", default=str(Path.home() / ".claude"))
    ap.add_argument("--root", default=str(Path.home() / ".orca-sync"))
    ap.add_argument("--exchange", default=None)
    ap.add_argument("--codex-home", default=None)
    ap.add_argument("--session-agents", default=None,
                    help="comma list, e.g. claude,codex (default: auto-detect)")
    sub = ap.add_subparsers(dest="cmd", metavar="command")

    p = sub.add_parser("init")
    p.add_argument("--remote", required=True)
    p.add_argument("--base-dir", default=str(Path.home() / "orca" / "projects"))
    p.add_argument("--skip-private-check", action="store_true")

    p = sub.add_parser("add-project")
    p.add_argument("id")
    p.add_argument("--path")
    p.add_argument("--remote")
    p.add_argument("--branch", default="main")
    p.add_argument("--profile", action="append", help="only devices with this profile sync the project (repeatable)")

    p = sub.add_parser("sync")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--allow-mass-delete", action="store_true")

    sub.add_parser("bootstrap")

    p = sub.add_parser("sessions-sync")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("watch")
    p.add_argument("--interval", type=int, default=30)
    p.add_argument("--config-every", type=int, default=600)
    p.add_argument("--no-config", action="store_true")
    p.add_argument("--log-file", default=None)

    sub.add_parser("doctor")
    sub.add_parser("agents")

    p = sub.add_parser("autostart")
    p.add_argument("action", choices=["install", "uninstall", "status"])

    p = sub.add_parser("setup")
    p.add_argument("--remote")
    p.add_argument("--project", action="append", metavar="ID=PATH")
    p.add_argument("--base-dir", default=str(Path.home() / "orca" / "projects"))
    p.add_argument("--skip-private-check", action="store_true")
    p.add_argument("--no-autostart", action="store_true")
    p.add_argument("--auto-projects", action="store_true")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("status")
    p.add_argument("--check", action="store_true", help="also run dry-runs and show pending work")

    p = sub.add_parser("conflicts")
    p.add_argument("action", choices=["list", "diff", "restore", "clear"])
    p.add_argument("key", nargs="?")
    p.add_argument("--at")
    p.add_argument("--older-than", type=int, dest="older_than")

    p = sub.add_parser("trash")
    p.add_argument("action", choices=["list", "restore", "purge"])
    p.add_argument("key", nargs="?")
    p.add_argument("--at")
    p.add_argument("--older-than", type=int, dest="older_than")

    p = sub.add_parser("projects")
    p.add_argument("action", choices=["discover", "add", "exclude", "include", "remove", "list"])
    p.add_argument("ids", nargs="*", help="project IDs for exclude / include / remove")
    p.add_argument("--all", action="store_true")
    p.add_argument("--only")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("notify")
    p.add_argument("action", choices=["on", "off", "test"])

    p = sub.add_parser("health")
    p.add_argument("--notify", action="store_true")
    p.add_argument("--loop", action="store_true")
    p.add_argument("--every", type=int, default=3600)

    p = sub.add_parser("health-task")
    p.add_argument("action", choices=["install", "uninstall", "status"])

    p = sub.add_parser("backups")
    p.add_argument("action", choices=["list", "snapshot"])
    p.add_argument("name", nargs="?")
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("restore")
    p.add_argument("--at", required=True, help="commit, snapshot tag or date YYYY-MM-DD[THH:MM]")
    p.add_argument("--key")
    p.add_argument("--all", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("profile")
    p.add_argument("action", choices=["show", "set"])
    p.add_argument("names", nargs="*", help="profile names for `set` (none = take everything)")

    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--regex", action="store_true")
    p.add_argument("--agent", choices=["claude", "codex"])
    p.add_argument("--project")
    p.add_argument("--since", type=int, help="only sessions modified in the last N days")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--context", type=int, default=80)

    p = sub.add_parser("encrypt")
    p.add_argument("action", choices=["init", "import-key", "enable", "status"])
    p.add_argument("path", nargs="?")
    p.add_argument("--force", action="store_true")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("install-prereqs")
    p.add_argument("--yes", action="store_true", help="actually install (otherwise a dry run)")
    p.add_argument("--no-syncthing", action="store_true", help="do not check for or install Syncthing")

    p = sub.add_parser("install-syncthing")
    p.add_argument("--yes", action="store_true", help="actually install (otherwise a dry run)")

    p = sub.add_parser("orca-link")
    p.add_argument("--dry-run", action="store_true")

    # <<parsers>>

    a = ap.parse_args(argv)
    try:
        paths = build_paths(a)
        if a.cmd is None:
            return cmd_home(paths)
        return HANDLERS[a.cmd](paths, a) or 0
    except (RuntimeError, subprocess.CalledProcessError) as e:
        print(views.error(str(e)) if ui.rich(sys.stderr) else f"error: {e}", file=sys.stderr)
        return 1
