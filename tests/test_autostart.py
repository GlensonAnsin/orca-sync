import tempfile
import unittest
from pathlib import Path
from orca_sync import autostart as au
from orca_sync.sync import Paths

PY = r"C:\Program Files\Python312\python.exe"
PYW = r"C:\Program Files\Python312\pythonw.exe"
ARGS = ["-m", "orca_sync", "--root", r"C:\Users\a\.orca-sync", "watch", "--log-file", r"C:\Users\a\.orca-sync\watch.log"]


class GeneratorTests(unittest.TestCase):
    def test_watch_args(self):
        a = au.watch_args(Path("/r"), Path("/c"), None, None, Path("/r/w.log"))
        self.assertEqual(a[:2], ["-m", "orca_sync"])
        self.assertIn("--root", a)
        self.assertNotIn("--exchange", a)
        self.assertEqual(a[-3:], ["watch", "--log-file", str(Path("/r/w.log"))])
        b = au.watch_args(Path("/r"), Path("/c"), Path("/e"), Path("/x"), Path("/r/w.log"))
        self.assertIn("--exchange", b)
        self.assertIn("--codex-home", b)

    def test_vbs_quotes_every_part_and_runs_hidden(self):
        vbs = au.windows_vbs(PYW, ARGS, r"C:\proj dir")
        self.assertIn('CreateObject("WScript.Shell")', vbs)
        self.assertIn('sh.Run "', vbs)
        self.assertIn('""C:\\Program Files\\Python312\\pythonw.exe""', vbs)
        self.assertIn('""watch""', vbs)
        self.assertTrue(vbs.rstrip().endswith(", 0, False"))

    def test_every_launcher_sets_the_working_directory(self):
        # `python -m orca_sync` only resolves from the folder that contains the package.
        vbs = au.windows_vbs(PYW, ARGS, r"C:\proj dir")
        self.assertIn('sh.CurrentDirectory = "C:\\proj dir"', vbs)
        self.assertLess(vbs.index("CurrentDirectory"), vbs.index("sh.Run"))
        self.assertIn("<key>WorkingDirectory</key><string>/opt/orca sync</string>",
                      au.launchd_plist("/py", ["-m", "orca_sync"], "/log", "/opt/orca sync"))
        self.assertIn('WorkingDirectory="/opt/orca sync"',
                      au.systemd_unit("/py", ["-m", "orca_sync"], "/opt/orca sync"))
        self.assertIn("Path=/opt/orca sync",
                      au.xdg_desktop("/py", ["-m", "orca_sync"], "/opt/orca sync"))
        self.assertNotIn("CurrentDirectory", au.windows_vbs(PYW, ARGS))

    def test_package_dir_contains_the_package(self):
        self.assertTrue((au.package_dir() / "orca_sync" / "__init__.py").is_file())

    def test_plist(self):
        p = au.launchd_plist("/usr/bin/python3", ["-m", "orca_sync", "watch"], "/tmp/a&b.log")
        self.assertIn("<string>com.orca-sync.watch</string>", p)
        self.assertIn("<string>/usr/bin/python3</string>", p)
        self.assertIn("<key>KeepAlive</key><true/>", p)
        self.assertIn("/tmp/a&amp;b.log", p)

    def test_systemd_and_xdg_quote_paths_with_spaces(self):
        u = au.systemd_unit("/usr/bin/python3", ["-m", "orca_sync", "--root", "/home/a b/.orca-sync", "watch"])
        self.assertIn("ExecStart=/usr/bin/python3 -m orca_sync --root '/home/a b/.orca-sync' watch", u)
        self.assertIn("WantedBy=default.target", u)
        d = au.xdg_desktop("/usr/bin/python3", ["-m", "orca_sync", "watch"])
        self.assertIn("Exec=/usr/bin/python3 -m orca_sync watch", d)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.calls = []

    def runner(self, argv):
        self.calls.append(argv)
        return 0

    def plan(self, system, **kw):
        return au.build_plan(system, self.tmp / "home", str(self.tmp / "appdata"), "/py", "/pyw",
                             ["-m", "orca_sync", "watch"], "/log", uid=501, **kw)

    def test_paths_per_system(self):
        self.assertEqual(self.plan("windows").path,
                         self.tmp / "appdata" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "orca-sync.vbs")
        self.assertEqual(self.plan("darwin").path,
                         self.tmp / "home" / "Library" / "LaunchAgents" / "com.orca-sync.watch.plist")
        self.assertEqual(self.plan("linux").path,
                         self.tmp / "home" / ".config" / "systemd" / "user" / "orca-sync.service")
        self.assertEqual(self.plan("linux", has_systemctl=False).path,
                         self.tmp / "home" / ".config" / "autostart" / "orca-sync.desktop")

    def test_windows_install_status_uninstall_without_commands(self):
        plan = self.plan("windows")
        self.assertFalse(au.status(plan)["installed"])
        au.install(plan, self.runner)
        self.assertTrue(plan.path.is_file())
        self.assertEqual(self.calls, [])
        st = au.status(plan)
        self.assertEqual((st["installed"], st["current"]), (True, True))
        self.assertTrue(au.uninstall(plan, self.runner))
        self.assertFalse(plan.path.exists())
        self.assertFalse(au.uninstall(plan, self.runner))

    def test_install_is_idempotent_and_detects_stale_content(self):
        plan = self.plan("windows")
        au.install(plan, self.runner)
        au.install(plan, self.runner)
        plan.path.write_text("old", encoding="utf-8")
        self.assertEqual(au.status(plan)["current"], False)

    def test_macos_commands(self):
        plan = self.plan("darwin")
        au.install(plan, self.runner)
        self.assertEqual(self.calls[0][:2], ["launchctl", "bootout"])
        self.assertEqual(self.calls[1], ["launchctl", "bootstrap", "gui/501", str(plan.path)])
        self.calls.clear()
        au.uninstall(plan, self.runner)
        self.assertEqual(self.calls, [["launchctl", "bootout", "gui/501/com.orca-sync.watch"]])

    def test_linux_commands(self):
        plan = self.plan("linux")
        au.install(plan, self.runner)
        self.assertEqual(self.calls[0], ["systemctl", "--user", "daemon-reload"])
        self.assertEqual(self.calls[1], ["systemctl", "--user", "enable", "--now", "orca-sync.service"])

    def test_failing_required_command_raises_but_optional_does_not(self):
        plan = self.plan("linux")
        with self.assertRaises(RuntimeError):
            au.install(plan, lambda argv: 1)
        mac = self.plan("darwin")
        codes = iter([1, 0])          # bootout fails (ignored), bootstrap succeeds
        au.install(mac, lambda argv: next(codes))

    def test_make_plan_for_paths_uses_given_overrides(self):
        paths = Paths(self.tmp / "claude", self.tmp / "root", exchange_dir=self.tmp / "ex")
        plan = au.make_plan_for_paths(paths, system="linux", home=self.tmp / "h", appdata=None,
                                      python="/py", python_w="/py", uid=1000, has_systemctl=True)
        self.assertEqual(plan.system, "linux")
        self.assertIn(str(self.tmp / "ex"), plan.content)
        self.assertIn(str(paths.watch_log), plan.content)
        self.assertIn(f'WorkingDirectory="{au.package_dir()}"', plan.content)


if __name__ == "__main__":
    unittest.main()
