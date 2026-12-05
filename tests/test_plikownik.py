import contextlib
import io
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from watchdog import events

from plikownik import cli, config, db, library, scanner, search, watcher


def make_pdf(text: str) -> bytes:
    """A minimal one-page PDF with ASCII text."""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.root = self.tmp / "docs"
        self.root.mkdir()
        self.db_path = self.tmp / "index.db"
        self.con = db.connect(self.db_path)
        self.addCleanup(self.con.close)
        library.add_root(self.con, str(self.root))

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path

    def scan(self):
        return scanner.scan(self.con, self.db_path)

    def found(self, query="", tags=None):
        return sorted(h.path.relative_to(self.root).as_posix()
                      for h in search.search(self.con, query, tags))

    def tags(self, name):
        return library.edit_tags(self.con, str(self.root / name), [], [])

    def tag(self, name, *tags):
        library.edit_tags(self.con, str(self.root / name), list(tags), [])


class SearchTest(Base):
    def test_polish_characters(self):
        self.write("a.txt", "Parametry: ŁĄCZE światłowodowe")
        self.scan()
        for query in ("łącze", "lacze", "ŁĄCZE", "swiatlo"):
            self.assertEqual(self.found(query), ["a.txt"], query)

    def test_cp1250(self):
        self.write("old.txt", "zażółć gęślą jaźń".encode("cp1250"))
        self.scan()
        self.assertEqual(self.found("gesla"), ["old.txt"])

    def test_pdf(self):
        self.write("a.pdf", make_pdf("resistor datasheet"))
        stats = self.scan()
        self.assertEqual(stats.warnings, [])
        self.assertEqual(self.found("datasheet"), ["a.pdf"])

    def test_damaged_pdf_is_found_by_name(self):
        self.write("broken.pdf", b"not a pdf")
        self.assertEqual(len(self.scan().warnings), 1)
        self.assertEqual(self.found("broken"), ["broken.pdf"])
        self.assertEqual(self.scan().unchanged, 1)

    def test_markdown_tags_and_title(self):
        self.write("n.md", "---\ntags: [Sieć, dom]\ntitle: Ruter\n---\n"
                           "# Nagłówek\n#vpn text `#no`\n```\n#neither\n```\n")
        self.scan()
        self.assertEqual(self.tags("n.md"), ["dom", "sieć", "vpn"])
        self.assertEqual(self.found(tags=["siec"]), ["n.md"])
        self.assertEqual(self.found("ruter"), ["n.md"])

    def test_short_and_quoted_words(self):
        self.write("a.txt", 'układ 5V "cytat" OR')
        self.scan()
        for query in ("5v", '"cytat"', "or"):
            self.assertEqual(self.found(query), ["a.txt"], query)

    def test_exclusions(self):
        self.write(".env", "SECRET=1")
        self.write("node_modules/x.txt", "dependency")
        self.write("private/p.txt", "diary")
        self.write("debug.log", "log")
        self.write(config.IGNORE_FILE, "private/\n*.log\n" + config.IGNORE_FILE + "\n")
        self.write("ok.txt", "ok")
        self.assertEqual(self.scan().added, 1)


