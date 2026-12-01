"""Device and project profiles ("work", "personal", ...)."""
from .pathmap import Device, Manifest


def set_device_profiles(paths, names) -> None:
    clean = []
    for n in names:
        n = n.strip()
        if n and n not in clean:
            clean.append(n)
    device = Device.load(paths.device)
    device.profiles = clean
    device.save(paths.device)


def set_excluded(paths, ids, excluded: bool) -> list:
    """Keep (excluded=True) or stop keeping (False) projects on this device only. Returns the ids changed."""
    device = Device.load(paths.device)
    changed = []
    for pid in ids:
        pid = pid.strip()
        if not pid:
            continue
        if excluded and pid not in device.exclude:
            device.exclude.append(pid)
            changed.append(pid)
        elif not excluded and pid in device.exclude:
            device.exclude.remove(pid)
            changed.append(pid)
    device.save(paths.device)
    return changed


def describe(paths) -> list:
    device = Device.load(paths.device)
    manifest = Manifest.load(paths.manifest)
    active = {p.id for p in manifest.active(device).projects}
    lines = ["device profiles: " + (", ".join(device.profiles) if device.profiles else "(none: all projects)")]
    for p in manifest.projects:
        state = ("excluded: stays on this device" if p.id in device.exclude
                 else "active" if p.id in active else "inactive on this device")
        lines.append(f"  {p.id:<28} profiles: {', '.join(p.profiles) if p.profiles else '(everywhere)'}  [{state}]")
    known = {p.id for p in manifest.projects}
    for pid in device.exclude:
        if pid not in known:
            lines.append(f"  {pid:<28} (not registered)  [excluded: stays on this device]")
    return lines
