"""Styled terminal views for the CLI. Each returns a list of lines; nothing here prints or does I/O.

The commands use these only when `ui.rich()` is true, so piped output keeps its plain text form.
"""
import re

from . import ui
from .status import _ago, needs_attention


def message(kind: str, text: str) -> str:
    return ui.line(kind, text)


def error(text: str) -> str:
    return ui.paint(ui.sym("fail") + " error: ", "red", "bold") + text


def _label(text: str) -> str:
    return ui.paint(text.ljust(15), "gray")


def _counts(pairs) -> str:
    parts = [f"{ui.paint(sym, *tone)} {n} {name}" for sym, tone, n, name in pairs if n]
    return "   ".join(parts)


# ---- status ----------------------------------------------------------------
def status_view(info: dict, pending=None) -> list:
    now = info["now"]
    cfg, ses = info.get("config"), info.get("sessions")
    up, down = ui.sym("up"), ui.sym("down")
    rows = []
    running = info["watcher_running"]
    rows.append(f"{_label('Watcher')}{ui.paint(ui.sym('dot') if running else ui.sym('ring'), 'green' if running else 'yellow')} "
                + ("running" if running else ui.paint("not running", "yellow")))
    inst = info["autostart_installed"]
    rows.append(f"{_label('Autostart')}{ui.paint(ui.sym('dot') if inst else ui.sym('ring'), 'green' if inst else 'gray')} "
                + ("installed" if inst else ui.paint("not installed", "gray")))
    if cfg:
        detail = _counts([(up, ("green",), cfg["pushed"], "pushed"), (down, ("sky",), cfg["pulled"], "pulled"),
                          (ui.sym("fail"), ("red",), cfg.get("deleted", 0), "deleted"),
                          (ui.sym("warn"), ("yellow",), cfg["conflicts"], "conflicts")]) or ui.paint("no changes", "gray")
        rows.append(f"{_label('Config sync')}{ui.paint(_ago(now - cfg['at']), 'bold')}   {detail}")
    else:
        rows.append(f"{_label('Config sync')}{ui.paint('never', 'yellow')}")
    if ses and "at" in ses:
        detail = _counts([(up, ("green",), ses["exported"], "exported"), (down, ("sky",), ses["created"], "created"),
                          (ui.sym("sync"), ("teal",), ses["extended"], "extended"),
                          (ui.sym("warn"), ("yellow",), ses["forked"], "forked")]) or ui.paint("no changes", "gray")
        rows.append(f"{_label('Session sync')}{ui.paint(_ago(now - ses['at']), 'bold')}   {detail}")
    else:
        rows.append(f"{_label('Session sync')}{ui.paint('never', 'yellow')}")
    if info["devices"]:
        for d in info["devices"]:
            seen = _ago(now - d["last_export"]) if d["last_export"] else "never exported"
            rows.append(f"{_label('Other device')}{ui.paint(d['id'], 'sky')}  last export {seen}")
    else:
        rows.append(f"{_label('Other devices')}{ui.paint('none seen in the exchange folder', 'gray')}")
    rows.append(f"{_label('Housekeeping')}{ui.paint(str(info['forks']) + ' forked session(s), ' + str(info['trash']) + ' file(s) in trash', 'gray')}")

    out = ui.banner() + [""]
    out += ui.box(rows, f"device {info['device_id'] or '(not initialised)'}")

    todo = []
    for section, label in ((cfg, "config sync"), (ses, "session sync")):
        if section and section.get("error"):
            todo.append(f"{label} error: {section['error']}")
    for key, why in (cfg or {}).get("blocked", []):
        todo.append(f"blocked ({', '.join(why)}): {key}")
    if info["conflicts"]:
        todo.append(f"{info['conflicts']} saved conflict copy/copies (run `conflicts list`)")
    if todo:
        out.append("")
        out += ui.box([ui.line("warn", t) for t in todo], "needs attention", tone=("yellow",))
    elif not cfg:
        out += ["", ui.line("info", "nothing synced yet: run `python -m orca_sync sync --dry-run`, then `sync`")]
    else:
        out += ["", ui.line("ok", "everything is in order")]
    if pending:
        out += ["", ui.rule("pending")] + [f"  {ui.paint(ui.sym('arrow'), 'teal')} {p}" for p in pending]
    return out


