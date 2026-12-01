import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import Device
from orca_sync.sessions.common import iter_lines, read_json, write_atomic, write_json
from orca_sync.sessions.fork import fork_line
from orca_sync.sync import Paths


class ForkTests(unittest.TestCase):
    def test_replaces_every_occurrence(self):
        line = b'{"sessionId":"OLD","session_id":"OLD","x":"keep"}\n'
        self.assertEqual(fork_line(line, "OLD", "NEW"),
                         b'{"sessionId":"NEW","session_id":"NEW","x":"keep"}\n')

    def test_unrelated_line_unchanged(self):
        line = b'{"a":1}\n'
        self.assertEqual(fork_line(line, "OLD", "NEW"), line)


class DeviceTests(unittest.TestCase):
    def test_new_fields_roundtrip_and_ensure_id(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "device.json"
            dev = Device("base")
            self.assertTrue(dev.ensure_id())
            self.assertFalse(dev.ensure_id())
            dev.max_age_days = 30
            dev.save(p)
            dev2 = Device.load(p)
            self.assertEqual((dev2.device_id, dev2.max_age_days), (dev.device_id, 30))
            self.assertEqual(len(dev2.device_id), 12)

    def test_old_file_without_new_fields_still_loads(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "device.json"
            p.write_text('{"base_dir": "b", "overrides": {}}', encoding="utf-8")
            dev = Device.load(p)
            self.assertEqual((dev.device_id, dev.max_age_days), ("", 60))


class PathsTests(unittest.TestCase):
    def test_exchange_default_and_override(self):
        p = Paths(Path("h"), Path("r"))
        self.assertEqual(p.exchange, Path("r") / "exchange")
        self.assertEqual(p.tmp_dir, Path("r") / "tmp")
        self.assertEqual(p.import_state, Path("r") / "import_state.json")
        self.assertEqual(Paths(Path("h"), Path("r"), Path("x")).exchange, Path("x"))


class CommonTests(unittest.TestCase):
    def test_write_atomic_and_iter_lines(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write_atomic(d / "tmp", d / "out" / "f.jsonl", [b"a\n", b"b\n"])
            self.assertEqual(list(iter_lines(d / "out" / "f.jsonl")), [b"a\n", b"b\n"])
            self.assertEqual(list((d / "tmp").iterdir()), [])

    def test_json_helpers(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            self.assertEqual(read_json(p), {})
            p.write_text("not json", encoding="utf-8")
            self.assertEqual(read_json(p), {})
            write_json(p, {"a": 1})
            self.assertEqual(read_json(p), {"a": 1})


if __name__ == "__main__":
    unittest.main()
