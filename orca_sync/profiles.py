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


def describe(paths) -> list:
    device = Device.load(paths.device)
    manifest = Manifest.load(paths.manifest)
    active = {p.id for p in manifest.active(device).projects}
    lines = ["device profiles: " + (", ".join(device.profiles) if device.profiles else "(none: all projects)")]
    for p in manifest.projects:
        lines.append(f"  {p.id:<28} profiles: {', '.join(p.profiles) if p.profiles else '(everywhere)'}  "
                     f"[{'active' if p.id in active else 'inactive on this device'}]")
    return lines
