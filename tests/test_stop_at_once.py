# SPDX-License-Identifier: GPL-3.0-or-later
"""Stop pressed right after Start (a double-click on Start/Stop does it) ends the run cleanly.

Found 2026-11-29: 10 of 10 runs (Defrag, Speed) ended with "It did not finish. The engine stopped unexpectedly.".
The runner sent SIGINT at once, and an engine still starting up (Python not yet running disky/__main__.py, which
sets the handler) is killed by it: QProcess CrashExit, signal 2. Now the signal waits for the engine's "start"
event; before it the "stop" line on its input is enough (cli._run: "Stopped before it began", exit 130)."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QCoreApplication
    from diskygui.runner import EngineRunner
    HAVE_QT = True
except ImportError as missing:
    if "PySide6" not in str(missing):
        raise
    HAVE_QT = False

from tests.util import Folder


@unittest.skipUnless(HAVE_QT, "PySide6 not installed")
class StopAtOnce(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def run_and_stop(self, folder):
        import time
        r = EngineRunner()
        got = {}
        r.finished.connect(lambda code, crash: got.update(code=code, crash=crash))
        self.assertTrue(r.start("speed", folder, "--size", "1M", "--seconds", "0.1"))
        r.stop()                                         # same instant: the engine is still starting up
        end = time.monotonic() + 60
        while "code" not in got and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        return got

    def test_stop_right_after_start_is_a_clean_stop(self):
        with Folder() as folder:
            for _ in range(5):
                got = self.run_and_stop(folder)
                self.assertEqual(got.get("crash"), "", got)
                self.assertEqual(got.get("code"), 130, got)
                self.assertFalse(os.path.exists(os.path.join(folder, "disky-speed.tmp")))


if __name__ == "__main__":
    unittest.main()
