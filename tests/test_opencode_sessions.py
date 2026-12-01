import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from orca_sync.pathmap import Device, Manifest, Project
from orca_sync.sessions import opencode
from orca_sync.sessions.common import read_json

FAKE = str(Path(__file__).with_name("fake_opencode.py"))
SID = "ses_aaaaaaaaaaaa0000000000000001"


def doc(sid, directory, updated_ms, text="hello"):
    return {"info": {"id": sid, "projectID": "p", "location": {"directory": directory},
                     "time": {"created": updated_ms, "updated": updated_ms}},
            "messages": [{"id": "msg_1", "text": text, "type": "user"}]}


class OpenCodeTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = Path(self._t.name)
        self.addCleanup(self._t.cleanup)
        self.root_a = self.tmp / "a" / "app"
        self.root_b = self.tmp / "b" / "app"
        self.root_a.mkdir(parents=True)
        self.root_b.mkdir(parents=True)
        self.store_a, self.store_b = self.tmp / "store_a", self.tmp / "store_b"
        self.manifest = Manifest([Project("app")])
        self.dev_a = Device("x", {"app": str(self.root_a)}, device_id="devA")
        self.dev_b = Device("x", {"app": str(self.root_b)}, device_id="devB")
        self.ex = self.tmp / "ex"
        self.state = self.tmp / "state.json"
        self.now = time.time()

    def client(self, store):
        return opencode.Client([sys.executable, FAKE], env={**os.environ, "FAKE_OPENCODE_STORE": str(store)})

    def put(self, store, sid, directory, age_s=3600, text="hello"):
        store.mkdir(parents=True, exist_ok=True)
        (store / f"{sid}.json").write_text(
            json.dumps(doc(sid, str(directory), int((self.now - age_s) * 1000), text)), encoding="utf-8")

    def export(self, dry_run=False, **kw):
        return opencode.export_opencode(self.client(self.store_a), self.ex, self.tmp / "tmp", "devA",
                                        self.manifest, self.dev_a, now=self.now, dry_run=dry_run, **kw)

    def import_(self, dry_run=False):
        return opencode.import_opencode(self.client(self.store_b), self.ex, self.tmp / "tmp", "devB",
                                        self.manifest, self.dev_b, self.state, dry_run=dry_run)

    def test_session_is_exported_with_a_placeholder_directory_and_imported_localised(self):
        self.put(self.store_a, SID, self.root_a)
        rep = self.export()
        self.assertEqual(rep.exported, [f"opencode/app/{SID}.json"])
        out = json.loads((self.ex / "devA" / "opencode" / "app" / f"{SID}.json").read_text(encoding="utf-8"))
        self.assertEqual(out["info"]["location"]["directory"], "{{PROJECT_ROOT}}")
        self.assertEqual(out["messages"][0]["text"], "hello")                   # everything else untouched
        imp = self.import_()
        self.assertEqual(imp.created, [f"devA/opencode/app/{SID}.json"])
        landed = json.loads((self.store_b / f"{SID}.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(landed["info"]["location"]["directory"]), self.root_b)

    def test_create_only_second_pass_and_existing_sessions_are_left_alone(self):
        self.put(self.store_a, SID, self.root_a, text="v1")
        self.export()
        self.import_()
        self.put(self.store_a, SID, self.root_a, text="v2 changed on A")
        self.assertEqual(self.export().exported, [])                            # already exported: create-only
        imp = self.import_()
        self.assertEqual((imp.created, imp.errors), ([], []))
        self.assertEqual(json.loads((self.store_b / f"{SID}.json").read_text(encoding="utf-8"))["messages"][0]["text"], "v1")

    def test_session_already_on_the_target_is_skipped_not_overwritten(self):
        self.put(self.store_a, SID, self.root_a, text="from A")
        self.put(self.store_b, SID, self.root_b, text="already on B")
        self.export()
        imp = self.import_()
        self.assertEqual(imp.created, [])
        self.assertEqual(json.loads((self.store_b / f"{SID}.json").read_text(encoding="utf-8"))["messages"][0]["text"], "already on B")

    def test_recently_active_old_and_unknown_sessions_are_not_exported(self):
        self.put(self.store_a, "ses_active", self.root_a, age_s=5)
        self.put(self.store_a, "ses_old", self.root_a, age_s=90 * 86400)
        rep = self.export()
        self.assertEqual(rep.exported, [])
        self.assertEqual(len(rep.skipped_live), 1)
        self.assertEqual(rep.skipped_old, 1)
        self.put(self.store_a, "ses_ok", self.root_a)
        self.assertEqual(self.export().exported, ["opencode/app/ses_ok.json"])

    def test_dry_run_writes_and_imports_nothing(self):
        self.put(self.store_a, SID, self.root_a)
        rep = self.export(dry_run=True)
        self.assertEqual(len(rep.exported), 1)
        self.assertFalse(self.ex.exists())
        self.export()
        self.import_(dry_run=True)
        self.assertFalse((self.store_b / f"{SID}.json").exists())
        self.assertEqual(read_json(self.state), {})

    def test_failed_import_is_reported_and_retried(self):
        self.put(self.store_a, SID, self.root_a)
        self.export()
        bad = opencode.Client([sys.executable, "-c", "import sys; sys.exit(1)"])
        imp = opencode.import_opencode(bad, self.ex, self.tmp / "tmp", "devB", self.manifest, self.dev_b,
                                       self.state, dry_run=False)
        self.assertEqual(len(imp.errors), 1)
        self.assertEqual(len(self.import_().created), 1)                        # retried and succeeds

    def test_find_command_uses_environment_override(self):
        old = os.environ.get("ORCA_SYNC_OPENCODE")
        os.environ["ORCA_SYNC_OPENCODE"] = f"{sys.executable} {FAKE}"
        self.addCleanup(lambda: os.environ.pop("ORCA_SYNC_OPENCODE") if old is None
                        else os.environ.__setitem__("ORCA_SYNC_OPENCODE", old))
        self.assertEqual(opencode.find_command()[0], sys.executable)


if __name__ == "__main__":
    unittest.main()
