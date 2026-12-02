import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from orca_sync import cli, profiles, ui
from orca_sync.pathmap import Device, Manifest, Project, encode_path
from orca_sync.projects_discover import discover, format_candidates
from orca_sync.sessions.run import sessions_sync
from orca_sync.sync import Paths, add_project, bootstrap, init_repo, sync_once
from tests.helpers import git, make_device, make_remote, write


class ModelTests(unittest.TestCase):
    def test_excluded_projects_are_not_active(self):
        m = Manifest([Project("a"), Project("b", profiles=["work"])])
        self.assertEqual([p.id for p in m.active(Device("x", exclude=["a"])).projects], ["b"])
        self.assertEqual([p.id for p in m.active(Device("x", profiles=["work"], exclude=["b"])).projects], ["a"])

    def test_persisted_and_old_device_files_still_load(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            Device("b", exclude=["a"]).save(d / "dev.json")
            self.assertEqual(Device.load(d / "dev.json").exclude, ["a"])
            (d / "old.json").write_text('{"base_dir": "b", "overrides": {}}', encoding="utf-8")
            self.assertEqual(Device.load(d / "old.json").exclude, [])


class BehaviourTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.remote = make_remote(self.tmp)
        self.a = make_device(self.tmp, "a", self.remote)
        self.b = make_device(self.tmp, "b", self.remote)
        add_project(self.a, Project("secret"))
        add_project(self.a, Project("shared"))

    def memory(self, paths, pid):
        enc = encode_path(str(self.tmp / paths.root.parent.name / "projects" / pid))
        return paths.claude_home / "projects" / enc / "memory" / "MEMORY.md"

    def test_set_excluded_adds_removes_and_ignores_repeats(self):
        self.assertEqual(profiles.set_excluded(self.b, ["secret", "secret", " "], True), ["secret"])
        self.assertEqual(Device.load(self.b.device).exclude, ["secret"])
        self.assertEqual(profiles.set_excluded(self.b, ["secret"], True), [])
        self.assertEqual(profiles.set_excluded(self.b, ["secret", "nope"], False), ["secret"])
        self.assertEqual(Device.load(self.b.device).exclude, [])

    def test_memory_of_an_excluded_project_is_neither_sent_nor_received(self):
        write(self.memory(self.a, "secret"), "from A")
        write(self.memory(self.a, "shared"), "from A")
        sync_once(self.a)
        sync_once(self.b)                                           # b learns the projects
        profiles.set_excluded(self.b, ["secret"], True)
        write(self.memory(self.b, "secret"), "PRIVATE ON B")
        write(self.memory(self.b, "shared"), "shared on B")
        sync_once(self.b)
        self.assertFalse((self.memory(self.b, "secret")).read_text() != "PRIVATE ON B")   # untouched locally
        sync_once(self.a)
        self.assertEqual(self.memory(self.a, "secret").read_text(), "from A")             # B's private text never arrived
        self.assertEqual(self.memory(self.a, "shared").read_text(), "shared on B")        # the shared one still syncs

    def test_nothing_from_an_excluded_project_is_pulled_onto_this_device(self):
        write(self.memory(self.a, "secret"), "from A")
        sync_once(self.a)
        profiles.set_excluded(self.b, ["secret"], True)
        sync_once(self.b)
        self.assertFalse(self.memory(self.b, "secret").exists())

    def test_chats_are_skipped_in_both_directions(self):
        self.b.exchange_dir = self.a.exchange                         # one shared Syncthing folder
        sync_once(self.b)
        profiles.set_excluded(self.b, ["secret"], True)
        sid = "11111111-1111-1111-1111-111111111111"
        write(self.a.claude_home / "projects" / encode_path(str(self.tmp / "a" / "projects" / "secret")) / f"{sid}.jsonl",
              '{"cwd":"x"}\n')
        write(self.b.claude_home / "projects" / encode_path(str(self.tmp / "b" / "projects" / "secret")) /
              "22222222-2222-2222-2222-222222222222.jsonl", '{"cwd":"y"}\n')
        sessions_sync(self.a, now=time.time() + 3600)
        exp, imp = sessions_sync(self.b, now=time.time() + 3600)
        self.assertEqual(imp.created, [])                              # A's chat is not imported on B
        self.assertEqual(exp.exported, [])                             # B's chat is not exported
        self.assertFalse(any("secret" in p.parts for p in (self.b.exchange / self.b_device_id()).rglob("*.jsonl")))

    def b_device_id(self):
        return Device.load(self.b.device).device_id

    def test_bootstrap_does_not_download_an_excluded_project(self):
        src = self.tmp / "src.git"
        git("init", "--bare", "-b", "main", str(src))
        seed = self.tmp / "seed"
        git("clone", str(src), str(seed))
        write(seed / "README.md", "hi")
        git("-C", str(seed), "add", "-A")
        git("-C", str(seed), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "i")
        git("-C", str(seed), "push", "origin", "HEAD:main")
        add_project(self.a, Project("secret", str(src)))
        add_project(self.a, Project("shared", str(src)))
        profiles.set_excluded(self.b, ["secret"], True)
        self.assertEqual(bootstrap(self.b), ["shared"])

    def test_describe_shows_the_exclusion(self):
        sync_once(self.b)
        profiles.set_excluded(self.b, ["secret", "local-only"], True)
        text = "\n".join(profiles.describe(self.b))
        self.assertIn("secret", text)
        self.assertIn("excluded: stays on this device", text)
        self.assertIn("local-only", text)


class DiscoverAndCliTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.addCleanup(ui.set_mode)
        ui.set_mode(color=False, unicode=True)
        self.remote = make_remote(self.tmp)
        self.paths = make_device(self.tmp, "a", self.remote)
        self.proj = self.tmp / "work" / "diary"
        self.proj.mkdir(parents=True)
        (self.tmp / "a" / ".claude.json").write_text(json.dumps({"projects": {str(self.proj): {}}}), encoding="utf-8")
        self.codex = self.tmp / "a" / "codex"
        self.paths.codex_home = self.codex                            # never read the real ~/.codex

    def main(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["--root", str(self.paths.root), "--claude-home", str(self.paths.claude_home),
                             "--codex-home", str(self.codex), *args])
        return code, buf.getvalue()

    def test_exclude_before_registering_keeps_a_folder_out_of_add_all(self):
        code, out = self.main("projects", "exclude", "diary")
        self.assertEqual(code, 0)
        self.assertIn("kept on this device only", out)
        self.assertIn("Anything already shared before stays", out)
        _, out = self.main("projects", "discover")
        self.assertIn("excluded", out)
        _, out = self.main("projects", "add", "--all")
        self.assertIn("0 project(s) registered", out)
        self.assertEqual(Manifest.load(self.paths.manifest).projects, [])

    def test_include_makes_it_registrable_again(self):
        self.main("projects", "exclude", "diary")
        _, out = self.main("projects", "include", "diary")
        self.assertIn("shared again", out)
        _, out = self.main("projects", "add", "--all")
        self.assertIn("1 project(s) registered", out)

    def test_unknown_ids_and_missing_ids_are_clear_errors(self):
        with self.assertRaises(RuntimeError):
            cli.HANDLERS["projects"](self.paths, type("A", (), {"action": "exclude", "ids": ["ghost"]})())
        with self.assertRaises(RuntimeError):
            cli.HANDLERS["projects"](self.paths, type("A", (), {"action": "exclude", "ids": []})())

    def test_list_shows_registered_and_excluded_projects(self):
        add_project(self.paths, Project("app"))
        self.main("projects", "exclude", "app")
        _, out = self.main("projects", "list")
        self.assertIn("app", out)
        self.assertIn("excluded: stays on this device", out)

    def test_discover_flags_the_candidate(self):
        profiles.set_excluded(self.paths, ["diary"], True)
        cands = discover(self.paths, Manifest.load(self.paths.manifest), Device.load(self.paths.device))
        self.assertTrue(cands[0].excluded)
        self.assertIn("excluded", format_candidates(cands)[0])


class SetupTests(unittest.TestCase):
    def test_auto_projects_skips_excluded_folders(self):
        from orca_sync.setup_cmd import run_setup
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            remote = make_remote(tmp)
            home = tmp / "claude"
            home.mkdir()
            paths = Paths(home, tmp / "root", exchange_dir=tmp / "ex", codex_home=tmp / "codex")
            proj = tmp / "work" / "diary"
            proj.mkdir(parents=True)
            (tmp / ".claude.json").write_text(json.dumps({"projects": {str(proj): {}}}), encoding="utf-8")
            init_repo(paths, remote, str(tmp / "projects"), check_private=False)
            dev = Device.load(paths.device)
            dev.exclude = ["diary"]
            dev.save(paths.device)
            out = []
            run_setup(paths, remote="", projects=[], skip_private_check=True, autostart=False, yes=False,
                      auto_projects=True, out=out.append)
            self.assertEqual(Manifest.load(paths.manifest).projects, [])
            self.assertIn("No new projects discovered", "\n".join(out))


if __name__ == "__main__":
    unittest.main()


class RemoveTests(unittest.TestCase):
    def test_remove_unregisters_everywhere_without_deleting_any_file(self):
        from orca_sync.sync import remove_projects
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            remote = make_remote(tmp)
            a = make_device(tmp, "a", remote)
            b = make_device(tmp, "b", remote)
            add_project(a, Project("gone"))
            add_project(a, Project("kept"))
            enc = encode_path(str(tmp / "a" / "projects" / "gone"))
            note = a.claude_home / "projects" / enc / "memory" / "MEMORY.md"
            write(note, "remember")
            sync_once(a)
            sync_once(b)
            self.assertEqual(remove_projects(a, ["gone", "nope"]), ["gone"])
            self.assertEqual([p.id for p in Manifest.load(a.manifest).projects], ["kept"])
            self.assertEqual(note.read_text(), "remember")                       # local file untouched
            self.assertTrue((a.repo / "memory" / "gone" / "MEMORY.md").exists())  # saved memory stays in the repo
            rep = sync_once(b)
            self.assertEqual(rep.deleted + rep.trashed, [])
            self.assertEqual([p.id for p in Manifest.load(b.manifest).projects], ["kept"])
            self.assertEqual(remove_projects(a, ["gone"]), [])                    # repeat is harmless
