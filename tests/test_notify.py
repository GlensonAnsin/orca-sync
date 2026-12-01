import subprocess
import tempfile
import unittest
from pathlib import Path
from orca_sync import notify, status
from orca_sync.engine import Report
from orca_sync.pathmap import Device
from orca_sync.sync import Paths
from orca_sync.watch import run_watch


class CommandTests(unittest.TestCase):
    def test_windows_uses_powershell_and_escapes(self):
        cmd = notify.toast_command("windows", "It's <b>", 'say "hi" & go')
        self.assertEqual(cmd[0], "powershell")
        script = cmd[-1]
        self.assertIn("It''s &lt;b&gt;", script)
        self.assertIn("&amp; go", script)
        self.assertIn("ToastNotificationManager", script)

    def test_macos_and_linux(self):
        mac = notify.toast_command("darwin", 'a "b"', "c\\d")
        self.assertEqual(mac[:2], ["osascript", "-e"])
        self.assertIn('display notification "c\\\\d" with title "a \\"b\\""', mac[2])
        self.assertEqual(notify.toast_command("linux", "T", "M"), ["notify-send", "T", "M"])


class SendTests(unittest.TestCase):
    def test_success_and_failure_never_raise(self):
        self.assertTrue(notify.send("t", "m", system="linux", runner=lambda argv: 0))
        self.assertFalse(notify.send("t", "m", system="linux", runner=lambda argv: 1))

        def boom(argv):
            raise FileNotFoundError("notify-send")
        self.assertFalse(notify.send("t", "m", system="linux", runner=boom))

        def slow(argv):
            raise subprocess.TimeoutExpired(argv, 15)
        self.assertFalse(notify.send("t", "m", system="linux", runner=slow))


class ItemTests(unittest.TestCase):
    def info(self, **kw):
        base = {"config": None, "sessions": None, "conflicts": 0, "forks": 0}
        base.update(kw)
        return base

    def test_attention_items(self):
        self.assertEqual(notify.attention_items(self.info()), {})
        items = notify.attention_items(self.info(
            config={"error": "boom", "blocked": [["k1", ["x"]], ["k2", ["y"]]]},
            conflicts=2, forks=3))
        self.assertEqual(set(items), {"error", "blocked", "conflicts", "forks"})
        self.assertEqual(items["conflicts"], "2")


class NotifyNewTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root")
        self.paths.root.mkdir()
        self.sent = []

    def fire(self, info, now):
        return notify.notify_new(self.paths, info, send_fn=lambda t, m: self.sent.append((t, m)) or True,
                                 now=now, min_interval=600)

    def info(self, conflicts=0):
        return {"config": None, "sessions": None, "conflicts": conflicts, "forks": 0}

    def test_announces_once_throttles_and_rearms(self):
        self.assertEqual(self.fire(self.info(1), 1000), ["conflicts"])
        self.assertEqual(self.fire(self.info(1), 1100), [])                 # same signature
        self.assertEqual(self.fire(self.info(2), 1200), [])                 # changed but throttled
        self.assertEqual(self.fire(self.info(2), 2000), ["conflicts"])      # throttle passed
        self.assertEqual(self.fire(self.info(0), 3000), [])                 # resolved -> forgotten
        self.assertEqual(self.fire(self.info(2), 3001), ["conflicts"])      # recurrence announces again
        self.assertEqual(len(self.sent), 3)

    def test_failed_send_is_retried_next_time(self):
        info = self.info(1)
        self.assertEqual(notify.notify_new(self.paths, info, send_fn=lambda t, m: False, now=1000), [])
        self.assertEqual(notify.notify_new(self.paths, info, send_fn=lambda t, m: True, now=1001), ["conflicts"])


class DeviceAndWatchTests(unittest.TestCase):
    def test_notify_flag_roundtrip_and_default(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "device.json"
            Device("b").save(p)
            self.assertTrue(Device.load(p).notify)
            dev = Device.load(p)
            dev.notify = False
            dev.save(p)
            self.assertFalse(Device.load(p).notify)
            p.write_text('{"base_dir": "b", "overrides": {}}', encoding="utf-8")
            self.assertTrue(Device.load(p).notify)

    def test_watch_calls_notifier_every_tick_and_survives_its_errors(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "root").mkdir()
            paths = Paths(d / "claude", d / "root")
            calls, logs = [], []

            def notifier(p):
                calls.append(p)
                raise RuntimeError("toast failed")

            run_watch(paths, with_config=False, iterations=3, sleep=lambda s: None,
                      log=logs.append, notifier=notifier)
            self.assertEqual(len(calls), 3)
            self.assertTrue(any("notification check failed" in m for m in logs))


if __name__ == "__main__":
    unittest.main()
