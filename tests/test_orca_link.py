import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from orca_sync import orca_link
from orca_sync.pathmap import Device, Project
from orca_sync.sync import add_project
from tests.helpers import make_device, make_remote


def listing(*paths):
    return json.dumps({"ok": True, "result": {"repos": [{"path": p} for p in paths]}})


class OrcaLinkTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = make_device(self.tmp, "a", make_remote(self.tmp))
        self.base = Path(Device.load(self.paths.device).base_dir)
        for name in ("have", "new", "plain"):
            (self.base / name).mkdir(parents=True, exist_ok=True)
            add_project(self.paths, Project(name))
        (self.base / "new" / ".git").mkdir()
        add_project(self.paths, Project("absent"))
        (self.base / "absent").rmdir() if (self.base / "absent").exists() else None
        patcher = mock.patch.object(orca_link, "find_orca", return_value="orca")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.calls = []

    def runner(self, listed, add_code=0):
        def run(argv):
            self.calls.append(argv)
            if argv[1:3] == ["repo", "list"]:
                return 0, listed, ""
            return add_code, "{}", "" if add_code == 0 else "boom\nlast line"
        return run

    def test_adds_only_what_orca_does_not_have_with_the_right_kind(self):
        res = orca_link.link_projects(self.paths, runner=self.runner(listing(str(self.base / "have").replace("\\", "/").upper())))
        self.assertEqual(sorted(res["added"]), ["new", "plain"])
        self.assertEqual(res["present"], ["have"])
        self.assertEqual(res["missing"], ["absent"])
        adds = {Path(c[c.index("--path") + 1]).name: c[c.index("--kind") + 1] for c in self.calls if c[1:3] == ["repo", "add"]}
        self.assertEqual(adds, {"new": "git", "plain": "folder"})

    def test_dry_run_adds_nothing(self):
        res = orca_link.link_projects(self.paths, dry_run=True, runner=self.runner(listing()))
        self.assertEqual(sorted(res["added"]), ["have", "new", "plain"])
        self.assertFalse([c for c in self.calls if c[1:3] == ["repo", "add"]])

    def test_failures_are_reported_per_project(self):
        res = orca_link.link_projects(self.paths, runner=self.runner(listing(), add_code=1))
        self.assertEqual(res["added"], [])
        self.assertEqual(res["failed"][0][1], "last line")
        self.assertIn("could not add", "\n".join(orca_link.describe(res)))

    def test_orca_missing_or_not_running_is_a_clear_message(self):
        with mock.patch.object(orca_link, "find_orca", return_value=""):
            self.assertIn("not found", orca_link.link_projects(self.paths)["error"])
        res = orca_link.link_projects(self.paths, runner=lambda argv: (1, "", "no runtime"))
        self.assertIn("not running", res["error"])
        res = orca_link.link_projects(self.paths, runner=lambda argv: (0, "garbage", ""))
        self.assertIn("could not read", res["error"])

    def test_excluded_projects_are_not_added(self):
        from orca_sync import profiles
        profiles.set_excluded(self.paths, ["plain"], True)
        res = orca_link.link_projects(self.paths, runner=self.runner(listing()))
        self.assertNotIn("plain", res["added"] + res["present"] + res["missing"])


if __name__ == "__main__":
    unittest.main()
