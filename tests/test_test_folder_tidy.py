# SPDX-License-Identifier: GPL-3.0-or-later
"""'Delete test files' also removes the app's own empty "Disky Business test files" folder, which the window
made in the home folder when the test started. Found 2026-11-29: after deleting the files, the empty folder
stayed in the home folder. A folder the user chose is never removed, and a folder with anything left in it
stays (os.rmdir only removes an empty folder)."""
import os
import sys
import tempfile
import time
import unittest

from tests.test_gui_window import FAKE, HAVE_QT


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class TidyTestFolder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, done, seconds=5.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not done():
            self.app.processEvents()
            time.sleep(0.01)

    def delete_in(self, folder):
        from diskygui.runner import EngineRunner
        from diskygui.theme import THEMES
        from diskygui.window import MainWindow
        self.win = MainWindow(theme=THEMES["w98"], runner=EngineRunner([sys.executable, FAKE, "good"]), drives=lambda: [])
        self.addCleanup(self.win.close)
        tab = self.win.pages[0]
        tab.set_folder(folder)
        tab.confirm = lambda text: True
        tab.remove.click()
        self.wait(lambda: tab.mode is None)
        return tab

    def test_the_apps_own_empty_folder_goes(self):
        from diskygui.drives import TEST_FOLDER
        with tempfile.TemporaryDirectory() as home:
            own = os.path.join(home, TEST_FOLDER)
            os.mkdir(own)
            tab = self.delete_in(own)
            self.assertEqual(tab.status.text(), "Test files deleted.")
            self.assertFalse(os.path.exists(own))

    def test_a_folder_the_user_chose_stays(self):
        with tempfile.TemporaryDirectory() as home:
            mine = os.path.join(home, "my tests")
            os.mkdir(mine)
            self.delete_in(mine)
            self.assertTrue(os.path.isdir(mine))

    def test_the_apps_folder_with_something_else_in_it_stays(self):
        from diskygui.drives import TEST_FOLDER
        with tempfile.TemporaryDirectory() as home:
            own = os.path.join(home, TEST_FOLDER)
            os.mkdir(own)
            with open(os.path.join(own, "notes.txt"), "w") as f:
                f.write("mine")
            self.delete_in(own)
            self.assertTrue(os.path.isfile(os.path.join(own, "notes.txt")))


if __name__ == "__main__":
    unittest.main()
