import unittest
from orca_sync import prereqs, ui


def finder(*present):
    return lambda name: f"/bin/{name}" if name in present else None


class DetectTests(unittest.TestCase):
    def test_reports_each_tool(self):
        got = prereqs.detect(finder("git"), version=(3, 12, 4))
        self.assertEqual(got["python"], (True, "3.12.4"))
        self.assertTrue(got["git"][0])
        self.assertFalse(got["gh"][0])
        self.assertFalse(got["syncthing"][0])

    def test_old_python_counts_as_missing(self):
        self.assertFalse(prereqs.detect(finder(), version=(3, 11, 9))["python"][0])
        self.assertTrue(prereqs.detect(finder(), version=(3, 13, 0))["python"][0])


class PlanTests(unittest.TestCase):
    def test_windows_runs_one_winget_command_per_tool(self):
        cmds, notes = prereqs.plan("windows", ["git", "gh"], finder("winget"))
        self.assertEqual(len(cmds), 2)
        self.assertIn("Git.Git", cmds[0])
        self.assertIn("GitHub.cli", cmds[1])
        self.assertEqual(notes, [])

    def test_macos_uses_a_single_brew_command(self):
        cmds, _ = prereqs.plan("darwin", ["python", "git", "gh"], finder("brew"))
        self.assertEqual(cmds, [["brew", "install", "python@3.12", "git", "gh"]])

    def test_linux_uses_one_command_and_the_right_package_names(self):
        cmds, _ = prereqs.plan("linux", ["git", "gh"], finder("pacman"))
        self.assertEqual(cmds, [["sudo", "pacman", "-S", "--noconfirm", "git", "github-cli"]])
        cmds, _ = prereqs.plan("linux", ["git", "gh", "syncthing"], finder("apt-get"))
        self.assertEqual(cmds, [["sudo", "apt-get", "install", "-y", "git", "gh", "syncthing"]])

    def test_linux_python_is_not_automated(self):
        cmds, notes = prereqs.plan("linux", ["python", "git"], finder("apt-get"))
        self.assertEqual(cmds, [["sudo", "apt-get", "install", "-y", "git"]])
        self.assertTrue(any("Python" in n for n in notes))

    def test_missing_package_manager_gives_notes_and_no_commands(self):
        for system in ("windows", "darwin", "linux"):
            cmds, notes = prereqs.plan(system, ["git"], finder())
            self.assertEqual(cmds, [])
            self.assertEqual(len(notes), 1)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(ui.set_mode)
        ui.set_mode(color=False, unicode=False)

    def run_it(self, system="windows", yes=False, present=("winget",), rc=0, **kw):
        calls, lines = [], []

        def runner(argv):
            calls.append(argv)
            return rc
        kw.setdefault("version", (3, 12, 1))
        kw.setdefault("with_syncthing", False)                       # most tests are about the other three
        code = prereqs.run_prereqs(system, yes, which=finder(*present), runner=runner, out=lines.append, **kw)
        return code, calls, "\n".join(lines)

    def test_everything_present_is_skipped(self):
        code, calls, text = self.run_it(present=("git", "gh", "winget"), gh_auth=True)
        self.assertEqual((code, calls), (0, []))
        self.assertEqual(text.count("already installed"), 3)
        self.assertIn("Nothing to install", text)
        self.assertNotIn("gh auth login", text)

    def test_gh_not_signed_in_is_pointed_out(self):
        _, _, text = self.run_it(present=("git", "gh"), gh_auth=False)
        self.assertIn("gh auth login", text)

    def test_dry_run_installs_only_what_is_missing(self):
        code, calls, text = self.run_it(present=("git", "winget"))
        self.assertEqual((code, calls), (0, []))
        self.assertIn("GitHub CLI (gh): not installed", text)
        self.assertIn("Git: already installed", text)
        self.assertIn("GitHub.cli", text)
        self.assertNotIn("Git.Git", text)
        self.assertIn("--yes", text)

    def test_yes_runs_the_commands(self):
        code, calls, text = self.run_it(yes=True, present=("winget",))
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 2)                              # git and gh
        self.assertIn("Installed", text)

    def test_failure_is_reported_but_other_commands_still_run(self):
        code, calls, text = self.run_it(yes=True, present=("winget",), rc=5)
        self.assertEqual(code, 1)
        self.assertEqual(len(calls), 2)
        self.assertIn("failed", text)

    def test_old_python_is_reported_as_needing_an_upgrade(self):
        _, _, text = self.run_it(present=("git", "gh", "winget"), version=(3, 11, 2))
        self.assertIn("need 3.12 or newer", text)
        self.assertIn("Python.Python.3.12", text)

    def test_syncthing_is_included_by_default_and_skipped_when_present(self):
        lines, calls = [], []
        code = prereqs.run_prereqs("windows", True, which=finder("git", "gh", "winget"),
                                   runner=lambda argv: calls.append(argv) or 0, version=(3, 12, 1),
                                   gh_auth=True, out=lines.append)
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][calls[0].index("--id") + 1], "Syncthing.Syncthing")
        lines, calls = [], []
        prereqs.run_prereqs("windows", True, which=finder("git", "gh", "syncthing", "winget"),
                            runner=lambda argv: calls.append(argv) or 0, version=(3, 12, 1),
                            gh_auth=True, out=lines.append)
        self.assertEqual(calls, [])
        self.assertIn("Syncthing: already installed", "\n".join(lines))

    def test_syncthing_can_be_left_out(self):
        _, calls, text = self.run_it(yes=True, present=("git", "gh", "winget"), gh_auth=True)
        self.assertEqual(calls, [])
        self.assertNotIn("Syncthing", text)

    def test_no_package_manager_returns_2(self):
        code, calls, text = self.run_it(system="darwin", present=("git",))
        self.assertEqual((code, calls), (2, []))
        self.assertIn("brew.sh", text)


if __name__ == "__main__":
    unittest.main()
