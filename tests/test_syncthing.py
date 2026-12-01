import unittest
from orca_sync import syncthing


def finder(*present):
    return lambda name: f"/bin/{name}" if name in present else None


class PlanTests(unittest.TestCase):
    def test_each_system_picks_its_package_manager(self):
        self.assertEqual(syncthing.plan("windows", finder("winget"))[:3], ["winget", "install", "--id"])
        self.assertIn("Syncthing.Syncthing", syncthing.plan("windows", finder("winget")))
        self.assertEqual(syncthing.plan("darwin", finder("brew")), ["brew", "install", "syncthing"])
        self.assertEqual(syncthing.plan("linux", finder("apt-get"))[:3], ["sudo", "apt-get", "install"])
        self.assertEqual(syncthing.plan("linux", finder("dnf"))[:3], ["sudo", "dnf", "install"])
        self.assertEqual(syncthing.plan("linux", finder("pacman"))[:3], ["sudo", "pacman", "-S"])
        self.assertEqual(syncthing.plan("linux", finder("zypper"))[:2], ["sudo", "zypper"])

    def test_no_package_manager_gives_none(self):
        for system in ("windows", "darwin", "linux"):
            self.assertIsNone(syncthing.plan(system, finder()))


class RunTests(unittest.TestCase):
    def run_it(self, system="linux", yes=False, present=("apt-get",), rc=0):
        calls, lines = [], []

        def runner(argv):
            calls.append(argv)
            return rc
        code = syncthing.run_install(system, yes, which=finder(*present), runner=runner, out=lines.append)
        return code, calls, "\n".join(lines)

    def test_dry_run_shows_the_command_and_runs_nothing(self):
        code, calls, text = self.run_it()
        self.assertEqual((code, calls), (0, []))
        self.assertIn("sudo apt-get install -y syncthing", text)
        self.assertIn("--yes", text)

    def test_yes_runs_the_command_and_prints_next_steps(self):
        code, calls, text = self.run_it(yes=True)
        self.assertEqual(code, 0)
        self.assertEqual(calls, [["sudo", "apt-get", "install", "-y", "syncthing"]])
        self.assertIn("exchange", text)

    def test_failure_is_reported(self):
        code, calls, text = self.run_it(yes=True, rc=3)
        self.assertEqual(code, 1)
        self.assertIn("code 3", text)

    def test_already_installed_does_nothing(self):
        code, calls, text = self.run_it(yes=True, present=("syncthing", "apt-get"))
        self.assertEqual((code, calls), (0, []))
        self.assertIn("already installed", text)

    def test_unsupported_system_points_to_the_website(self):
        code, calls, text = self.run_it(system="darwin", present=())
        self.assertEqual((code, calls), (2, []))
        self.assertIn("syncthing.net", text)
        self.assertIn("brew.sh", text)


if __name__ == "__main__":
    unittest.main()
