from ..pathmap import Device, Manifest, PathMapper
from .export import export_sessions
from .importer import import_sessions


def load_device(paths) -> Device:
    device = Device.load(paths.device)
    if device.ensure_id():
        device.save(paths.device)
    return device


def sessions_sync(paths, dry_run=False, now=None, quiet_secs=30):
    manifest = Manifest.load(paths.manifest)
    device = load_device(paths)
    mapper = PathMapper(manifest, device)
    exp = export_sessions(paths.claude_home, paths.exchange, paths.tmp_dir, device.device_id,
                          mapper, manifest, device, max_age_days=device.max_age_days,
                          quiet_secs=quiet_secs, now=now, dry_run=dry_run)
    imp = import_sessions(paths.claude_home, paths.exchange, paths.tmp_dir, device.device_id,
                          mapper, manifest, device, paths.import_state,
                          quiet_secs=quiet_secs, now=now, dry_run=dry_run)
    return exp, imp
