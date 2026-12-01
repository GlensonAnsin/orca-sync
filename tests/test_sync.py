import os
import stat
import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import Project, encode_path
from orca_sync.sync import add_project, bootstrap, sync_once
from tests.helpers import git, make_device, make_remote, write


class TwoDeviceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        self.b = make_device(self.tmp, "b", self.remote)

    def test_skill_roundtrip_between_devices(self):
        write(self.a.claude_home / "skills/foo/SKILL.md", "v1")
        sync_once(self.a)
        sync_once(self.b)
        self.assertEqual((self.b.claude_home / "skills/foo/SKILL.md").read_text(), "v1")
        write(self.b.claude_home / "skills/foo/SKILL.md", "v2")
        sync_once(self.b)
        sync_once(self.a)
        self.assertEqual((self.a.claude_home / "skills/foo/SKILL.md").read_text(), "v2")

    def test_memory_follows_project_id_across_different_paths(self):
        add_project(self.a, Project("myapp"))
        enc_a = encode_path(str(self.tmp / "a" / "projects") + "\\myapp")
        write(self.a.claude_home / f"projects/{enc_a}/memory/MEMORY.md", "note")
        sync_once(self.a)
        sync_once(self.b)
        enc_b = encode_path(str(self.tmp / "b" / "projects") + "\\myapp")
        got = self.b.claude_home / f"projects/{enc_b}/memory/MEMORY.md"
        self.assertEqual(got.read_text(), "note")

    def test_conflict_local_wins_and_other_device_converges(self):
        write(self.a.claude_home / "skills/x.md", "base")
        sync_once(self.a)
        sync_once(self.b)
        write(self.a.claude_home / "skills/x.md", "from-a")
        write(self.b.claude_home / "skills/x.md", "from-b")
        sync_once(self.a)
        rep = sync_once(self.b)
        self.assertEqual(rep.conflicts, ["files/skills/x.md"])
        sync_once(self.a)
        self.assertEqual((self.a.claude_home / "skills/x.md").read_text(), "from-b")

    def test_secret_never_reaches_remote(self):
        write(self.a.claude_home / "skills/s.md", "-----BEGIN RSA PRIVATE KEY-----")
        rep = sync_once(self.a)
        self.assertEqual(len(rep.blocked), 1)
        sync_once(self.b)
        self.assertFalse((self.b.claude_home / "skills/s.md").exists())

    def test_bootstrap_clones_missing_projects(self):
        src = self.tmp / "src.git"
        git("init", "--bare", "-b", "main", str(src))
        seed = self.tmp / "seed"
        git("clone", str(src), str(seed))
        write(seed / "README.md", "hi")
        git("-C", str(seed), "add", "-A")
        git("-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@t",
            "commit", "-m", "init")
        git("-C", str(seed), "push", "origin", "HEAD:main")
        add_project(self.a, Project("app", remote=str(src)))
        cloned = bootstrap(self.b)
        self.assertEqual(cloned, ["app"])
        self.assertTrue((self.tmp / "b" / "projects" / "app" / "README.md").exists())
        self.assertEqual(bootstrap(self.b), [])

    def test_dry_run_writes_nothing(self):
        write(self.a.claude_home / "skills/a.md", "v1")
        rep = sync_once(self.a, dry_run=True)
        self.assertEqual(rep.pushed, ["files/skills/a.md"])
        sync_once(self.b)
        self.assertFalse((self.b.claude_home / "skills/a.md").exists())


    def test_line_endings_preserved_byte_for_byte(self):
        cfg = self.tmp / "gitconfig"
        cfg.write_text("[core]\n\tautocrlf = true\n", encoding="utf-8")
        old = os.environ.get("GIT_CONFIG_GLOBAL")
        os.environ["GIT_CONFIG_GLOBAL"] = str(cfg)
        self.addCleanup(lambda: os.environ.pop("GIT_CONFIG_GLOBAL") if old is None
                        else os.environ.__setitem__("GIT_CONFIG_GLOBAL", old))
        c = make_device(self.tmp, "c", self.remote)
        d = make_device(self.tmp, "d", self.remote)
        lf, crlf = b"a\nb\n", b"a\r\nb\r\n"
        (c.claude_home / "skills").mkdir()
        (c.claude_home / "skills/lf.md").write_bytes(lf)
        (c.claude_home / "skills/crlf.md").write_bytes(crlf)
        sync_once(c)
        sync_once(d)
        self.assertEqual((d.claude_home / "skills/lf.md").read_bytes(), lf)
        self.assertEqual((d.claude_home / "skills/crlf.md").read_bytes(), crlf)
        rep = sync_once(d)
        self.assertEqual((rep.pushed, rep.pulled, rep.conflicts), ([], [], []))

    def test_gitattributes_disables_text_conversion(self):
        sync_once(self.a)
        attrs = (self.a.repo / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("* -text", attrs)

    @unittest.skipIf(os.name == "nt", "executable bit is POSIX-only")
    def test_shebang_script_becomes_executable(self):
        script = self.a.claude_home / "skills/run.sh"
        write(script, "#!/bin/sh\necho hi\n")
        script.chmod(0o644)
        sync_once(self.a)
        sync_once(self.b)
        mode = (self.b.claude_home / "skills/run.sh").stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR)


if __name__ == "__main__":
    unittest.main()