class ChangeTest(Base):
    def test_second_scan_does_nothing(self):
        self.write("a.txt", "alpha")
        self.write("sub/b.md", "beta")
        self.assertEqual(self.scan().added, 2)
        with mock.patch.object(scanner, "_index", side_effect=AssertionError):
            stats = self.scan()
        self.assertEqual((stats.added, stats.updated, stats.moved, stats.unchanged), (0, 0, 0, 2))

    def test_edit_keeps_user_tags_and_replaces_native(self):
        path = self.write("a.md", "first #old")
        self.scan()
        self.tag("a.md", "mine")
        path.write_text("second version #new", encoding="utf-8")
        self.assertEqual(self.scan().updated, 1)
        self.assertEqual(self.tags("a.md"), ["mine", "new"])
        self.assertEqual(self.found("first"), [])

    def test_move_keeps_tags(self):
        path = self.write("a.txt", "alpha")
        self.scan()
        self.tag("a.txt", "keep")
        (self.root / "sub").mkdir()
        path.rename(self.root / "sub" / "renamed.txt")
        stats = self.scan()
        self.assertEqual((stats.moved, stats.added, stats.missing), (1, 0, 0))
        self.assertEqual(self.tags("sub/renamed.txt"), ["keep"])
        self.assertEqual(self.found("renamed"), ["sub/renamed.txt"])
        self.assertEqual(self.found("alpha"), ["sub/renamed.txt"])

    def test_copy_then_delete_is_a_move(self):
        path = self.write("a.txt", "alpha")
        self.scan()
        self.tag("a.txt", "keep")
        shutil.copyfile(path, self.root / "b.txt")
        path.unlink()
        self.assertEqual(self.scan().moved, 1)
        self.assertEqual(self.tags("b.txt"), ["keep"])

    def test_move_onto_path_of_deleted_file(self):
        a = self.write("a.txt", "alpha")
        b = self.write("b.txt", "beta")
        self.scan()
        self.tag("a.txt", "from-a")
        self.tag("b.txt", "from-b")
        b.unlink()
        self.scan()
        a.rename(b)
        self.assertEqual(self.scan().moved, 1)
        self.assertEqual(self.tags("b.txt"), ["from-a"])

    def test_atomic_save(self):
        path = self.write("a.txt", "alpha")
        self.scan()
        self.tag("a.txt", "keep")
        temp = self.write("a.txt.new", "gamma delta")
        os.replace(temp, path)
        self.assertEqual(self.scan().updated, 1)
        self.assertEqual(self.tags("a.txt"), ["keep"])

    def test_deleted_file_returns_with_tags(self):
        path = self.write("a.txt", "alpha")
        self.scan()
        self.tag("a.txt", "keep")
        path.unlink()
        self.assertEqual(self.scan().missing, 1)
        self.assertEqual(self.found("alpha"), [])
        self.write("a.txt", "alpha")
        self.scan()
        self.assertEqual(self.tags("a.txt"), ["keep"])
        self.assertEqual(self.found("alpha"), ["a.txt"])

    def test_locked_file_keeps_content_and_is_retried(self):
        path = self.write("a.txt", "alpha")
        self.scan()
        path.write_text("beta version", encoding="utf-8")
        with mock.patch("builtins.open", side_effect=PermissionError(13, "locked")):
            stats = self.scan()
        self.assertEqual((stats.updated, len(stats.warnings)), (0, 1))
        self.assertEqual(self.found("alpha"), ["a.txt"])
        self.assertEqual(self.scan().updated, 1)
        self.assertEqual(self.found("beta"), ["a.txt"])

    def test_two_files_swap_directories(self):
        self.write("x/a.txt", "alpha")
        self.write("y/b.txt", "beta")
        self.scan()
        self.tag("x/a.txt", "A")
        self.tag("y/b.txt", "B")
        (self.root / "x").rename(self.root / "x2")
        (self.root / "y").rename(self.root / "y2")
        self.assertEqual(self.scan().moved, 2)
        self.assertEqual(self.tags("x2/a.txt"), ["a"])
        self.assertEqual(self.tags("y2/b.txt"), ["b"])

    def test_unavailable_folder_is_left_alone(self):
        self.write("a.txt", "alpha")
        self.scan()
        self.root.rename(self.tmp / "unplugged")
        stats = self.scan()
        self.assertEqual((stats.missing, len(stats.warnings)), (0, 1))

    def test_empty_files_do_not_swap_tags(self):
        a = self.write("a.txt", "")
        self.scan()
        self.tag("a.txt", "keep")
        self.write("other.txt", "")
        a.unlink()
        self.assertEqual(self.scan().moved, 0)


class CliTest(Base):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--db", str(self.db_path), *args])
        return code, out.getvalue() + err.getvalue()

    def test_commands(self):
        path = self.write("a.txt", "alpha")
        self.assertEqual(self.run_cli("scan")[0], 0)
        self.assertIn("net", self.run_cli("tag", str(path), "Net")[1])
        self.assertIn("a.txt  [net]", self.run_cli("search", "-t", "net")[1])
        self.assertIn("no tags", self.run_cli("tag", str(path), "-r", "net")[1])
        self.assertEqual(self.run_cli("search", "nothing-here")[0], 1)
        self.assertEqual(self.run_cli("add", str(self.root))[0], 2)
        self.assertEqual(self.run_cli("remove", str(self.root))[0], 0)
        self.assertIn("no folders", self.run_cli("roots")[1])


