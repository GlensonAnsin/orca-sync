import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace as NS
from orca_sync import ui, views
from orca_sync.engine import Report
from orca_sync.health import Check
from orca_sync.session_search import Hit
from orca_sync.sessions.export import ExportReport
from orca_sync.sessions.importer import ImportReport

NOW = 1_800_000_000.0


class Modes:
    def setUp(self):
        self.addCleanup(ui.set_mode)          # back to auto-detection
        ui.set_mode(color=True, unicode=True)


class PlainByDefaultTests(unittest.TestCase):
    def test_captured_output_is_not_a_terminal(self):
        ui.set_mode()
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertFalse(ui.rich())

    def test_off_means_no_escape_codes_and_working_is_a_noop(self):
        self.addCleanup(ui.set_mode)
        ui.set_mode(color=False, unicode=False)
        self.assertEqual(ui.paint("x", "red", "bold"), "x")
        self.assertEqual(ui.sym("ok"), "+")
        with ui.working("busy"):
            pass


class ToolkitTests(Modes, unittest.TestCase):
    def test_paint_and_strip_roundtrip(self):
        text = ui.paint("hello", "green", "bold")
        self.assertIn("\x1b[", text)
        self.assertEqual(ui.strip(text), "hello")
        self.assertEqual(ui.vlen(text), 5)

    def test_box_lines_have_equal_visible_width_unicode_and_ascii(self):
        for uni in (True, False):
            ui.set_mode(color=True, unicode=uni)
            lines = ui.box([ui.paint("short", "red"), "a much longer line of text here"], "title")
            self.assertEqual(len({ui.vlen(l) for l in lines}), 1, lines)
            self.assertEqual(len(lines), 4)

    def test_table_aligns_columns_and_clips_long_cells(self):
        lines = ui.table(("id", "path"), [("a", "x" * 100), ("bb", "y")], max_col=20)
        self.assertEqual(len(lines), 4)
        self.assertLessEqual(max(ui.vlen(l) for l in lines), 2 + 2 + 2 + 20)
        self.assertIn("…", ui.strip(lines[2]))

    def test_gradient_keeps_the_text(self):
        self.assertEqual(ui.strip(ui.gradient("orca-sync")), "orca-sync")

    def test_banner_contains_the_name(self):
        self.assertIn("orca-sync", ui.strip("\n".join(ui.banner())))


class ViewTests(Modes, unittest.TestCase):
    def text(self, lines):
        return ui.strip("\n".join(lines))

    def info(self, **kw):
        base = {"now": NOW, "device_id": "me", "watcher_running": True, "autostart_installed": True,
                "config": {"at": NOW - 120, "pushed": 2, "pulled": 1, "deleted": 0, "trashed": 0,
                          "conflicts": 0, "blocked": [], "error": ""},
                "sessions": {"at": NOW - 30, "exported": 3, "created": 1, "extended": 0, "forked": 0, "error": ""},
                "devices": [{"id": "d2", "last_export": NOW - 3600}], "conflicts": 0, "forks": 0, "trash": 0}
        base.update(kw)
        return base

    def test_status_shows_counts_and_everything_ok(self):
        t = self.text(views.status_view(self.info()))
        for want in ("device me", "running", "2 min ago", "2 pushed", "1 pulled", "3 exported", "d2", "in order"):
            self.assertIn(want, t)

    def test_status_attention_box_and_never_synced_hint(self):
        t = self.text(views.status_view(self.info(conflicts=2, config={
            "at": NOW, "pushed": 0, "pulled": 0, "conflicts": 2, "blocked": [["k", ["private key"]]], "error": "boom"})))
        self.assertIn("needs attention", t)
        self.assertIn("boom", t)
        self.assertIn("private key", t)
        t = self.text(views.status_view(self.info(config=None, sessions=None)))
        self.assertIn("nothing synced yet", t)

    def test_report_views(self):
        t = self.text(views.report_view(Report(pushed=["a"], conflicts=["c"], blocked=[("s", ["token"])]), False))
        self.assertIn("1 pushed", t)
        self.assertIn("conflict", t)
        self.assertIn("blocked (token)", t)
        self.assertIn("already in sync", self.text(views.report_view(Report(), False)))
        self.assertIn("dry run", self.text(views.report_view(Report(), True)))
        s = self.text(views.sessions_view(ExportReport(exported=["x"]), ImportReport(forked=["y"], errors=["e"]), False))
        self.assertIn("1 exported", s)
        self.assertIn("1 forked", s)
        self.assertIn("could not import: e", s)

    def test_health_and_doctor_summaries(self):
        ok = self.text(views.health_view([Check("a", 0, "fine")]))
        self.assertIn("all checks passed", ok)
        bad = self.text(views.health_view([Check("a", 0, "fine"), Check("b", 2, "broken")]))
        self.assertIn("1 problem(s)", bad)
        self.assertIn("ready", self.text(views.doctor_view([(True, "x")])))
        self.assertIn("1 thing(s) to do", self.text(views.doctor_view([(True, "x"), (False, "y")])))

    def test_lists_and_search(self):
        c = NS(id="app", path="/p", remote="", sources=["claude"], registered=False, excluded=False, nested_in="parent")
        self.assertIn("in parent", self.text(views.candidates_view([c])))
        self.assertIn("no projects found", self.text(views.candidates_view([])))
        hidden = NS(id="diary", path="/d", remote="", sources=["claude"], registered=False, excluded=True, nested_in="")
        self.assertIn("excluded", self.text(views.candidates_view([hidden])))
        b = NS(commit="abcdef1234567890", when="2026-01-02T03:04:05+00:00", files=3, subject="sync")
        self.assertIn("abcdef1234", self.text(views.backups_view([b])))
        e = NS(stamp="20260101-000000", key="files/a.md")
        self.assertIn("files/a.md", self.text(views.entries_view([e])))
        h = Hit("claude", "app", "11111111-2222", ["me"], "2026-01-02T03:04:05Z", "user", "rotate the Key now")
        lines = views.search_view([h], "key", False, 50)
        self.assertIn("\x1b[", "\n".join(lines))                       # match is highlighted
        self.assertIn("1 match(es)", self.text(lines))

    def test_home_screen_for_a_new_and_a_set_up_device(self):
        new = self.text(views.home_view(None))
        self.assertIn("gh repo create orca-sync-config --private", new)
        self.assertIn("setup --remote", new)
        ready = self.text(views.home_view(self.info()))
        for want in ("the only commands you need", "status", "sync", "search", "restore --at DATE"):
            self.assertIn(want, ready)
        self.assertIn("syncing in the background", ready)
        stopped = self.text(views.home_view(self.info(watcher_running=False)))
        self.assertIn("autostart install", stopped)
        busy = self.text(views.home_view(self.info(conflicts=1)))
        self.assertIn("needs attention", busy)

    def test_no_command_prints_the_start_here_screen_and_succeeds(self):
        import tempfile
        from orca_sync import cli
        ui.set_mode(color=False, unicode=True)
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as d, redirect_stdout(buf):
            code = cli.main(["--root", d, "--claude-home", d])
        self.assertEqual(code, 0)
        self.assertIn("set this device up in two steps", buf.getvalue())

    def test_error_line(self):
        self.assertIn("error: nope", ui.strip(views.error("nope")))


if __name__ == "__main__":
    unittest.main()
