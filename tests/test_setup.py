import subprocess
import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import Manifest
from orca_sync.setup_cmd import parse_project, prerequisites, run_setup
from orca_sync.sync import Paths
from tests.helpers import make_remote, write


def remote_files(remote):
    r = subprocess.run(["git", "--git-dir", remote, "ls-tree", "-r", "--name-only", "main"],
                       capture_output=True, text=True)
    return r.stdout.split()


class SetupTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.home = self.tmp / "claude"
        self.root = self.tmp / "root"
        self.home.mkdir()
        self.paths = Paths(self.home, self.root, exchange_dir=self.tmp / "ex", codex_home=self.tmp / "codex")
        self.proj = self.tmp / "work" / "app"
        self.proj.mkdir(parents=True)
        self.out = []
        self.installed = []
        write(self.home / "skills/a.md", "v1")

    def run_it(self, **kw):
        kw.setdefault("remote", self.remote)
        kw.setdefault("base_dir", str(self.tmp / "projects"))
        kw.setdefault("skip_private_check", True)
        kw.setdefault("projects", [f"app={self.proj}"])
        kw.setdefault("autostart", False)
        kw.setdefault("yes", False)
        return run_setup(self.paths, out=self.out.append,
                         install_autostart=lambda p: self.installed.append(p) or "autostart done", **kw)

    def test_dry_run_by_default_registers_project_but_pushes_no_files(self):
        self.assertEqual(self.run_it(), 0)
        self.assertTrue(self.paths.device.is_file())
        self.assertEqual([p.id for p in Manifest.load(self.paths.manifest).projects], ["app"])
        files = remote_files(self.remote)
        self.assertIn("projects.json", files)
        self.assertNotIn("files/skills/a.md", files)
        text = "\n".join(self.out)
        self.assertIn("Dry run: would push 1", text)
        self.assertIn("--yes", text)

    def test_yes_syncs_and_installs_autostart(self):
        self.assertEqual(self.run_it(yes=True, autostart=True), 0)
        self.assertIn("files/skills/a.md", remote_files(self.remote))
        self.assertEqual(len(self.installed), 1)
        self.assertIn("autostart done", "\n".join(self.out))

    def test_no_autostart_flag_skips_installer(self):
        self.run_it(autostart=False)
        self.assertEqual(self.installed, [])

    def test_uninitialised_without_remote_is_an_error(self):
        with self.assertRaises(RuntimeError):
            self.run_it(remote="")

    def test_second_run_needs_no_remote(self):
        self.run_it()
        self.out.clear()
        self.assertEqual(self.run_it(remote="", projects=[]), 0)
        self.assertIn("Already initialised.", "\n".join(self.out))

    def test_auto_projects_registers_discovered_folders(self):
        import json
        (self.home.parent / ".claude.json").write_text(
            json.dumps({"projects": {str(self.proj): {}}}), encoding="utf-8")
        self.run_it(projects=[], auto_projects=True)
        self.assertEqual([p.id for p in Manifest.load(self.paths.manifest).projects], ["app"])
        self.assertIn("Registered 1 discovered project(s).", "\n".join(self.out))

    def second_device_with_a_project_on_another(self):
        from orca_sync.pathmap import Project
        from orca_sync.sync import add_project
        from tests.helpers import git, make_device
        src = self.tmp / "src.git"
        git("init", "--bare", "-b", "main", str(src))
        seed = self.tmp / "seed"
        git("clone", str(src), str(seed))
        write(seed / "README.md", "hi")
        git("-C", str(seed), "add", "-A")
        git("-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "i")
        git("-C", str(seed), "push", "origin", "HEAD:main")
        first = make_device(self.tmp, "first", self.remote)
        add_project(first, Project("app", str(src)))
        second_home = self.tmp / "second" / "claude"
        second_home.mkdir(parents=True)
        return Paths(second_home, self.tmp / "second" / "root", exchange_dir=self.tmp / "second" / "ex",
                     codex_home=self.tmp / "second" / "codex"), self.tmp / "second" / "projects"

    def test_setup_on_a_second_device_downloads_the_projects_it_is_missing(self):
        paths, base = self.second_device_with_a_project_on_another()
        out = []
        code = run_setup(paths, remote=self.remote, base_dir=str(base), skip_private_check=True, projects=[],
                         autostart=False, yes=True, out=out.append)
        self.assertEqual(code, 0)
        self.assertTrue((base / "app" / "README.md").is_file())
        self.assertIn("Downloaded 1 project(s): app", "\n".join(out))

    def test_dry_run_only_says_what_it_would_download(self):
        paths, base = self.second_device_with_a_project_on_another()
        out = []
        run_setup(paths, remote=self.remote, base_dir=str(base), skip_private_check=True, projects=[],
                  autostart=False, yes=False, out=out.append)
        self.assertFalse((base / "app").exists())
        self.assertIn("Would download 1 project(s)", "\n".join(out))

    def test_a_failed_download_is_reported_without_stopping_setup(self):
        from orca_sync.pathmap import Project
        from orca_sync.sync import add_project
        from tests.helpers import make_device
        first = make_device(self.tmp, "first", self.remote)
        add_project(first, Project("ghost", str(self.tmp / "no-such-repo.git")))
        second_home = self.tmp / "second" / "claude"
        second_home.mkdir(parents=True)
        paths = Paths(second_home, self.tmp / "second" / "root", exchange_dir=self.tmp / "second" / "ex",
                      codex_home=self.tmp / "second" / "codex")
        out = []
        code = run_setup(paths, remote=self.remote, base_dir=str(self.tmp / "second" / "projects"),
                         skip_private_check=True, projects=[], autostart=False, yes=True, out=out.append)
        self.assertEqual(code, 0)
        self.assertIn("could not download ghost", "\n".join(out))

    def test_parse_project(self):
        self.assertEqual(parse_project("app=C:\\work\\app"), ("app", "C:\\work\\app"))
        for bad in ("noequals", "=x", "a b=x", "x="):
            with self.assertRaises(RuntimeError):
                parse_project(bad)

    def test_prerequisites_report_git(self):
        names = [msg for ok, msg in prerequisites(self.paths, "https://github.com/u/r.git")]
        self.assertTrue(any("git" in m for m in names))
        self.assertTrue(any("gh" in m for m in names))
        self.assertFalse(any("gh" in m for ok, m in prerequisites(self.paths, "/some/path")))


if __name__ == "__main__":
    unittest.main()