class ScheduleTest(unittest.TestCase):
    def make(self):
        schedule = watcher.Schedule(delay=3, interval=600, now=0)
        self.assertTrue(schedule.due(0))  # scan at start
        schedule.started()
        schedule.finished(0, 0, False)
        return schedule

    def test_waits_for_quiet(self):
        schedule = self.make()
        schedule.changed(10)
        schedule.changed(12)
        self.assertFalse(schedule.due(14))
        self.assertTrue(schedule.due(15))

    def test_endless_changes_do_not_starve(self):
        schedule = self.make()
        for second in range(0, 61):
            schedule.changed(second)
        self.assertTrue(schedule.due(60))

    def test_periodic_and_retry(self):
        schedule = self.make()
        self.assertFalse(schedule.due(599))
        self.assertTrue(schedule.due(600))
        schedule.finished(600, 0, True)
        self.assertTrue(schedule.due(660))
        schedule.finished(660, 0, True)
        self.assertFalse(schedule.due(779))  # the retry delay doubles
        self.assertTrue(schedule.due(780))

    def test_slow_scans_are_spaced_out(self):
        schedule = self.make()
        schedule.finished(100, 5, False)
        schedule.changed(100)
        self.assertFalse(schedule.due(149))
        self.assertTrue(schedule.due(150))

    def test_rest_after_a_very_long_scan_is_limited(self):
        schedule = self.make()
        schedule.finished(1000, 600, False)
        schedule.changed(1000)
        self.assertTrue(schedule.due(1060))

    def test_change_during_scan_is_kept(self):
        schedule = self.make()
        schedule.changed(10)
        schedule.started()
        schedule.changed(11)
        schedule.finished(12, 0, False)
        self.assertTrue(schedule.due(14))


class HandlerTest(Base):
    def reported(self, event):
        schedule = mock.Mock()
        handler = watcher.ChangeHandler(
            str(self.root), scanner.database_files(self.root / "own.db"), schedule)
        handler.dispatch(event)
        return schedule.changed.called

    def test_filtering(self):
        def path(name):
            return str(self.root / name)

        self.assertTrue(self.reported(events.FileModifiedEvent(path("a.txt"))))
        self.assertTrue(self.reported(events.FileMovedEvent(path("a.tmp"), path("a.txt"))))
        self.assertTrue(self.reported(events.DirMovedEvent(path("x"), path("y"))))
        for event in (events.FileModifiedEvent(path("node_modules/a.txt")),
                      events.FileCreatedEvent(path(".env")),
                      events.FileModifiedEvent(path("own.db-wal")),
                      events.DirModifiedEvent(path("sub")),
                      events.FileOpenedEvent(path("a.txt")),
                      events.FileClosedNoWriteEvent(path("a.txt"))):
            self.assertFalse(self.reported(event), event)


class IgnoreFileTest(Base):
    def test_reading_the_ignore_file_does_not_trigger_a_scan(self):
        path = self.write(config.IGNORE_FILE, "*.log\n")
        schedule = mock.Mock()
        handler = watcher.ChangeHandler(str(self.root), set(), schedule)
        event = events.FileModifiedEvent(str(path))
        handler.dispatch(event)
        self.assertFalse(schedule.changed.called)
        os.utime(path, ns=(1, 1))
        handler.dispatch(event)
        self.assertTrue(schedule.changed.called)


class WatchesTest(Base):
    def test_recreated_and_removed_folders(self):
        schedule, observer = mock.Mock(), watcher.Observer()
        observer.start()
        self.addCleanup(observer.join)
        self.addCleanup(observer.stop)
        watches = watcher.Watches(observer, set(), schedule, self.fail)
        roots = [str(self.root)]
        watches.sync(roots)
        self.root.rmdir()
        watches.sync(roots)
        self.assertEqual(watches.active, {})
        self.root.mkdir()
        watches.sync(roots)
        time.sleep(0.5)
        schedule.reset_mock()
        self.write("a.txt", "alpha")
        deadline = time.monotonic() + 10
        while not schedule.changed.called and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(schedule.changed.called)
        watches.sync([])
        self.assertEqual(watches.active, {})


class WatchTest(Base):
    def wait_for(self, condition):
        deadline = time.monotonic() + 15
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out")
            time.sleep(0.05)

    def test_picks_up_changes_without_looping(self):
        self.write("start.txt", "initial")
        stop, scans = threading.Event(), []
        real_scan = scanner.scan

        def counting_scan(*args):
            stats = real_scan(*args)
            scans.append(stats)
            return stats

        def run():
            con = db.connect(self.db_path)  # SQLite connections are per thread
            try:
                watcher.watch(con, self.db_path, 3600, 0.2, lambda m: None,
                              lambda m: None, stop=stop)
            finally:
                con.close()

        with mock.patch.object(scanner, "scan", counting_scan):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.wait_for(lambda: self.found("initial") == ["start.txt"])
                path = self.write("sub/new.txt", "fresh content")
                self.wait_for(lambda: self.found("fresh") == ["sub/new.txt"])
                self.tag("sub/new.txt", "keep")  # writing while watching
                path.rename(self.root / "moved.txt")
                self.wait_for(lambda: self.found("fresh") == ["moved.txt"])
                self.assertEqual(self.tags("moved.txt"), ["keep"])
                time.sleep(1.5)
                count = len(scans)
                time.sleep(1.5)
                self.assertEqual(len(scans), count, "scans keep triggering themselves")
            finally:
                stop.set()
                thread.join(timeout=15)
        self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
