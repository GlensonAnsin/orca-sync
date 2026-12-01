import tempfile
import unittest
from pathlib import Path
from orca_sync.lock import AlreadyRunning, acquire_singleton, is_running
from orca_sync.logfile import make_logger
from orca_sync.sync import Paths
from orca_sync.watch import run_watch


class LockTests(unittest.TestCase):
    def test_second_holder_is_refused_and_probe_sees_it(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sub" / "watch.lock"
            self.assertFalse(is_running(p))
            with acquire_singleton(p):
                self.assertTrue(is_running(p))
                with self.assertRaises(AlreadyRunning):
                    with acquire_singleton(p):
                        pass
            self.assertFalse(is_running(p))
            with acquire_singleton(p):   # reusable after release
                pass


class LogTests(unittest.TestCase):
    def test_lines_are_timestamped_and_appended(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "logs" / "w.log"
            log = make_logger(p)
            log("hello")
            log("world")
            lines = p.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d hello$")

    def test_file_is_trimmed_to_whole_recent_lines(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "w.log"
            log = make_logger(p, max_bytes=500, keep_bytes=200)
            for i in range(60):
                log(f"line number {i:03d}")
            text = p.read_text(encoding="utf-8")
            self.assertLess(len(text.encode("utf-8")), 500 + 60)
            self.assertIn("line number 059", text)
            self.assertNotIn("line number 000", text)
            self.assertTrue(text.splitlines()[0].startswith("20"))  # starts on a line boundary


class WatchLockTests(unittest.TestCase):
    def test_watch_refuses_to_run_twice(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            paths = Paths(d / "claude", d / "root")
            (d / "root").mkdir()
            lock = paths.lock_file
            with acquire_singleton(lock):
                with self.assertRaises(AlreadyRunning):
                    run_watch(paths, with_config=False, iterations=1, lock_path=lock,
                              log=lambda m: None)


if __name__ == "__main__":
    unittest.main()
