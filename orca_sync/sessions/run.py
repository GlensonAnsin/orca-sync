from .. import status
from ..pathmap import Device, Manifest, PathMapper
from .adapters import ClaudeSessions, CodexSessions
from .export import export_all
from .importer import import_all


def load_device(paths) -> Device:
    device = Device.load(paths.device)
    if device.ensure_id():
        device.save(paths.device)
    return device


def build_adapters(paths, manifest, device, mapper) -> list:
    adapters = []
    if "claude" in paths.session_agents:
        adapters.append(ClaudeSessions(paths.claude_home, mapper))
    if "codex" in paths.session_agents:
        adapters.append(CodexSessions(paths.codex, manifest, device))
    return adapters


def sessions_sync(paths, dry_run=False, now=None, quiet_secs=30):
    manifest = Manifest.load(paths.manifest)
    device = load_device(paths)
    manifest = manifest.active(device)
    mapper = PathMapper(manifest, device)
    adapters = build_adapters(paths, manifest, device, mapper)
    exp = export_all(adapters, paths.exchange, paths.tmp_dir, device.device_id, manifest,
                     device, max_age_days=device.max_age_days, quiet_secs=quiet_secs,
                     now=now, dry_run=dry_run)
    imp = import_all(adapters, paths.exchange, paths.tmp_dir, device.device_id, manifest,
                     device, paths.import_state, quiet_secs=quiet_secs, now=now,
                     dry_run=dry_run)
    if "opencode" in paths.session_agents:
        from . import opencode
        cmd = opencode.find_command()
        if cmd:
            client = opencode.Client(cmd)
            oexp = opencode.export_opencode(client, paths.exchange, paths.tmp_dir, device.device_id,
                                            manifest, device, max_age_days=device.max_age_days,
                                            quiet_secs=quiet_secs, now=now, dry_run=dry_run)
            oimp = opencode.import_opencode(client, paths.exchange, paths.tmp_dir, device.device_id,
                                            manifest, device, paths.import_state, dry_run=dry_run)
            exp.exported += oexp.exported
            exp.skipped_live += oexp.skipped_live
            exp.skipped_old += oexp.skipped_old
            imp.created += oimp.created
            imp.skipped_unknown += oimp.skipped_unknown
            imp.errors += oimp.errors
    if not dry_run:
        status.record_sessions(paths, exp, imp)
    return exp, imp
