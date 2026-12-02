import subprocess
import sys
import unittest
from unittest import mock
from orca_sync import procs


class QuietProcessTests(unittest.TestCase):
    def test_children_get_no_console_window_on_windows(self):
        with mock.patch.object(procs, "_NO_WINDOW", 0x08000000), \
                mock.patch.object(procs.subprocess, "run") as run:
            procs.run(["git", "x"], capture_output=True)
        self.assertEqual(run.call_args.kwargs["creationflags"], 0x08000000)

    def test_other_platforms_are_untouched(self):
        with mock.patch.object(procs, "_NO_WINDOW", 0), mock.patch.object(procs.subprocess, "run") as run:
            procs.run(["git", "x"])
        self.assertNotIn("creationflags", run.call_args.kwargs)

    def test_it_really_runs_a_command(self):
        r = procs.run([sys.executable, "-c", "print('hi')"], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "hi")

    def test_no_background_code_calls_subprocess_run_directly(self):
        from pathlib import Path
        base = Path(procs.__file__).parent
        offenders = [p.name for p in base.rglob("*.py")
                     if p.name != "procs.py" and "subprocess.run(" in p.read_text(encoding="utf-8")
                     and p.name not in ("prereqs.py", "syncthing.py")]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
