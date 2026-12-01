from .pathmap import Manifest
from .sessions.run import load_device


def run_doctor(paths) -> list[tuple[bool, str]]:
    checks = []
    ex = paths.exchange
    checks.append((ex.is_dir(), f"exchange folder exists: {ex}"))
    checks.append(((ex / ".stfolder").is_dir(),
                   "Syncthing marker (.stfolder) present: share this folder in Syncthing"))
    checks.append((paths.device.is_file(), "device.json exists (run `init` first)"))
    if paths.device.is_file():
        checks.append((bool(load_device(paths).device_id), "device id set"))
    n = len(Manifest.load(paths.manifest).projects) if paths.manifest.is_file() else 0
    checks.append((n > 0, f"{n} project(s) registered (run `add-project`)"))
    return checks
