import os
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project, encode_path
from orca_sync.sessions.run import load_device, sessions_sync
from orca_sync.sync import Paths
from orca_sync.watch import run_watch

SID = "22222222-2222-2222-2222-222222222222"
WIN_ROOT = r"C:\Users\a\app"
POSIX_ROOT = "/home/b/app"


def make(tmp: Path, name: str, root: str, exchange: Path) -> Paths:
    home, base = tmp / name / "claude", tmp / name / "orca-sync"
    (base / "repo").mkdir(parents=True)
    home.mkdir(parents=True)
    paths = Paths(home, base, exchange)
    Manifest([Project("app")]).save(paths.manifest)
    Device("x", {"app": root}).save(paths.device)
    return paths


def win_line(n):
    return (rb'{"sessionId":"' + SID.encode() + rb'","cwd":"C:\\Users\\a\\app\\src","n":'
            + str(n).encode() + b"}\n")


def posix_line(n):
    return (b'{"sessionId":"' + SID.encode() + b'","cwd":"/home/b/app/src","n":'
            + str(n).encode() + b"}\n")


class TwoDeviceSessionTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.ex = self.tmp / "exchange"  # stands in for the Syncthing-shared folder
        self.a = make(self.tmp, "a", WIN_ROOT, self.ex)
        self.b = make(self.tmp, "b", POSIX_ROOT, self.ex)
        self.fa = self.a.claude_home / "projects" / encode_path(WIN_ROOT) / f"{SID}.jsonl"
        self.fb = self.b.claude_home / "projects" / encode_path(POSIX_ROOT) / f"{SID}.jsonl"
        self.fa.parent.mkdir(parents=True)
        self.later = time.time() + 3600

    def sync(self, paths, **kw):
        return sessions_sync(paths, now=self.later, **kw)

    def test_device_ids_are_generated_and_distinct(self):
        self.assertNotEqual(load_device(self.a).device_id, load_device(self.b).device_id)
        self.assertEqual(Device.load(self.a.device).device_id, load_device(self.a).device_id)

    def test_session_travels_windows_to_posix_and_back(self):
        self.fa.write_bytes(win_line(1) + win_line(2))
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(self.fb.read_bytes(), posix_line(1) + posix_line(2))
        self.fb.write_bytes(self.fb.read_bytes() + posix_line(3))
        self.sync(self.b)
        self.sync(self.a)
        self.assertEqual(self.fa.read_bytes(), win_line(1) + win_line(2) + win_line(3))

    def test_both_devices_appending_forks_without_losing_either(self):
        self.fa.write_bytes(win_line(1))
        self.sync(self.a)
        self.sync(self.b)
        self.fa.write_bytes(win_line(1) + win_line(2))
        self.fb.write_bytes(self.fb.read_bytes() + posix_line(9))
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(self.fb.read_bytes(), posix_line(1) + posix_line(9))
        forks = [p for p in self.fb.parent.glob("*.jsonl") if p.stem != SID]
        self.assertEqual(len(forks), 1)
        self.assertIn(b'"n":2', forks[0].read_bytes())

    def test_dry_run_writes_nothing(self):
        self.fa.write_bytes(win_line(1))
        self.sync(self.a, dry_run=True)
        self.assertFalse(self.ex.exists())

    def test_watch_runs_requested_iterations_and_logs_changes(self):
        self.fa.write_bytes(win_line(1))
        hour_ago = time.time() - 3600
        os.utime(self.fa, (hour_ago, hour_ago))  # past the 30 s quiet period
        logs, sleeps = [], []
        run_watch(self.a, with_config=False, iterations=2, sleep=sleeps.append, log=logs.append)
        self.assertEqual(sleeps, [30])  # slept between the two iterations only
        self.assertEqual(len(logs), 1)  # the second pass found nothing new
        self.assertTrue(logs[0].startswith("sessions: exported 1"))


if __name__ == "__main__":
    unittest.main()