# ---- sync reports ----------------------------------------------------------
def report_view(rep, dry_run: bool) -> list:
    up, down = ui.sym("up"), ui.sym("down")
    counts = _counts([(up, ("green",), len(rep.pushed), "pushed"), (down, ("sky",), len(rep.pulled), "pulled"),
                      (ui.sym("fail"), ("red",), len(rep.deleted), "deleted"),
                      (ui.sym("info"), ("gray",), len(rep.trashed), "trashed"),
                      (ui.sym("warn"), ("yellow",), len(rep.conflicts), "conflicts"),
                      (ui.sym("fail"), ("red",), len(rep.blocked), "blocked")])
    prefix = ui.paint("dry run  ", "magenta", "bold") if dry_run else ""
    head = ui.line("ok", f"{prefix}{counts}") if counts else ui.line("ok", f"{prefix}already in sync")
    out = [head]
    for key in rep.conflicts:
        out.append("  " + ui.line("warn", f"conflict, local kept and the other version saved: {ui.paint(key, 'bold')}"))
    for key in rep.deleted:
        out.append("  " + ui.line("info", f"deleted from the sync repo (you deleted it here): {key}"))
    for key in rep.trashed:
        out.append("  " + ui.line("info", f"moved to trash (deleted on another device): {key}"))
    for key, why in rep.blocked:
        out.append("  " + ui.line("fail", f"blocked ({', '.join(why)}): {ui.paint(key, 'bold')}"))
    return out


def sessions_view(exp, imp, dry_run: bool) -> list:
    up, down = ui.sym("up"), ui.sym("down")
    live = len(exp.skipped_live) + len(imp.skipped_live)
    counts = _counts([(up, ("green",), len(exp.exported), "exported"), (down, ("sky",), len(imp.created), "created"),
                      (ui.sym("sync"), ("teal",), len(imp.extended), "extended"),
                      (ui.sym("warn"), ("yellow",), len(imp.forked), "forked"),
                      (ui.sym("info"), ("gray",), live, "still active")])
    prefix = ui.paint("dry run  ", "magenta", "bold") if dry_run else ""
    out = [ui.line("ok", f"{prefix}{counts}" if counts else f"{prefix}sessions are up to date")]
    for name in sorted(set(exp.skipped_unknown) | set(imp.skipped_unknown)):
        out.append("  " + ui.line("info", f"skipped unregistered project: {name}"))
    for key in getattr(imp, "errors", []):
        out.append("  " + ui.line("fail", f"could not import: {key}"))
    return out


# ---- health / doctor -------------------------------------------------------
def health_view(checks) -> list:
    kinds = {0: "ok", 1: "warn", 2: "fail"}
    out = [ui.rule("health")]
    w = max([len(c.name) for c in checks] + [8]) + 2
    for c in checks:
        out.append(f"{ui.mark(kinds[c.level])} {ui.paint(c.name.ljust(w), 'bold')}{c.message}")
    worst = max((c.level for c in checks), default=0)
    bad = sum(1 for c in checks if c.level)
    summary = {0: ui.line("ok", ui.paint("all checks passed", "green", "bold")),
               1: ui.line("warn", ui.paint(f"{bad} warning(s)", "yellow", "bold")),
               2: ui.line("fail", ui.paint(f"{bad} problem(s), at least one failing", "red", "bold"))}[worst]
    return out + ["", summary]


def doctor_view(results) -> list:
    out = [ui.rule("doctor")]
    for good, msg in results:
        out.append(f"{ui.mark('ok' if good else 'warn')} {msg if good else ui.paint(msg, 'yellow')}")
    todo = sum(1 for g, _ in results if not g)
    out += ["", ui.line("ok", ui.paint("ready", "green", "bold")) if not todo
            else ui.line("warn", ui.paint(f"{todo} thing(s) to do", "yellow", "bold"))]
    return out


