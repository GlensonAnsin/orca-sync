import tempfile
import unittest
from pathlib import Path
from orca_sync.pathmap import Project
from orca_sync.sync import add_project, sync_once
from tests.helpers import make_device, make_remote, write


class MarkerTests(unittest.TestCase):
    def test_project_without_memory_still_gets_a_folder_and_nothing_leaks_to_other_devices(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            remote = make_remote(tmp)
            a = make_device(tmp, "a", remote)
            b = make_device(tmp, "b", remote)
            add_project(a, Project("empty"))
            sync_once(a)
            self.assertTrue((a.repo / "memory" / "empty" / ".orca-project").exists())
            rep = sync_once(b)
            self.assertEqual(rep.pulled, [])
            self.assertEqual(rep.conflicts, [])
            self.assertEqual(sync_once(a).pushed, [])


if __name__ == "__main__":
    unittest.main()
