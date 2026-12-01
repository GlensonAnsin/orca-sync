import tempfile
import unittest
from pathlib import Path
from orca_sync import status
from orca_sync.engine import Report
from orca_sync.lock import acquire_singleton
from orca_sync.pathmap import Device
from orca_sync.sessions.common import write_json
from orca_sync.sessions.export import ExportReport
from orca_sync.sessions.importer import ImportReport
from orca_sync.sync import Paths


class StatusTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.paths = Paths(self.tmp / "claude", self.tmp / "root", exchange_dir=self.tmp / "ex")
        self.paths.root.mkdir()
        Device("x", {}, device_id="me").save(self.paths.device)

    def info(self, **kw):
        kw.setdefault("autostart_installed", False)
        return status.build_status(self.paths, **kw)

    def test_fresh_state(self):
        info = self.info()
        self.assertEqual(info["device_id"], "me")
        self.assertFalse(info["watcher_running"])
        self.assertIsNone(info["config"])
        self.assertFalse(status.needs_attention(info))
        text = "\n".join(status.format_status(info))
        self.assertIn("Config sync: never", text)
        self.assertIn("Session sync: never", text)

    def test_records_and_formats(self):
        rep = Report(pushed=["a", "b"], pulled=["c"], conflicts=["k"], blocked=[("s", ["private key"])])
        status.record_config(self.paths, rep)
        status.record_sessions(self.paths, ExportReport(exported=["x"]), ImportReport(created=["y"], forked=["z"]))
        info = self.info()
        self.assertEqual(info["config"]["pushed"], 2)
        self.assertEqual(info["sessions"]["forked"], 1)
        self.assertTrue(status.needs_attention(info))
        text = "\n".join(status.format_status(info))
        self.assertIn("pushed 2, pulled 1", text)
        self.assertIn("private key", text)

    def test_success_clears_previous_error_and_error_needs_attention(self):
        status.record_error(self.paths, "config", "boom")
        self.assertTrue(status.needs_attention(self.info()))
        status.record_config(self.paths, Report())
        self.assertFalse(status.needs_attention(self.info()))

    def test_conflict_files_need_attention_and_trash_is_counted(self):
        f = self.paths.conflicts / "20260101-000000" / "files" / "skills" / "a.md"
        f.parent.mkdir(parents=True)
        f.write_text("x", encoding="utf-8")
        t = self.paths.trash_dir / "20260101-000000" / "files" / "b.md"
        t.parent.mkdir(parents=True)
        t.write_text("x", encoding="utf-8")
        info = self.info()
        self.assertEqual((info["conflicts"], info["trash"]), (1, 1))
        self.assertTrue(status.needs_attention(info))

    def test_other_devices_listed_with_last_export(self):
        (self.paths.exchange / "me").mkdir(parents=True)
        other = self.paths.exchange / "dev2"
        other.mkdir()
        write_json(other / ".manifest.json", {})
        (self.paths.exchange / ".stfolder").mkdir()
        info = self.info()
        self.assertEqual([d["id"] for d in info["devices"]], ["dev2"])
        self.assertIsNotNone(info["devices"][0]["last_export"])
        self.assertIn("dev2", "\n".join(status.format_status(info)))

    def test_forks_counted_from_import_state(self):
        write_json(self.paths.import_state, {"forks": {"a": "1", "b": "2"}})
        self.assertEqual(self.info()["forks"], 2)

    def test_watcher_running_probe(self):
        with acquire_singleton(self.paths.lock_file):
            self.assertTrue(self.info()["watcher_running"])

    def test_ago_formatting(self):
        self.assertEqual(status._ago(5), "just now")
        self.assertEqual(status._ago(120), "2 min ago")
        self.assertEqual(status._ago(7200), "2 h ago")
        self.assertEqual(status._ago(3 * 86400), "3 d ago")


if __name__ == "__main__":
    unittest.main()