# ---- lists -----------------------------------------------------------------
def candidates_view(cands, verb: str = "") -> list:
    rows = []
    for c in cands:
        state = ui.paint("registered", "gray") if c.registered else ui.paint("new", "green", "bold")
        if c.nested_in:
            state += ui.paint(" in " + c.nested_in, "gray")
        if c.excluded:
            state = ui.paint("excluded", "yellow", "bold") + ui.paint(" (stays on this device)", "gray")
        rows.append((ui.paint(c.id, "bold"), c.path, state, "+".join(c.sources), c.remote))
    if not rows:
        return [ui.line("info", "no projects found")]
    return ui.table(("id", "path", "state", "agents", "remote"), rows, max_col=40)


def backups_view(items) -> list:
    rows = [(ui.paint(b.commit[:10], "teal"), b.when[:16].replace("T", " "), str(b.files), b.subject) for b in items]
    return ui.table(("commit", "when", "files", "subject"), rows) if rows else [ui.line("info", "no history yet")]


def entries_view(entries, extra=None) -> list:
    rows = [(ui.paint(e.stamp, "teal"), e.key) + ((extra(e),) if extra else ()) for e in entries]
    headers = ("when", "file") + (("state",) if extra else ())
    return ui.table(headers, rows, max_col=70) if rows else [ui.line("ok", "nothing here")]


def search_view(hits, query: str, regex: bool, limit: int) -> list:
    try:
        rx = re.compile(query if regex else re.escape(query), re.IGNORECASE)
    except re.error:
        rx = None
    out = []
    for h in hits:
        head = (f"{ui.paint('[' + h.agent + ']', 'teal', 'bold')} {ui.paint(h.project, 'bold')}  "
                f"{ui.paint(h.session_id[:8], 'gray')}  {ui.paint(h.timestamp[:16].replace('T', ' '), 'gray')}  "
                f"{ui.paint(', '.join(h.devices), 'sky')}")
        snippet = h.snippet
        if rx is not None and ui.rich():
            snippet = rx.sub(lambda m: ui.paint(m.group(0), "bold", "yellow"), snippet)
        out += [head, f"   {ui.paint(h.role + ':', 'gray')} {snippet}", ""]
    n = len(hits)
    out.append(ui.line("ok" if n else "info", f"{n} match(es)" + (" (limit reached)" if n >= limit else "")))
    return out


# ---- start here ------------------------------------------------------------
def home_view(info=None) -> list:
    """What `python -m orca_sync` shows with no command: the next step, not a list of 25 commands."""
    cmd = "python -m orca_sync"
    out = ui.banner() + [""]
    if info is None:
        steps = [
            f"{ui.paint('1', 'teal', 'bold')}  Create a private place for your settings (first device only):",
            f"   {ui.paint('gh repo create orca-sync-config --private', 'bold')}",
            "",
            f"{ui.paint('2', 'teal', 'bold')}  Set this device up (finds and downloads your projects, then syncs by itself):",
            f"   {ui.paint(cmd + ' setup --remote <your-repo-url> --auto-projects --yes', 'bold')}",
            "",
            ui.paint("Another device? Skip step 1 and run the same command in step 2.", "gray"),
        ]
        out += ui.box(steps, "welcome: set this device up in two steps")
        return out
    now = info["now"]
    cfg = info.get("config")
    state = ui.line("ok", "syncing in the background") if info["watcher_running"] else \
        ui.line("warn", f"not running in the background yet: run {ui.paint(cmd + ' autostart install', 'bold')}")
    last = f"last sync {_ago(now - cfg['at'])}" if cfg else "nothing synced yet"
    out += [f"device {ui.paint(info['device_id'], 'sky')}   {ui.paint(last, 'gray')}", state]
    if needs_attention(info):
        out.append(ui.line("warn", f"something needs attention: run {ui.paint(cmd + ' status', 'bold')}"))
    out.append("")
    rows = [
        (ui.paint("status", "bold", "teal"), "is everything fine?"),
        (ui.paint("sync", "bold", "teal"), "sync now (the background watcher also does it automatically)"),
        (ui.paint('search "text"', "bold", "teal"), "find an old conversation on any of your devices"),
        (ui.paint("restore --at DATE --all --dry-run", "bold", "teal"), "preview getting an older version of your settings back"),
    ]
    out += ui.box([f"{pad_}  {desc}" for pad_, desc in [(ui.pad(a, 42), b) for a, b in rows]],
                  "the only commands you need")
    out += ["", ui.paint(f"Everything else is optional. See all commands: {cmd} --help", "gray")]
    return out
