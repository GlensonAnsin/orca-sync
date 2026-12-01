import tempfile
import unittest
from pathlib import Path
from orca_sync import profiles
from orca_sync.pathmap import Device, Manifest, Project, encode_path
from orca_sync.sessions.run import sessions_sync
from orca_sync.sync import Paths, add_project, bootstrap, sync_once
from tests.helpers import git, make_device, make_remote, write


class ActiveTests(unittest.TestCase):
    def test_rules(self):
        m = Manifest([Project("all"), Project("w", profiles=["work"]), Project("p", profiles=["personal"]),
                      Project("wp", profiles=["work", "personal"])])
        ids = lambda dev: sorted(p.id for p in m.active(dev).projects)
        self.assertEqual(ids(Device("b")), ["all", "p", "w", "wp"])                      # no profiles: everything
        self.assertEqual(ids(Device("b", profiles=["work"])), ["all", "w", "wp"])
        self.assertEqual(ids(Device("b", profiles=["personal", "work"])), ["all", "p", "w", "wp"])
        self.assertEqual(ids(Device("b", profiles=["other"])), ["all"])

    def test_roundtrip_and_backward_compatibility(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            Manifest([Project("a", profiles=["work"])]).save(d / "m.json")
            self.assertEqual(Manifest.load(d / "m.json").get("a").profiles, ["work"])
            (d / "old.json").write_text('{"projects": [{"id": "a", "remote": "", "branch": "main"}]}', encoding="utf-8")
            self.assertEqual(Manifest.load(d / "old.json").get("a").profiles, [])
            Device("b", profiles=["work"]).save(d / "dev.json")
            self.assertEqual(Device.load(d / "dev.json").profiles, ["work"])
            (d / "olddev.json").write_text('{"base_dir": "b", "overrides": {}}', encoding="utf-8")
            self.assertEqual(Device.load(d / "olddev.json").profiles, [])


class ProfileBehaviourTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        self.b = make_device(self.tmp, "b", self.remote)
        add_project(self.a, Project("work-app", profiles=["work"]))
        add_project(self.a, Project("home-app", profiles=["personal"]))

    def memory_file(self, paths, pid):
        enc = encode_path(str(self.tmp / paths.root.parent.name / "projects" / pid))
        return paths.claude_home / "projects" / enc / "memory" / "MEMORY.md"

    def test_memory_follows_only_active_projects(self):
        write(self.memory_file(self.a, "work-app"), "w")
        write(self.memory_file(self.a, "home-app"), "h")
        sync_once(self.a)
        profiles.set_device_profiles(self.b, ["work"])
        sync_once(self.b)
        self.assertTrue(self.memory_file(self.b, "work-app").exists())
        self.assertFalse(self.memory_file(self.b, "home-app").exists())

    def test_sessions_skip_inactive_projects(self):
        import time
        enc = encode_path(str(self.tmp / "a" / "projects" / "home-app"))
        f = self.a.claude_home / "projects" / enc / "11111111-1111-1111-1111-111111111111.jsonl"
        write(f, '{"cwd":"x"}\n')
        self.b.exchange_dir = self.a.exchange  # shared Syncthing folder
        sync_once(self.b)                      # b learns the manifest
        profiles.set_device_profiles(self.b, ["work"])
        sessions_sync(self.a, now=time.time() + 3600)
        exp, imp = sessions_sync(self.b, now=time.time() + 3600)
        self.assertEqual(imp.created, [])
        self.assertIn("home-app", imp.skipped_unknown)

    def test_bootstrap_clones_only_active_projects(self):
        src = self.tmp / "src.git"
        git("init", "--bare", "-b", "main", str(src))
        seed = self.tmp / "seed"
        git("clone", str(src), str(seed))
        write(seed / "README.md", "hi")
        git("-C", str(seed), "add", "-A")
        git("-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "i")
        git("-C", str(seed), "push", "origin", "HEAD:main")
        add_project(self.a, Project("work-app", str(src), profiles=["work"]))
        add_project(self.a, Project("home-app", str(src), profiles=["personal"]))
        profiles.set_device_profiles(self.b, ["work"])
        self.assertEqual(bootstrap(self.b), ["work-app"])

    def test_describe_and_set(self):
        sync_once(self.b)
        profiles.set_device_profiles(self.b, ["work", "work", " "])
        self.assertEqual(Device.load(self.b.device).profiles, ["work"])
        text = "\n".join(profiles.describe(self.b))
        self.assertIn("device profiles: work", text)
        self.assertIn("work-app", text)
        self.assertIn("inactive", text)
        profiles.set_device_profiles(self.b, [])
        self.assertIn("device profiles: (none: all projects)", "\n".join(profiles.describe(self.b)))


if __name__ == "__main__":
    unittest.main()
