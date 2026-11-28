import os
import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import (Device, Manifest, PathMapper, Project,
                               encode_path)


class PathMapTests(unittest.TestCase):
    def test_encode_matches_claude_folder_names(self):
        self.assertEqual(
            encode_path(r"C:\Users\COMPUTER\orca\projects\myapp"),
            "C--Users-COMPUTER-orca-projects-myapp")
        self.assertEqual(encode_path(r"c:\laragon\www\spcmoi_local"),
                         "c--laragon-www-spcmoi-local")

    def test_manifest_roundtrip_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "projects.json"
            self.assertEqual(Manifest.load(p).projects, [])
            m = Manifest([])
            m.upsert(Project("a", "https://x/a.git"))
            m.upsert(Project("a", "https://x/a2.git"))
            m.save(p)
            m2 = Manifest.load(p)
            self.assertEqual(len(m2.projects), 1)
            self.assertEqual(m2.get("a").remote, "https://x/a2.git")
            self.assertIsNone(m2.get("zzz"))

    def test_device_local_path_and_override(self):
        dev = Device(base_dir=r"C:\p", overrides={"crest": r"C:\laragon\www\Crest"})
        self.assertEqual(dev.local_path(Project("myapp")), os.path.join(r"C:\p", "myapp"))
        self.assertEqual(dev.local_path(Project("crest")), r"C:\laragon\www\Crest")

    def test_device_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "device.json"
            Device(r"C:\p", {"a": r"D:\a"}).save(p)
            dev = Device.load(p)
            self.assertEqual((dev.base_dir, dev.overrides), (r"C:\p", {"a": r"D:\a"}))

    def test_mapper_is_case_insensitive(self):
        m = Manifest([Project("crest")])
        dev = Device(r"C:\p", {"crest": r"C:\laragon\www\Crest"})
        mp = PathMapper(m, dev)
        self.assertEqual(mp.id_for_encoded("c--laragon-www-Crest"), "crest")
        self.assertEqual(mp.id_for_encoded("C--laragon-www-Crest"), "crest")
        self.assertEqual(mp.encoded_for_id("crest"), "C--laragon-www-Crest")
        self.assertIsNone(mp.id_for_encoded("unknown"))
        self.assertIsNone(mp.encoded_for_id("unknown"))

    def test_posix_style_paths_encode_like_claude(self):
        self.assertEqual(encode_path("/Users/me/my_app"), "-Users-me-my-app")
        dev = Device("/home/me/projects", {})
        mp = PathMapper(Manifest([Project("app")]), dev)
        self.assertEqual(mp.id_for_encoded(encode_path(os.path.join("/home/me/projects", "app"))), "app")

    def test_exact_case_wins_over_case_insensitive(self):
        m = Manifest([Project("a"), Project("b")])
        dev = Device("x", {"a": "/p/Foo", "b": "/p/foo"})
        mp = PathMapper(m, dev)
        self.assertEqual(mp.id_for_encoded("-p-Foo"), "a")
        self.assertEqual(mp.id_for_encoded("-p-foo"), "b")


if __name__ == "__main__":
    unittest.main()
