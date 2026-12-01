import tempfile
import time
import unittest
from pathlib import Path
from orca_sync import health, scheduler
from orca_sync.pathmap import Device
from orca_sync.sync import Paths

NOW = 1_800_000_000.0


def info(**kw):
    base = {"now": NOW, "device_id": "me", "watcher_running": True, "autostart_installed": True,
            "config": {"at": NOW - 60, "error": "", "blocked": []},
            "sessions": {"at": NOW - 60, "error": ""}, "devices": [], "conflicts": 0,
            "forks": 0, "trash": 0}
    base.update(kw)
    return base


class HealthTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root", exchange_dir=self.tmp / "ex")
        self.paths.root.mkdir()
        self.paths.exchange.mkdir()

    def run_it(self, i=None, remote=(True, "reachable"), writable=True):
        return health.run_health(self.paths, now=NOW, info=i or info(),
                                 remote_probe=lambda p: remote, write_probe=lambda p: writable)

    def level(self, checks, name):
        return next(c.level for c in checks if c.name == name)

    def test_all_good(self):
        checks = self.run_it()
        self.assertEqual(health.overall(checks), 0)

    def test_stale_config_sync_warns_then_fails(self):
        self.assertEqual(self.level(self.run_it(info(config={"at": NOW - 7 * 3600, "error": "", "blocked": []})), "config sync"), 1)
        self.assertEqual(self.level(self.run_it(info(config={"at": NOW - 49 * 3600, "error": "", "blocked": []})), "config sync"), 2)

    def test_never_synced_is_a_warning(self):
        self.assertEqual(self.level(self.run_it(info(config=None)), "config sync"), 1)

    def test_watcher_not_running_warns(self):
        self.assertEqual(self.level(self.run_it(info(watcher_running=False)), "watcher"), 1)

    def test_other_device_silent_for_days_warns(self):
        i = info(devices=[{"id": "d2", "last_export": NOW - 4 * 86400}])
        self.assertEqual(self.level(self.run_it(i), "device d2"), 1)
        i = info(devices=[{"id": "d2", "last_export": NOW - 3600}])
        self.assertEqual(self.level(self.run_it(i), "device d2"), 0)

    def test_remote_unreachable_and_unwritable_exchange_fail(self):
        checks = self.run_it(remote=(False, "timeout"), writable=False)
        self.assertEqual(self.level(checks, "sync remote"), 2)
        self.assertEqual(self.level(checks, "exchange folder"), 2)
        self.assertEqual(health.overall(checks), 2)

    def test_attention_items_warn_and_errors_fail(self):
        self.assertEqual(self.level(self.run_it(info(conflicts=2)), "conflicts"), 1)
        i = info(config={"at": NOW - 60, "error": "boom", "blocked": []})
        self.assertEqual(self.level(self.run_it(i), "errors"), 2)

    def test_format_and_notify_dedupe(self):
        checks = self.run_it(info(watcher_running=False))
        lines = health.format_checks(checks)
        self.assertTrue(any(l.startswith("[warn]") for l in lines))
        sent = []
        self.assertTrue(health.notify_if_needed(self.paths, checks, lambda t, m: sent.append(m) or True))
        self.assertFalse(health.notify_if_needed(self.paths, checks, lambda t, m: sent.append(m) or True))
        self.assertEqual(len(sent), 1)
        self.assertFalse(health.notify_if_needed(self.paths, self.run_it(), lambda t, m: sent.append(m) or True))


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.calls = []

    def plan(self, system, **kw):
        return scheduler.build_sched_plan(
            system, self.tmp / "home", str(self.tmp / "appdata"), "/py", "/pyw",
            ["-m", "orca_sync", "health", "--notify"], self.tmp / "root", "/pkg", uid=501,
            loop_args=["-m", "orca_sync", "health", "--loop"], **kw)

    def runner(self, rc=0):
        def run(argv):
            self.calls.append(argv)
            return rc
        return run

    def test_windows_uses_schtasks_and_a_hidden_vbs(self):
        plan = self.plan("windows")
        self.assertEqual(scheduler.install(plan, self.runner()), "scheduled")
        schtasks = self.calls[0]
        self.assertEqual(schtasks[0], "schtasks")
        self.assertIn("HOURLY", schtasks)
        self.assertIn("orca-sync-health", schtasks)
        vbs = self.tmp / "root" / "health.vbs"
        self.assertIn('sh.CurrentDirectory = "/pkg"', vbs.read_text(encoding="utf-8"))
        self.assertTrue(scheduler.uninstall(plan, self.runner()))
        self.assertFalse(vbs.exists())
        self.assertEqual(self.calls[-1][:3], ["schtasks", "/Delete", "/F"])

    def test_windows_falls_back_to_a_startup_loop_when_schtasks_is_refused(self):
        plan = self.plan("windows")
        self.assertEqual(scheduler.install(plan, self.runner(rc=1)), "fallback")
        fallback = self.tmp / "appdata" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "orca-sync-health.vbs"
        self.assertTrue(fallback.is_file())
        self.assertIn('""--loop""', fallback.read_text(encoding="utf-8"))
        self.assertTrue(scheduler.status(plan)["installed"])
        scheduler.uninstall(plan, self.runner())
        self.assertFalse(fallback.exists())

    def test_macos_plist_has_hourly_interval(self):
        plan = self.plan("darwin")
        scheduler.install(plan, self.runner())
        plist = (self.tmp / "home" / "Library" / "LaunchAgents" / "com.orca-sync.health.plist").read_text(encoding="utf-8")
        self.assertIn("<key>StartInterval</key><integer>3600</integer>", plist)
        self.assertEqual(self.calls[-1][:3], ["launchctl", "bootstrap", "gui/501"])

    def test_linux_timer_and_service(self):
        plan = self.plan("linux")
        scheduler.install(plan, self.runner())
        base = self.tmp / "home" / ".config" / "systemd" / "user"
        self.assertIn("OnCalendar=hourly", (base / "orca-sync-health.timer").read_text(encoding="utf-8"))
        svc = (base / "orca-sync-health.service").read_text(encoding="utf-8")
        self.assertIn("Type=oneshot", svc)
        self.assertIn('WorkingDirectory="/pkg"', svc)
        self.assertEqual(self.calls[-1], ["systemctl", "--user", "enable", "--now", "orca-sync-health.timer"])

    def test_linux_failure_raises(self):
        with self.assertRaises(RuntimeError):
            scheduler.install(self.plan("linux"), self.runner(rc=1))


if __name__ == "__main__":
    unittest.main()
