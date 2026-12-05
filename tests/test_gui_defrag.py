# SPDX-License-Identifier: GPL-3.0-or-later
"""The Defrag tab with a pretend engine, drawn off-screen."""
import os
import sys
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
    from diskygui import mapmodel as mm
    from diskygui.defragtab import admin_wrap
    from diskygui.runner import EngineRunner
    from diskygui.theme import THEMES
    from diskygui.window import MainWindow
    HAVE_QT = True
except ImportError as missing:
    if "PySide6" not in str(missing):
        raise                   # our own code failing to import must fail loudly, never skip
    HAVE_QT = False

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_engine.py")


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class DefragTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def open(self, scenario, fs):
        self.win = MainWindow(theme=THEMES["w98"], drives=lambda: [],
                              runners={"Defrag": EngineRunner([sys.executable, FAKE, scenario])})
        self.win.resize(1180, 760)
        self.win.show()
        self.addCleanup(self.win.close)
        tab = next(p for p in self.win.pages if p.title == "Defrag")
        self.assertEqual(tab.title, "Defrag")
        tab.fs_type = lambda path: fs
        tab.device_of = lambda path: "/dev/sdz9"
        self.win.tabs.setCurrentIndex(2)
        tab.set_folder("/a/folder")
        return tab

    def wait(self, done, seconds=5.0):
        end = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), end, "timed out")
            self.app.processEvents()
            time.sleep(0.005)

    def scan(self, tab):
        tab.scan_button.click()
        self.wait(lambda: tab.mode is None)

    def test_linux_file_system_scan_then_defragment_all(self):
        tab = self.open("good", "btrfs")
        self.assertEqual(tab.scan_command(), ("fragfiles", "/a/folder", ()))        # no password asked
        self.assertFalse(tab.defrag_button.isEnabled())                             # nothing scanned yet
        self.scan(tab)
        self.assertEqual(tab.status.text(), "2 of 10 files are in more than one piece (20.0 %), holding 8.0 MiB "
                                            "of 20.0 MiB. 1 could not be read, e.g. vm.qcow2 (Permission denied).")
        self.assertEqual([tab.files.item(i).text() for i in range(2)],
                         ["64 pieces    8.0 MiB    /drive/big.bin", "3 pieces    4.0 KiB    /drive/small.txt"])
        self.assertEqual((tab.defrag_button.text(), tab.defrag_button.isEnabled()), ("Defragment all", True))
        asked = []
        tab.confirm = lambda text: asked.append(text) or False
        tab.defrag_button.click()
        self.assertEqual((len(asked), tab.mode), (1, None))                         # "no" runs nothing
        self.assertIn("all 2 fragmented files", asked[0])
        self.assertIn("checked afterwards", asked[0])
        tab.confirm = lambda text: True
        tab.defrag_button.click()
        self.wait(lambda: tab.mode is None)
        self.assertEqual(tab.runner.last_argv[-4:], ["defragall", "/a/folder", "--json", "--stdin-stop"])
        self.assertEqual(tab.status.text(),
                         "Done: 1 of 2 files. 64 pieces before, 1 after. The content of every file was checked: "
                         "unchanged. 1 could not be defragmented by the system's tool and were left as they were. "
                         "Scan again to see the drive as it is now.")
        self.assertEqual(tab.files.item(0).text(), "1 pieces    8.0 MiB    /drive/big.bin")
        self.assertFalse(tab.defrag_button.isEnabled())                             # until the next scan

    def test_defragment_all_can_be_stopped_and_a_changed_file_is_said(self):
        tab = self.open("slow", "ext4")
        tab.fragmented = 2
        tab.update_buttons()
        tab.confirm = lambda text: True
        tab.defrag_button.click()
        self.wait(lambda: "1 of 2" in tab.status.text())
        self.assertEqual((tab.defrag_button.text(), tab.defrag_button.isEnabled(), tab.scan_button.isEnabled()),
                         ("Stop defragmenting", True, False))
        tab.defrag_button.click()
        self.wait(lambda: tab.mode is None)
        self.assertIn("Stopped after 1 of 2 files.", tab.status.text())
        self.assertTrue(tab.defrag_button.isEnabled())                              # the rest can be done later
        tab = self.open("toolfail", "ext4")
        tab.fragmented = 2
        tab.update_buttons()
        tab.confirm = lambda text: True
        tab.defrag_button.click()
        self.wait(lambda: tab.mode is None)
        self.assertIn("changed during defragmenting", tab.status.text())

    def squares(self, tab):
        """What the map really shows: the state of every square, by name."""
        from diskygui import mapmodel
        out, _ = tab.model.squares(400)
        return {mapmodel.NAMES[int(c)] for c in out}

    def test_the_map_shows_where_the_files_lie_on_linux_file_systems(self):
        # Found 2026-11-27 on a real ext4 drive: after a scan every square was still "free".
        tab = self.open("good", "ext4")
        self.scan(tab)
        self.assertEqual(len(tab.model.states), 1000)
        self.assertTrue({"good", "bad"} <= self.squares(tab))         # files in one piece and in pieces, drawn
        self.assertIn("untouched", self.squares(tab))                 # and the free space between them
        self.assertEqual(tab.caption.text(), "Drive layout: where the files lie (a scan only reads)")
        self.assertNotIn("only the files in this folder", tab.status.text())
        tab.map.refresh() if hasattr(tab.map, "refresh") else None
        self.app.processEvents()
        img = tab.map.grab().toImage()                                # and it really paints them
        colours = {img.pixelColor(x, y).name() for x in range(0, img.width(), 7) for y in range(0, img.height(), 7)}
        self.assertIn(tab.theme.frag["fragmented"].lower(), colours)

    def test_a_file_in_a_square_is_never_hidden_by_free_space(self):
        from diskygui.mapmodel import MapModel, GOOD, BAD
        m = MapModel(layout=True)
        m.set_total_blocks(1000)
        m.set_blocks(500, 1, BAD)
        m.set_blocks(10, 1, GOOD)
        m.cursor = None
        out, _ = m.squares(10)                                         # 100 blocks per square
        self.assertEqual((int(out[0]), int(out[5])), (GOOD, BAD))

    def test_btrfs_and_folder_scans_say_what_the_map_is(self):
        tab = self.open("btrfs_addresses", "btrfs")
        self.scan(tab)
        self.assertIn("btrfs's own address space", tab.caption.text())
        tab = self.open("folder_only", "ext4")
        self.scan(tab)
        self.assertIn("The map shows only the files in this folder", tab.status.text())

    def test_an_old_engine_without_a_layout_still_works(self):
        tab = self.open("old_engine", "ext4")
        self.scan(tab)
        self.assertIn("2 of 10 files", tab.status.text())
        self.assertEqual(self.squares(tab), set())

    def test_another_place_never_inherits_the_last_scans_defragment_all(self):
        # Found 2026-11-27: after a scan, picking another drive kept "Defragment all" on for a place never scanned.
        tab = self.open("good", "btrfs")
        self.scan(tab)
        self.assertTrue(tab.defrag_button.isEnabled())
        tab.set_folder("/another/drive")
        self.assertFalse(tab.defrag_button.isEnabled())
        self.assertEqual((tab.fragmented, self.squares(tab)), (0, set()))

    def test_on_the_system_drive_other_tabs_work_in_the_home_folder_not_the_test_folder(self):
        # Found 2026-11-27: picking the system NVMe, Defrag scanned "~/Disky Business test files", which exists
        # only once a test made it: "Not a folder".
        from diskygui.drives import TEST_FOLDER
        tab = self.open("good", "btrfs")
        tab.set_folder(os.path.join("/home/someone", TEST_FOLDER))
        self.assertEqual(tab.folder, "/home/someone")
        self.assertEqual(tab.panel.folder_box.text(), "/home/someone")          # and that is what it shows
        speed = next(p for p in self.win.pages if p.title == "Speed")
        test = next(p for p in self.win.pages if p.title == "Test")
        speed.set_folder(os.path.join("/home/someone", TEST_FOLDER))
        test.set_folder(os.path.join("/home/someone", TEST_FOLDER))
        self.assertEqual(speed.folder, "/home/someone")
        self.assertEqual(test.folder, os.path.join("/home/someone", TEST_FOLDER))    # the Test tab keeps its own

    def test_exfat_offers_no_defragment_all(self):
        tab = self.open("good", "exfat")
        tab.scan_command = lambda: ("fragscan", "/a/folder", ())
        self.scan(tab)
        self.assertEqual((tab.fragmented, tab.defrag_button.isEnabled()), (0, False))
        tab.confirm = lambda text: True                 # even a "yes" must start nothing here
        tab.defrag_or_stop()
        self.assertIsNone(tab.mode)

    def test_exfat_scan_asks_for_admin_draws_the_map_and_offers_no_defrag(self):
        tab = self.open("good", "exfat")
        self.assertIn("admin password", tab.status.text())
        mode, target, wrap = tab.scan_command()
        self.assertEqual((mode, target, list(wrap)), ("fragscan", "/dev/sdz9", admin_wrap()))
        self.assertEqual(wrap[0], "pkexec")
        tab.device_of = lambda path: "/a/folder"        # the pretend engine needs no password
        tab.scan_command = lambda: ("fragscan", "/a/folder", ())
        self.scan(tab)
        self.assertIn("2 of 10 files", tab.status.text())
        self.assertIn("No defragmenter is offered for exFAT", tab.status.text())
        self.assertFalse(tab.defrag_button.isEnabled())
        tab.confirm = lambda text: True
        tab.defrag_or_stop()
        self.assertIsNone(tab.mode)
        self.assertEqual(len(tab.model.states), 1000)
        self.assertEqual(tab.model.counts()["bad"], 1)                               # the fragmented cluster
        tab.map.refresh()
        bad = [i for i, s in enumerate(tab.map._shown.tolist()) if s == mm.BAD]
        self.assertEqual({tab.map.blocks_of(i)[0] for i in bad}, {310})             # and it shows on the map

    def test_an_empty_folder_is_not_shown_as_0_of_0(self):
        tab = self.open("frag", "ext4")
        tab.on_event({"event": "frag_files", "files": 0, "fragmented_files": 0, "file_bytes": 0,
                      "fragmented_bytes": 0, "skipped": 0, "worst": []})
        self.assertEqual(tab.summary, "No files with data here to scan.")

    def test_a_small_share_is_not_shown_as_nothing(self):
        from diskygui.defragtab import share_text
        self.assertEqual([share_text(9, 50000), share_text(0, 10), share_text(2, 10), share_text(1, 1000)],
                         ["under 0.1 %", "0 %", "20.0 %", "0.1 %"])

    def test_other_file_systems_offer_nothing(self):
        tab = self.open("good", "vfat")
        self.assertFalse(tab.scan_button.isEnabled())
        self.assertIsNone(tab.scan_command())
        self.assertIn("No fragmentation information for FAT", tab.status.text())

    def test_no_password_and_errors_are_said_plainly(self):
        tab = self.open("nopassword", "btrfs")
        self.scan(tab)
        self.assertEqual(tab.status.text(), "Not scanned: the admin password was not given.")
        tab = self.open("refuse", "btrfs")
        self.scan(tab)
        self.assertEqual(tab.status.text(), "This is not an exFAT volume.")

    def test_windows_drives_get_the_reason_not_a_scan(self):
        from diskygui.defragtab import NTFS_WHY
        tab = self.open("good", "ntfs3")
        self.assertEqual((tab.status.text(), tab.scan_button.isEnabled()), (NTFS_WHY, False))
        tab.set_folder("")
        self.assertEqual(tab.status.text(), "Pick a drive, then press Start scan.")

    def test_theme_reaches_the_defrag_tab(self):
        tab = self.open("good", "btrfs")
        self.win.theme_button.click()
        self.assertIs(tab.map.theme, self.win.theme)
        self.assertIn(self.win.theme.frag["fragmented"], tab.swatches[3][0].styleSheet())

    def test_the_defrag_map_cannot_be_mistaken_for_the_test_map(self):
        tab = self.open("good", "btrfs")
        test_map = self.win.pages[0].map
        for _ in THEMES:
            t = self.win.theme
            self.assertNotEqual(tab.map.style.name, test_map.style.name)            # another shape
            self.assertNotEqual(tab.map.style.size, test_map.style.size)
            mine = {tab.map.colours[k] for k in ("written", "good", "bad")}
            theirs = {test_map.colours[k] for k in ("written", "good", "changed", "overwritten")}
            self.assertEqual(mine & theirs, set(), t.name)                           # other colours
            self.assertEqual(tab.map.colours["good"], t.frag["whole"])
            self.win.theme_button.click()


if __name__ == "__main__":
    unittest.main()
