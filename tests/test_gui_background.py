# SPDX-License-Identifier: GPL-3.0-or-later
"""A self-test runs inside the drive, so the window stays free for other drives while it runs. Nothing else may
be started on the drive under test, and the test can be stopped at any time."""
import os
import sys
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton
    from diskygui import drives as dr
    from diskygui.runner import EngineRunner
    from diskygui.theme import THEMES
    from diskygui.window import MainWindow
    HAVE_QT = True
except ImportError:
    HAVE_QT = False

FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_engine.py")


def drive(model, device):
    return dr.Drive(model, 400 << 20, "HDD", True, dr.Health(), [dr.Volume(device + "1", 400 << 20, "exfat", [])],
                    path="/d/" + device, smart="ata", device=device)


class Actions:
    """Stands in for the real drive actions: notes what was asked, changes nothing."""
    done = []
    can_mount = can_unmount = can_remove = staticmethod(lambda d: True)
    mount = staticmethod(lambda d: Actions.done.append("mount") or (True, "Mounted."))
    unmount = staticmethod(lambda d: Actions.done.append("unmount") or (True, "Unmounted."))
    remove = staticmethod(lambda d: Actions.done.append("remove") or (True, "Switched off."))


@unittest.skipUnless(HAVE_QT, "PySide6 is not installed")
class SelfTestInTheBackground(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def open(self, smart="slow", surface="slow"):
        found = [drive("EXAMPLE ONE", "sdy"), drive("EXAMPLE TWO", "sdz")]
        self.win = MainWindow(theme=THEMES["w98"], drives=lambda: list(found), runners={
            "SMART": EngineRunner([sys.executable, FAKE, smart]),
            "Surface": EngineRunner([sys.executable, FAKE, surface])})
        self.win.resize(1180, 760)
        self.win.show()
        self.closing = []
        self.win.confirm_close = lambda text: self.closing.append(text) or True
        self.addCleanup(self.win.deleteLater)           # Qt takes the window apart itself, in its own order,
        self.addCleanup(self.win.close)                 # before Python collects what is left (runs first)
        Actions.done = []
        for p in self.win.pages:
            p.panel.read_smart = lambda d: ([], "")
            p.read_smart = lambda d: ([], "")
            p.panel.actions = Actions
            p.wrap = lambda: ()
            p.confirm = lambda text: True
            p.panel.settle()
        self.smart = self.page("SMART")
        self.smart.wrap = lambda: ["env", "PRETEND_PROMPT=1"]
        self.ran, real = [], self.smart.runner.start
        self.smart.runner.start = lambda *a, **k: self.ran.append(a[2:]) or real(*a, **k)
        return self.smart

    def page(self, title, row=None):
        p = next(x for x in self.win.pages if x.title == title)
        self.win.tabs.setCurrentWidget(p)
        p.panel.settle()
        if row is not None:
            p.panel.drive_list.setCurrentRow(row)
            p.panel.settle()
        self.app.processEvents()
        return p

    def wait(self, done, seconds=5.0):
        end = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), end, "timed out")
            self.app.processEvents()
            time.sleep(0.005)

    def begin(self, **kw):
        """A long self-test on the first drive, followed until it reports progress."""
        tab = self.open(**kw)
        self.page("SMART", 0)
        tab.long_button.click()
        self.wait(lambda: tab.mode == "following" and "40 %" in tab.test_progress.percent.text())
        return tab

    def buttons(self, page):
        return [w for w in vars(page).values() if isinstance(w, QPushButton)]

    def test_the_other_tabs_stay_free_and_the_drive_under_test_is_kept_free(self):
        tab = self.begin()
        self.assertFalse(tab.working)
        self.assertEqual(self.ran, [("--kind", "long", "--start"), ("--follow",)])
        self.assertTrue(all(p.locked_by is None and p.panel.isEnabled() for p in self.win.pages))
        for title in ("Test", "Speed", "Surface", "Defrag", "Maintenance"):
            p = self.page(title)                                    # it comes with the drive under test picked
            self.assertEqual(p.panel.current_drive().device, "sdy", title)
            self.assertFalse(any(b.isEnabled() for b in self.buttons(p)), title)
            self.assertIn("self-test is running on this drive", p.lock_note.text(), title)
            self.assertFalse(p.lock_note.isHidden(), title)
            self.assertTrue(p.panel.drive_list.isEnabled(), title)  # another drive can be picked
            with self.assertRaises(RuntimeError):                   # and no code path starts a job on it either
                p.set_busy("anything")
            self.assertIsNone(p.mode)
        surface = self.page("Surface", 1)                           # the other drive is free
        self.assertTrue(surface.go.isEnabled())
        self.assertTrue(surface.lock_note.isHidden())
        surface.panel.drive_list.setCurrentRow(0)                   # and back to the one under test
        surface.panel.settle()
        self.assertFalse(surface.go.isEnabled())
        self.page("Surface", 1)                                     # leave that tab on the other drive
        self.page("SMART")
        self.assertEqual(tab.panel.current_drive().device, "sdy")   # the SMART tab stays with its drive
        tab.stop_button.click()
        self.wait(lambda: tab.mode is None)
        self.assertEqual(self.ran[2:], [("--abort",)])
        self.assertEqual(tab.test_status.text(), "Self-test: The self-test was stopped before it finished.")
        surface = self.page("Surface", 0)
        self.assertTrue(surface.go.isEnabled())                     # the drive is free again
        self.assertEqual(surface.lock_note.text(), "")

    def test_picking_the_drive_under_test_switches_any_tab_off(self):
        """Also a tab that does nothing itself when another drive is picked."""
        from diskygui.tabbase import TabBase

        class Plain(TabBase):
            title = "Plain"

            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.go = QPushButton("Go")

            def on_folder(self, folder, hint):
                pass

            def update_buttons(self):
                if hasattr(self, "go"):
                    self.go.setEnabled(True)
        tab = Plain(THEMES["w98"], drives=lambda: [drive("EXAMPLE ONE", "sdy"), drive("EXAMPLE TWO", "sdz")])
        self.addCleanup(tab.deleteLater)
        tab.panel.read_smart = lambda d: ([], "")
        tab.panel.settle()
        tab.set_testing({"sdy": ("SMART", "self-test")})
        for row, free in ((1, True), (0, False), (1, True)):
            tab.panel.drive_list.setCurrentRow(row)
            tab.panel.settle()
            self.assertEqual((tab.go.isEnabled(), tab.lock_note.text() == ""), (free, free), row)

    def test_another_drive_can_be_worked_on_and_the_self_test_can_still_be_stopped(self):
        tab = self.begin()
        surface = self.page("Surface", 1)
        surface.go.click()
        self.wait(lambda: surface.mode is not None)
        self.assertEqual(surface.runner.last_argv[-4:], ["surface", "sdz", "--json", "--stdin-stop"])
        self.assertEqual((tab.mode, tab.locked_by), ("following", "Surface"))
        self.assertEqual([b for b in self.buttons(tab) if b.isEnabled()], [tab.stop_button])
        self.page("SMART")
        QTest.keyClick(self.win, Qt.Key_Escape)                     # Esc on the SMART tab: the proper stop
        self.wait(lambda: tab.mode is None)
        self.assertEqual(self.ran[2:], [("--abort",)])
        self.assertIsNotNone(surface.mode)                          # the other job was not touched
        surface.runner.stop()
        self.wait(lambda: surface.mode is None)

    def test_stop_waits_while_the_admin_rights_are_in_use(self):
        tab = self.begin()
        self.win.admin.client = object()                            # another tab's job runs in the admin helper
        tab.stop_button.click()
        self.assertEqual((tab.mode, tab.stop_wanted), ("following", False))
        self.assertIn("Stop the self-test when that job is done", tab.test_progress.left.text())
        self.win.admin.client = None
        tab.stop_button.click()
        self.wait(lambda: tab.mode is None)

    def test_a_stop_that_fails_goes_on_watching_the_test(self):
        tab = self.begin(smart="noabort")
        tab.stop_button.click()
        self.wait(lambda: len(self.ran) == 4 and tab.mode == "following")
        self.assertEqual(self.ran[2:], [("--abort",), ("--follow",)])
        self.wait(lambda: "Not stopped (The self-test could not be stopped.)" in tab.test_progress.left.text())
        self.assertFalse(tab.stop_wanted)
        self.assertIn("sdy", self.page("Surface").testing)          # the drive is still kept free

    def test_drive_actions_on_the_drive_under_test_warn_first(self):
        self.begin()
        p = self.page("Surface", 0)
        asked = []
        p.panel.confirm = lambda text: asked.append(text) or False
        for button in (p.panel.mount_button, p.panel.unmount_button, p.panel.remove_button):
            button.click()
        self.assertEqual((len(asked), Actions.done, p.panel.acting), (3, [], False))
        self.assertTrue(all(t.startswith("Warning: a self-test is running on EXAMPLE ONE.") for t in asked))
        self.assertIn("ends it at once, without a result", asked[2])
        p.panel.confirm = lambda text: asked.append(text) or True
        p.panel.unmount_button.click()
        p.panel.settle()
        self.assertEqual(Actions.done, ["unmount"])
        p = self.page("Surface", 1)                                 # another drive: no question
        p.panel.unmount_button.click()
        p.panel.settle()
        self.assertEqual((len(asked), Actions.done), (4, ["unmount", "unmount"]))

    def test_closing_says_that_the_test_goes_on_inside_the_drive(self):
        tab = self.begin()
        self.win.close()
        self.assertEqual(len(self.closing), 1)
        self.assertIn("self-test is running inside EXAMPLE ONE", self.closing[0])
        self.assertIn("goes on by itself", self.closing[0])
        self.assertNotIn(("--abort",), self.ran)                    # true to its word: the test is not ended
        self.assertFalse(tab.runner.running())


if __name__ == "__main__":
    unittest.main()
