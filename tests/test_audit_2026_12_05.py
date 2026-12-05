# SPDX-License-Identifier: GPL-3.0-or-later
"""Findings of the 2026-12-05 code audit, one test each. Each was seen to fail before its fix."""
import argparse
import errno
import io
import json
import os
import shutil
import sys
import threading
import time
import unittest
from unittest import mock

from disky import cli, engine, fscare, helper, safety, selftest
from tests.test_audit_fixes import events, mountinfo
from tests.util import MIB, Folder

_real_read = os.read


def eio_at(bad_offset):
    """An os.read that fails with EIO, as a drive does, when it would cover `bad_offset` of a test file."""
    def read(fd, n):
        try:
            name = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            name = ""
        if name.endswith(".h2w"):
            at = os.lseek(fd, 0, os.SEEK_CUR)
            if at <= bad_offset < at + n:
                raise OSError(errno.EIO, os.strerror(errno.EIO))
        return _real_read(fd, n)
    return read


class Engine(unittest.TestCase):
    def test_1_an_unreadable_block_is_bad_and_the_rest_is_still_checked(self):
        with Folder() as d:
            events(["write", d, "--size", "16M", "--keep-free", "0"])
            with mock.patch.object(engine.os, "read", eio_at(2 * MIB + 4096)):
                code, out = events(["verify", d])
        summary = next(e for e in out if e["event"] == "summary")
        self.assertEqual((code, summary["verdict"]), (1, "bad"))
        self.assertEqual(summary["sectors"]["bad"], MIB // 512)              # one block, not the whole 8 MiB read
        self.assertEqual(summary["first_bad_offset"], 2 * MIB)
        self.assertEqual(summary["bytes_read"], 15 * MIB)                   # every other block was read and checked
        self.assertEqual(summary["missing_bytes"], 0)
        bad = [e for e in out if e["event"] == "blocks" and e["state"] == "bad"]
        self.assertEqual([(e["first"], e["count"]) for e in bad], [(2, 1)])
        self.assertTrue(any(e["event"] == "warning" and e["code"] == "read_error" for e in out))

    def test_1_a_dying_drive_is_not_a_flood_of_warnings(self):
        def zone(fd, n):                             # 40 unreadable blocks in a row, from 10 MiB
            try:
                name = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                name = ""
            at = os.lseek(fd, 0, os.SEEK_CUR)
            if name.endswith(".h2w") and at < 50 * MIB and 10 * MIB < at + n:
                raise OSError(errno.EIO, os.strerror(errno.EIO))
            return _real_read(fd, n)
        with Folder() as d:
            events(["write", d, "--size", "64M", "--keep-free", "0"])
            with mock.patch.object(engine.os, "read", zone):
                code, out = events(["verify", d])
        warned = [e["message"] for e in out if e.get("code") == "read_error"]
        self.assertEqual(len(warned), engine.NAMED_READ_ERRORS + 1)
        self.assertIn("40 blocks", warned[-1])
        self.assertEqual(sum(1 for e in out if e["event"] == "blocks" and e["state"] == "bad"), 40)   # map: all

    def test_item3_a_long_unreadable_zone_is_skipped_then_filled_in_and_nothing_goes_unchecked(self):
        def zone(fd, n):                             # blocks 64 to 191 cannot be read
            try:
                name = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                name = ""
            at = os.lseek(fd, 0, os.SEEK_CUR)
            if name.endswith(".h2w") and at < 192 * MIB and 64 * MIB < at + n:
                raise OSError(errno.EIO, os.strerror(errno.EIO))
            return _real_read(fd, n)
        with Folder() as d:
            events(["write", d, "--size", "256M", "--keep-free", "0"])
            with mock.patch.object(engine.os, "read", zone):
                code, out = events(["verify", d])
        summary = next(e for e in out if e["event"] == "summary")
        # the same answer as reading every block in order: all 128 unreadable blocks, nothing missing
        self.assertEqual((code, summary["verdict"], summary["sectors"]["bad"]), (1, "bad", 128 * 2048))
        self.assertEqual((summary["bytes_read"], summary["missing_bytes"], summary["first_bad_offset"]),
                         (128 * MIB, 0, 64 * MIB))
        blocks = [e for e in out if e["event"] == "blocks"]
        bad = sorted(e["first"] for e in blocks if e["state"] == "bad")
        self.assertEqual(bad, list(range(64, 192)))  # each unreadable block once, none left out
        after_zone = next(i for i, e in enumerate(blocks) if e["state"] == "good" and e["first"] >= 192)
        last_bad = max(i for i, e in enumerate(blocks) if e["state"] == "bad")
        self.assertLess(after_zone, last_bad)        # the first pass went past the zone; the second filled it in
        self.assertTrue(any(e.get("code") == "skipped_back" for e in out))

    def test_1_after_a_short_read_the_bad_mark_stays_in_its_own_block(self):
        bad = 3 * MIB + 512

        def short_then_eio(fd, n):                   # as the kernel does: what it could, then the error
            try:
                name = os.readlink(f"/proc/self/fd/{fd}")
            except OSError:
                name = ""
            at = os.lseek(fd, 0, os.SEEK_CUR)
            if name.endswith(".h2w") and at <= bad < at + n:
                if at < bad:
                    return _real_read(fd, bad - at)
                raise OSError(errno.EIO, os.strerror(errno.EIO))
            return _real_read(fd, n)
        with Folder() as d:
            events(["write", d, "--size", "16M", "--keep-free", "0"])
            with mock.patch.object(engine.os, "read", short_then_eio):
                code, out = events(["verify", d])
        summary = next(e for e in out if e["event"] == "summary")
        self.assertEqual(summary["sectors"]["bad"], (4 * MIB - bad) // 512)      # only the rest of block 3
        self.assertEqual(summary["bytes_read"], 16 * MIB - (4 * MIB - bad))

    def test_12_a_damaged_exfat_boot_sector_cannot_ask_for_gigabytes(self):
        # reported by a second audit: count and table length are taken from the boot sector as they are
        import struct
        from disky import exfat
        boot = bytearray(512)
        boot[3:11] = b"EXFAT   "
        struct.pack_into("<QQ", boot, 64, 0, 2048)                      # the volume: 1 MiB
        struct.pack_into("<5I", boot, 80, 128, 0xFFFFFFF0, 1024, 0xFFFFFFF0, 4)
        boot[108], boot[109] = 9, 3
        asked = []

        class Image(io.BytesIO):
            def read(self, n=-1):
                asked.append(n)
                return super().read(n)
        with self.assertRaises(exfat.ExfatError):
            exfat.Volume(Image(bytes(boot) + bytes(1 << 20)))
        self.assertLessEqual(max(asked), 512)                           # refused before reading the table
        # Found by the second audit: a header wrong but consistent with itself (a volume of 2^40 sectors on a
        # 4.5 KiB image) passed the checks above. The volume must also fit in what is really there.
        struct.pack_into("<QQ", boot, 64, 0, 1 << 40)
        struct.pack_into("<5I", boot, 80, 1, 0xFFFFFFF0, 0xFFFFFFF1, 0xFFFFFFF0, 4)
        asked.clear()
        with self.assertRaises(exfat.ExfatError):
            exfat.Volume(Image(bytes(boot) + bytes(4096)))
        self.assertLessEqual(max(asked), 512)

    def test_item2_an_input_output_error_while_writing_has_its_own_code(self):
        real_write = os.write

        def fail(fd, data):
            if os.readlink(f"/proc/self/fd/{fd}").endswith(".h2w"):
                raise OSError(errno.EIO, os.strerror(errno.EIO), "2.h2w")
            return real_write(fd, data)
        with Folder() as d, mock.patch.object(engine.os, "write", fail):
            code, out = events(["write", d, "--size", "16M", "--keep-free", "0"])
        err = next(e for e in out if e["event"] == "error")
        self.assertEqual((code, err["code"]), (3, "io_error"))
        self.assertIn("input/output error", err["message"])

    def test_4_verify_alone_notices_the_end_is_missing_when_told_how_much_was_written(self):
        with Folder() as d:
            events(["write", d, "--size", "16M", "--keep-free", "0"])
            os.truncate(os.path.join(d, "1.h2w"), 8 * MIB)
            code, out = events(["verify", d, "--expect-bytes", "16M"])
        summary = next(e for e in out if e["event"] == "summary")
        self.assertEqual((code, summary["verdict"], summary["missing_bytes"]), (1, "bad", 8 * MIB))

    def test_item1_a_later_check_alone_notices_a_lost_end_from_the_tests_record(self):
        with Folder() as d:
            events(["write", d, "--size", "16M", "--keep-free", "0"])
            self.assertEqual(engine.recorded_bytes(d), 16 * MIB)
            first = os.path.join(d, "1.h2w")
            st = os.stat(first)
            os.truncate(first, 8 * MIB)                         # the end of the data is lost (unplugged too early);
            os.utime(first, ns=(st.st_atime_ns, st.st_mtime_ns))   # lost data leaves the file's time as it was
            code, out = events(["verify", d])                   # no amount given: a restart, or the command line
        summary = next(e for e in out if e["event"] == "summary")
        self.assertEqual((code, summary["verdict"], summary["missing_bytes"]), (1, "bad", 8 * MIB))

    def test_item1_a_record_that_does_not_fit_the_files_is_never_used(self):
        with Folder() as d:
            events(["write", d, "--size", "16M", "--keep-free", "0"])
            first = os.path.join(d, "1.h2w")
            os.truncate(first, 8 * MIB)
            st = os.stat(first)
            os.utime(first, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 10))   # made again by another program, later
            self.assertIsNone(engine.recorded_bytes(d))
            code, out = events(["verify", d])
        summary = next(e for e in out if e["event"] == "summary")
        self.assertEqual(summary["missing_bytes"], 0)            # no false "Drive is bad" from an old record
        # Review finding: an OLDER complete test copied in with its times kept (cp -p) after the files were deleted
        # by hand must not borrow the record either.
        with Folder() as d, Folder() as elsewhere:
            events(["write", elsewhere, "--size", "4M", "--keep-free", "0"])
            older = os.path.join(elsewhere, "1.h2w")
            st = os.stat(older)
            os.utime(older, ns=(st.st_atime_ns, st.st_mtime_ns - 3600 * 10 ** 9))      # made an hour earlier
            events(["write", d, "--size", "16M", "--keep-free", "0"])
            os.unlink(os.path.join(d, "1.h2w"))
            shutil.copy2(older, os.path.join(d, "1.h2w"))     # times kept
            self.assertIsNone(engine.recorded_bytes(d))
            code, out = events(["verify", d])
        summary = next(e for e in out if e["event"] == "summary")
        self.assertEqual((summary["verdict"] in ("good", "not_verified"), summary["missing_bytes"]), (True, 0))

    def test_item1_the_record_is_ours_alone_and_delete_takes_it(self):
        with Folder() as d:
            events(["write", d, "--size", "4M", "--keep-free", "0"])
            record = os.path.join(d, engine.RECORD)
            self.assertEqual(os.path.getsize(record), engine.RECORD_BYTES)
            self.assertEqual([n for n, _ in engine.test_files(d)], [0])          # f3's names only: not a test file
            events(["clean", d, "--yes"])
            self.assertEqual(os.listdir(d), [])                  # Delete test files takes the record too
            with open(record, "w") as f:                         # someone's own file of that name
                f.write("my notes")
            events(["write", d, "--size", "4M", "--keep-free", "0"])
            self.assertEqual(open(record).read(), "my notes")    # never touched
            code, out = events(["clean", d, "--yes"])
            self.assertEqual(open(record).read(), "my notes")    # nor deleted
            self.assertNotIn(record, [e.get("message", "") for e in out][0])

    def test_5_a_separate_var_partition_counts_as_the_system_drive(self):
        info = mountinfo(("/", "btrfs", "/dev/sda2"), ("/var", "ext4", "/dev/sda3"), ("/mnt/usb", "vfat", "/dev/sdb1"))
        self.addCleanup(os.unlink, info)
        self.assertTrue(safety.is_system_drive("/var/tmp", info, home="/"))
        self.assertFalse(safety.is_system_drive("/mnt/usb", info, home="/"))

    def test_7_infinite_or_nonsense_sizes_are_refused_not_a_crash(self):
        for text in ("inf", "-inf", "nan", "1e400G"):
            with self.subTest(text), self.assertRaises(argparse.ArgumentTypeError):
                cli.parse_size(text)

    def test_8_an_answer_from_the_drive_service_that_is_not_json_is_refused_not_a_crash(self):
        class Done:
            returncode, stdout, stderr = 0, "not json", ""
        with self.assertRaises(fscare.Refused):
            fscare.facts("sdz1", run=lambda *a, **k: Done)
        with self.assertRaises(selftest.Refused):
            selftest.find("sdz", run=lambda *a, **k: Done)


class History(unittest.TestCase):
    """Item 7: the SMART tab says what changed since a drive was first read here."""

    def rows(self, spots, life):
        from diskygui.smart import Row
        return [Row("Worn-out spots replaced", f"{spots} sectors"), Row("Life left", f"{life} %"),
                Row("Hours switched on", "8 212 hours")]          # not a wear item: not kept

    def drive(self, serial="S123", usb=False, smart="ata", model="EXAMPLE SSD"):
        from diskygui import drives
        return drives.Drive(model, 1 << 40, "SSD", usb, drives.Health(), smart=smart, serial=serial)

    def test_item7_changes_since_first_read_and_no_serial_ever_stored(self):
        import datetime
        from diskygui import history
        with Folder() as d:
            file = os.path.join(d, "h.json")
            day1, day9 = datetime.date(2026, 12, 3), datetime.date(2026, 12, 11)
            first = history.remember(self.drive(), self.rows(0, 97), today=day1, file=file)
            self.assertEqual(history.note(first, self.rows(0, 97), today=day1), "")       # first day: nothing to say
            first = history.remember(self.drive(), self.rows(8, 94), today=day9, file=file)
            self.assertEqual(history.note(first, self.rows(8, 94), today=day9),
                             "Since it was first read here (3 December 2026): worn-out spots replaced 0 → 8, "
                             "life left 97 → 94.")
            self.assertEqual(history.note(first, self.rows(0, 97), today=day9),
                             "No change since it was first read here (3 December 2026).")
            text = open(file, encoding="utf-8").read()
            self.assertNotIn("S123", text)                  # the serial is only ever hashed
            self.assertNotIn("Hours", text)                 # only the wear items are kept
            history.remember(self.drive(), self.rows(9, 94), today=day9, file=file)
            self.assertEqual(len(json.load(open(file))[history.key(self.drive())]), 2)   # one per day

    def test_item7_drives_whose_serial_may_not_be_their_own_get_no_history(self):
        from diskygui import history
        for drive in (self.drive(serial=""), self.drive(usb=True), self.drive(smart="")):
            self.assertIsNone(history.key(drive))
        self.assertNotEqual(history.key(self.drive()), history.key(self.drive(serial="S124")))   # two drives

    def test_item7_a_broken_history_file_is_started_again_not_a_crash(self):
        from diskygui import history
        with Folder() as d:
            file = os.path.join(d, "h.json")
            with open(file, "w") as f:
                f.write("{not json")
            self.assertIsNotNone(history.remember(self.drive(), self.rows(0, 97), file=file))
            self.assertIn(history.key(self.drive()), json.load(open(file)))

    def test_item7_a_damaged_history_never_crashes_and_never_shows_junk(self):
        # review findings on 4f3e50f: a drive entry that is not a list raised; a stored value that is not a number
        # reached the screen ("cable errors x -> 3"); also a reading with a date that is not a date
        from diskygui import history
        name = history.key(self.drive())
        with Folder() as d:
            file = os.path.join(d, "h.json")
            for stored in (5, [["2026-01-01", {"Worn-out spots replaced": "x"}]], [["not a date", {}]]):
                with self.subTest(stored=stored):
                    with open(file, "w") as f:
                        json.dump({name: stored}, f)
                    first = history.remember(self.drive(), self.rows(3, 90), file=file)
                    self.assertNotIn("x", history.note(first, self.rows(3, 90)))

    def test_item7_a_placeholder_serial_gets_no_history(self):
        from diskygui import history
        for serial in ("0000000000", "          ", "FFFFFFFF"):    # cheap drives: the same for every one made
            self.assertIsNone(history.key(self.drive(serial=serial)))

    def test_item7_tests_never_write_into_the_users_data_folder(self):
        from diskygui import history
        self.assertNotIn(os.path.expanduser("~/.local/share"), history.path())


class Leftovers(unittest.TestCase):
    """A window that crashes or is killed must not leave a job running."""

    def setUp(self):
        self.threads = set(threading.enumerate())

    def tearDown(self):
        # Nor may a test leave a thread running: one that wakes later can run Python's garbage collector off the
        # window's thread, which crashed CI on Python 3.11 (see test_2_a_kill_signal...).
        end = time.monotonic() + 2
        while time.monotonic() < end and set(threading.enumerate()) - self.threads:
            time.sleep(0.01)
        self.assertEqual(set(threading.enumerate()) - self.threads, set(), "a thread outlived its test")

    def test_2_the_helper_stops_its_job_when_the_window_is_gone(self):
        seen, running = {}, threading.Event()

        def job(argv, stop):
            running.set()
            seen["stopped"] = stop.wait(5)          # a real job (a surface scan) would go on for hours
            return 130
        t0 = time.monotonic()
        helper.serve(lambda ev: None, job, lines=iter_until(running))     # the input closes while the job runs
        self.assertTrue(seen["stopped"])
        self.assertLess(time.monotonic() - t0, 4)

    def test_2_a_kill_signal_stops_the_helper_and_its_job(self):
        seen, stop = {}, threading.Event()

        def job(argv, job_stop):
            threading.Timer(0.1, stop.set).start()  # what the engine's SIGTERM handler does
            seen["stopped"] = job_stop.wait(5)
            return 130
        # The input stays open while the helper runs (only the kill signal ends it) and is released right after:
        # a thread left waiting past the test ran Python's garbage collector off the window's thread and crashed
        # CI on Python 3.11 (three runs, 2026-12-05; the crash's other thread was always this one).
        release = threading.Event()
        t0 = time.monotonic()
        try:
            helper.serve(lambda ev: None, job, lines=iter_until(release), stop=stop)
        finally:
            release.set()
        self.assertTrue(seen["stopped"])
        self.assertLess(time.monotonic() - t0, 4)

    def test_2_an_engine_run_by_the_window_stops_when_its_input_closes(self):
        stop = threading.Event()
        with mock.patch.object(sys, "stdin", io.StringIO("")):
            cli._listen(stop)
        self.assertTrue(stop.is_set())


def helper_line():
    return '{"cmd": "surface", "target": "sdz", "options": []}\n'


def iter_until(event):
    """One request, then the input closes once `event` is set."""
    yield helper_line()
    event.wait(10)


try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from diskygui.runner import EngineRunner
    from diskygui.theme import THEMES
    from diskygui.window import MainWindow
    HAVE_QT = True
except ImportError as missing:
    if "PySide6" not in str(missing):
        raise
    HAVE_QT = False

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_engine.py")


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class Window(unittest.TestCase):
    def finished(self, scenario):
        app = QApplication.instance() or QApplication([])
        win = MainWindow(theme=THEMES["w98"], runner=EngineRunner([sys.executable, FAKE, scenario]), drives=list)
        self.addCleanup(win.close)
        tab = win.pages[0]
        tab.set_folder("/a/folder")
        tab.go.click()
        end = time.monotonic() + 5
        while tab.mode is not None:
            self.assertLess(time.monotonic(), end)
            app.processEvents()
            time.sleep(0.005)
        return tab

    def test_item2_could_not_run_is_not_coloured_like_a_bad_drive(self):
        tab = self.finished("refuse")                # test files already there: nothing about the drive
        self.assertEqual((tab.verdict_title.text(), tab.verdict_state), ("Could not run.", "untouched"))
        tab = self.finished("crash")                 # the engine died: nothing about the drive either
        self.assertEqual(tab.verdict_state, "untouched")

    def test_item2_the_drive_failing_while_writing_stays_red(self):
        tab = self.finished("io_error")
        self.assertEqual((tab.verdict_title.text(), tab.verdict_state), ("The drive stopped answering.", "bad"))
        self.assertIn("input/output error", tab.verdict_detail.text())
        self.assertIn("another port", tab.verdict_detail.text())

    def test_item6_hovering_a_square_says_where_and_what_in_the_tabs_words(self):
        QApplication.instance() or QApplication([])
        win = MainWindow(theme=THEMES["w98"], runner=EngineRunner([sys.executable, FAKE, "good"]), drives=list)
        self.addCleanup(win.close)
        win.resize(1180, 760)
        win.show()
        test, surface, defrag = win.pages[0], win.pages[3], win.pages[4]
        test.model.set_total_blocks(4096)                    # 4 GiB of 1 MiB blocks
        test.model.set_blocks(0, 4096, 2)                    # good
        test.model.set_blocks(2048, 3, 5)                    # 3 bad at 2 GiB
        test.map.resize(800, 400)
        test.map.refresh()
        square = next(i for i in range(len(test.map._shown)) if test.map.blocks_of(i)[0] <= 2048
                      < sum(test.map.blocks_of(i)))
        a, n = test.map.blocks_of(square)
        bad = len(set(range(a, a + n)) & {2048, 2049, 2050})
        good = f", good {n - bad}" if n > bad else ""
        mib = lambda v: f"{v:,}".replace(",", " ")          # noqa: E731  (thousands grouped as on the SMART tab)
        self.assertEqual(test.map.describe(square), f"At {mib(a)} MiB – {mib(a + n)} MiB: bad {bad}{good}")
        wide = test.map
        wide.model.set_total_blocks(1 << 20)                 # 1 TiB: squares hundreds of MiB wide
        wide.model.set_blocks(0, 1 << 20, 2)
        wide.model.set_blocks(5, 1, 5)                       # one bad block among good ones: worst comes first
        wide.refresh()
        self.assertRegex(wide.describe(0), r"^At 0\.0 GiB – \d+\.\d GiB: bad 1, good \d+$")
        surface.model.set_total_blocks(10)
        surface.model.set_blocks(0, 10, 5)
        surface.map.resize(800, 400)
        surface.map.refresh()
        self.assertIn("unreadable", surface.map.describe(0))  # the Surface tab's own word, not "bad"
        defrag.model.set_total_blocks(10)
        defrag.model.set_blocks(0, 10, 5)
        defrag.map.resize(800, 400)
        defrag.map.refresh()
        self.assertEqual(defrag.map.describe(0).split(": ")[1], "file in pieces 1")      # no place: unknown there
        self.assertNotIn("GiB", defrag.map.describe(0))

    # Items 8 and 9 in three tests, so a crash on CI (Python 3.11, 2026-12-05) shows which step it follows.
    def test_item8_9a_the_worst_thing_found_decides_the_card(self):
        from diskygui import surfacetab
        from diskygui.theme import THEMES as LOOKS
        for look in LOOKS.values():                          # every look has its orange, used on map and legend
            self.assertTrue(look.very_slow, look.name)
        self.assertEqual(surfacetab.headline({"blocks": {"unreadable": 1, "very_slow": 3}}),
                         ("bad", "Unreadable blocks found."))
        self.assertEqual(surfacetab.headline({"blocks": {"very_slow": 3, "slow": 9}})[0], "overwritten")
        self.assertEqual(surfacetab.headline({"blocks": {"fast": 9}, "stopped": True}), ("untouched", "Stopped."))
        self.assertEqual(surfacetab.headline({"blocks": {"fast": 9}}), ("good", "Every block read in good time."))

    def surface_with_result(self):
        QApplication.instance() or QApplication([])
        win = MainWindow(theme=THEMES["neon"], runner=EngineRunner([sys.executable, FAKE, "good"]), drives=list)
        self.addCleanup(win.close)
        tab = win.pages[3]
        tab.result = {"blocks": {"fast": 5, "very_slow": 1}, "total_bytes": 6 << 20}
        tab.on_finished(0, "")
        return win, tab

    def test_item8_9b_surface_result_card_and_very_slow_in_orange(self):
        win, tab = self.surface_with_result()
        self.assertEqual(tab.map.colours["overwritten"], THEMES["neon"].very_slow)
        self.assertNotEqual(win.pages[0].map.colours["overwritten"], THEMES["neon"].very_slow)  # Test map: own blue
        self.assertTrue(tab.card_on)
        self.assertEqual(tab.card.title.text(), "Very slow blocks found.")
        self.assertIn(THEMES["neon"].very_slow, tab.card.mark.styleSheet())
        self.assertIn("border: 1px solid", tab.card.mark.styleSheet())     # visible in every look

    def test_item8_9c_the_card_follows_a_change_of_look(self):
        win, tab = self.surface_with_result()
        win.set_theme(THEMES["w98"])                         # review finding: the card kept the old look's colours
        self.assertEqual(tab.card.mark.styleSheet(), f"background: {THEMES['w98'].very_slow}; "
                                                     f"border: 1px solid {THEMES['w98'].field_text};")

    def test_zz_end(self):
        """Nothing with Qt: if CI crashes after this one, the cause is not one step but the file's windows."""

    def test_item5_test_and_surface_reports_name_every_damaged_place(self):
        tab = self.finished("bad")                   # fake drive: one bad block at 57 MiB
        self.assertTrue(tab.save.isEnabled())
        with Folder() as d:
            out = os.path.join(d, "report.txt")
            asked = []
            tab.ask_path = lambda suggested: asked.append(suggested) or out
            self.assertEqual(tab.save_test_report(), out)
            text = open(out, encoding="utf-8").read()
        self.assertTrue(os.path.basename(asked[0]).startswith("disky-test-folder-"))   # no drive picked here
        self.assertIn("Drive is bad: 1 block, first at 57.0 MiB.", text)
        self.assertIn("Damaged places:\n  57 MiB – 58 MiB: bad\n", text)
        self.assertIn("bad 8", text)                   # sectors, in the legend's words
        tab.ask_path = lambda suggested: ""          # cancelled: nothing written, no error
        self.assertIsNone(tab.save_test_report())
        surface = tab.window().pages[3]
        self.assertFalse(surface.save.isEnabled())   # no result yet
        surface.model.set_total_blocks(3000)
        surface.model.set_blocks(0, 3000, 2)
        surface.model.set_blocks(2000, 2, 5)
        surface.result = {"blocks": {"fast": 2998, "unreadable": 2}, "total_bytes": 3000 << 20,
                          "read_bytes": 2998 << 20, "slowest_ms": 12.5, "first_unreadable_offset": 2000 << 20,
                          "device": "sdz"}
        surface.on_finished(1, "")
        self.assertTrue(surface.save.isEnabled())
        with Folder() as d:
            out = os.path.join(d, "s.txt")
            surface.ask_path = lambda suggested: out
            surface.save_surface_report()
            text = open(out, encoding="utf-8").read()
        self.assertIn("Unreadable blocks found.", text)
        self.assertIn("  2 000 MiB – 2 002 MiB: unreadable\n", text)
        self.assertIn("First unreadable block at: 2.0 GiB", text)            # 2000 MiB = 1.95 GiB, one decimal

    def test_item5_a_report_never_names_a_drive_that_was_not_tested(self):
        # review finding on 3ae1dae: after picking another drive, Save stayed on and named the new drive
        tab = self.finished("good")
        self.assertTrue(tab.save.isEnabled())
        tab.panel.set_folder("/b/another")                   # what picking another drive does
        self.assertFalse(tab.save.isEnabled())
        self.assertIsNone(tab.save_test_report())
        tab = self.finished("good")
        tab.panel.drives = []                                # the drive list changes under it: the report keeps
        with Folder() as d:                                  # the folder that was tested
            out = os.path.join(d, "r.txt")
            tab.ask_path = lambda suggested: out
            tab.save_test_report()
            self.assertIn("Folder: /a/folder\n", open(out, encoding="utf-8").read())

    def test_item5_a_dying_drive_report_names_the_first_200_places_and_counts_the_rest(self):
        from diskygui.mapmodel import MapModel
        from diskygui.mapwidget import places
        m = MapModel()
        m.set_total_blocks(1000)
        m.set_blocks(0, 1000, 2)
        for i in range(0, 1000, 4):                  # 250 separate bad blocks
            m.set_blocks(i, 1, 5)
        lines = places(m, (5,), {"bad": "Bad"})
        self.assertEqual(len(lines), 201)
        self.assertEqual(lines[-1], "  and 50 more")

    def test_item7_the_smart_tab_says_what_changed_since_first_read(self):
        import datetime
        from diskygui import drives, history
        from diskygui.smart import Row
        QApplication.instance() or QApplication([])
        win = MainWindow(theme=THEMES["w98"], runner=EngineRunner([sys.executable, FAKE, "good"]), drives=list)
        self.addCleanup(win.close)
        tab = win.pages[2]
        d = drives.Drive("EXAMPLE SSD", 1 << 40, "SSD", False, drives.Health(), smart="ata", serial="S9")
        then = [Row("Worn-out spots replaced", "0 sectors")]
        now = [Row("Worn-out spots replaced", "8 sectors")]
        history.remember(d, then, today=datetime.date(2026, 12, 1))     # into the tests' own data folder
        tab.show(d, now, "")
        self.assertIn("Since it was first read here (1 December 2026): worn-out spots replaced 0 → 8.",
                      tab.detail.text())

    def test_item4_a_good_verdict_says_how_fast_and_how_long(self):
        app = QApplication.instance() or QApplication([])
        win = MainWindow(theme=THEMES["w98"], runner=EngineRunner([sys.executable, FAKE, "good"]), drives=list)
        self.addCleanup(win.close)
        tab = win.pages[0]
        tab.set_folder("/a/folder")
        tab.go.click()
        end = time.monotonic() + 5
        while tab.mode is not None:
            self.assertLess(time.monotonic(), end)
            app.processEvents()
            time.sleep(0.005)
        detail = tab.verdict_detail.text()
        self.assertIn("Every block matched. Writing 120 MiB/s;", detail)   # the engine's own average, MiB kept
        self.assertRegex(detail, r"; \d+ s in all\.$")
        tab.speeds, tab.mode = {"write": 0.4, "verify": 523.7}, "test"   # a dying card: never "0 MiB/s"
        self.assertIn("Writing 0.4 MiB/s, reading 524 MiB/s;", tab._pace())

