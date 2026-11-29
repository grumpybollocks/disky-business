# SPDX-License-Identifier: GPL-3.0-or-later
"""Timers stop when their window closes or their tab is hidden.

Found 2026-11-29: CI on Python 3.11 / PySide6 6.7 crashed now and then (Segmentation fault, last frame
diskygui/mapwidget.py refresh, 3 times that day). Closed windows are freed later by Python's garbage
collector, and their block maps kept refreshing every 33 ms meanwhile. When the collector ran inside such a
refresh, it freed the very window - and timer - that was running: a crash. Reproduced on demand (3 of 3) by
the child script below with the collector made to run on nearly every allocation. A closed or hidden map now
has no timer running, so nothing of a closed window runs while it is being freed (and a hidden tab's map no
longer wakes the computer 30 times a second)."""
import os
import subprocess
import sys
import textwrap
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
    from diskygui.mapmodel import MapModel
    from diskygui.mapwidget import BlockMap
    from diskygui.theme import THEMES
    from diskygui.window import MainWindow
    HAVE_QT = True
except ImportError as missing:
    if "PySide6" not in str(missing):
        raise
    HAVE_QT = False

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Closed windows left as garbage cycles, the collector forced to run almost on every allocation, events
# processed for 2 s. Before the fix: Segmentation fault on Python 3.11 + PySide6 6.7 (3 of 3 runs).
CHILD = textwrap.dedent("""
    import gc, os, sys, time
    sys.path.insert(0, sys.argv[1])
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
    from diskygui.mapmodel import MapModel
    from diskygui.mapwidget import BlockMap
    app = QApplication([])
    for i in range(40):
        win = QWidget()
        win.me = win                      # a cycle: only the garbage collector frees it
        QVBoxLayout(win).addWidget(BlockMap(MapModel()))
        win.resize(300, 200)
        win.show()
        app.processEvents()
        win.close()
        del win
    gc.set_threshold(1, 1, 1)
    end = time.monotonic() + 2
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.001)
    print("survived")
""")


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class Timers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_map_timer_runs_only_while_shown(self):
        win = QWidget()
        QVBoxLayout(win).addWidget(m := BlockMap(MapModel()))
        self.assertFalse(m._timer.isActive(), "not shown yet")
        win.show()
        self.app.processEvents()
        self.assertTrue(m._timer.isActive())
        win.close()
        self.app.processEvents()
        self.assertFalse(m._timer.isActive(), "closed window: its map must not keep refreshing")
        win.show()
        self.app.processEvents()
        self.assertTrue(m._timer.isActive(), "shown again: refreshing again")
        win.close()
        win.deleteLater()

    def test_window_close_stops_every_timer_and_hidden_tabs_sleep(self):
        win = MainWindow(theme=THEMES["w98"], drives=lambda: [])
        win.show()
        self.app.processEvents()
        maps = [w for w in win.findChildren(BlockMap)]
        self.assertGreaterEqual(len(maps), 3)                    # Test, Surface, Defrag
        shown = [m for m in maps if m.isVisible()]
        self.assertEqual(len(shown), 1, "only the open tab's map is visible")
        self.assertEqual([m._timer.isActive() for m in maps], [m.isVisible() for m in maps])
        self.assertTrue(win._timer.isActive())
        win.close()
        self.app.processEvents()
        self.assertEqual([m for m in maps if m._timer.isActive()], [])
        self.assertFalse(win._timer.isActive(), "the tip timer stops with the window")
        win.deleteLater()

    def test_a_map_shown_again_draws_what_changed_while_hidden(self):
        from diskygui import mapmodel
        win = QWidget()
        model = MapModel()
        QVBoxLayout(win).addWidget(m := BlockMap(model))
        win.resize(300, 200)
        win.show()
        self.app.processEvents()
        win.hide()
        model.set_total_blocks(100)
        model.set_blocks(0, 100, mapmodel.GOOD)
        self.assertNotEqual(m._seen, model.version, "hidden: not redrawn")
        win.show()
        self.app.processEvents()
        self.assertEqual(m._seen, model.version, "redrawn as soon as it is shown")
        win.close()
        win.deleteLater()

    def test_collector_inside_a_closed_windows_refresh_does_not_crash(self):
        r = subprocess.run([sys.executable, "-X", "faulthandler", "-c", CHILD, ROOT], capture_output=True,
                           text=True, timeout=120)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "survived"), r.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
