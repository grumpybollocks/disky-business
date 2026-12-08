# SPDX-License-Identifier: GPL-3.0-or-later
"""What every tab has: the drive panel on the left, an engine runner, a busy signal, a theme.

A new tab subclasses TabBase, sets `title` and `NOTE`, builds its right-hand side, and
fills in the hooks at the bottom. Put the class in window.MainWindow.TABS and it appears.
"""
import os

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QVBoxLayout, QWidget)

from .drivepanel import DrivePanel, _QuietLabel
from .drives import TEST_FOLDER
from .runner import EngineRunner


class ProgressLine(QWidget):
    """A running job, shown properly: what it is doing and how far, a bar, and two facts under it (for
    example the speed and the time left)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.title = QLabel("")
        self.title.setObjectName("status")
        self.percent = QLabel("")
        self.percent.setObjectName("status")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(12)
        self.left, self.right = QLabel(""), QLabel("")
        self.left.setObjectName("progressnote")
        self.right.setObjectName("progressnote")
        top, under = QHBoxLayout(), QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.percent)
        under.addWidget(self.left, 1)
        under.addWidget(self.right)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        col.addLayout(top)
        col.addWidget(self.bar)
        col.addLayout(under)
        col.addStretch(1)

    stopping = ""                       # while set, the title says so (Stop was pressed; the job ends soon)

    def show_stopping(self, words="Stopping..."):
        self.stopping = words
        self.title.setText(words)

    def show_progress(self, title, percent=None, left="", right=""):
        """percent None: how far is not known yet (the bar runs to and fro)."""
        self.title.setText(self.stopping or title)
        if percent is None:
            self.bar.setRange(0, 0)
            self.percent.setText("")
        else:
            value = max(0, min(100, int(percent)))
            self.bar.setRange(0, 100)
            self.bar.setValue(value)
            self.percent.setText(f"{value} %")
        self.left.setText(left)
        self.right.setText(right)


class VerdictCard(QFrame):
    """A result, shown the same way on every tab that judges something: a colour mark, a title and a line under it.

    The mark has a thin edge in the card's text colour: some state colours are faint on purpose (grey for "not
    judged", a light green), and the edge keeps the mark visible in every look (WCAG 2.1, 3:1 for graphics)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("verdict")
        self.mark = QLabel()
        self.mark.setFixedSize(34, 34)
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setObjectName("verdict_title")
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        words = QVBoxLayout()
        words.addWidget(self.title)
        words.addWidget(self.detail)
        row = QHBoxLayout(self)
        row.addWidget(self.mark)
        row.addLayout(words, 1)

    def paint(self, colour, theme):
        self.mark.setStyleSheet(f"background: {colour}; border: 1px solid {theme.field_text};")

    def say(self, colour, theme, title, detail):
        self.paint(colour, theme)
        self.title.setText(title)
        self.detail.setText(detail)


class TabBase(QWidget):
    title = ""
    ADMIN_BUSY = "The admin rights are in use by another job just now; try again when it has ended."
    NOTE = ""                           # the hint under the folder box
    FOLDER_HEADING = "Works in"         # above the line that shows where on the drive the work is done
    USES_FOLDER = True                  # False: the tab works on the drive itself; no folder is shown
    BACKGROUND = ()                     # jobs that go on by themselves: the other tabs stay free meanwhile
    BACKGROUND_WORDS = "job"            # what such a job is called in a sentence
    LOCK_FREE = ()                      # names of buttons that stay usable while another tab works
    busy_changed = Signal(bool)

    def __init__(self, theme, runner=None, tip=None, drives=None, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.tip = tip or (lambda text: None)           # shows a line in the window's tip bar
        self.runner = runner or EngineRunner(parent=self)
        self.runner.event.connect(self._safe_event)
        self.runner.finished.connect(self._safe_finished)
        self.problems_seen = []
        self.runner.problem.connect(self.problems_seen.append)
        self.mode = None                                # None when idle, else the name of the job
        self.continuing = False                         # set by a tab whose job goes on with another engine run
        self.error = None
        self.swatches = []                              # (label widget, colour key) of the legend
        # The tab's progress bars, made with progress_line(). Kept in a list on purpose: walking Qt's children
        # from Python (findChildren) made the tests crash at clean-up (2026-11-27).
        self.progress_lines = []
        self.confirm = lambda text: QMessageBox.question(self, "Disky Business", text) == QMessageBox.Yes
        self.panel = DrivePanel(drives, self.NOTE, self.FOLDER_HEADING, uses_folder=self.USES_FOLDER)
        self.panel.changed.connect(self._show_working_folder)
        self.panel.changed.connect(self.on_folder)
        self.panel.working_changed.connect(self.working_changed)
        self.verifying = False                          # a drive is being read again before a job starts
        self.locked_by = None                           # the title of the tab that works, while another one does
        self.lock_note = _QuietLabel("")
        self.lock_note.setObjectName("locknote")
        self.lock_note.setWordWrap(True)
        self.background_drive = None                    # the drive a background job of this tab runs on
        self.testing = {}                               # drives under another tab's background job, by device
        self.panel.changed.connect(self.drive_changed)

    def __init_subclass__(cls, **kw):
        """Whatever a tab's own update_buttons decides, the lock has the last word: a tab cannot forget it."""
        super().__init_subclass__(**kw)
        own = cls.__dict__.get("update_buttons")
        if own is not None:
            def update_buttons(self, _own=own):
                _own(self)
                self.apply_lock()
            cls.update_buttons = update_buttons

    def set_locked(self, title):
        """Another tab works (its title) or none does (None). A locked tab can be looked at, nothing more: one
        job at a time."""
        if title != self.locked_by:
            self.locked_by = title
            self.update_buttons()

    def background(self):
        """The drive this tab's background job runs on, or None when it has none."""
        return self.background_drive if self.mode in self.BACKGROUND else None

    def set_testing(self, testing):
        """Drives under a background job of another tab: {device: (that tab's title, what runs)}. Nothing may be
        started on such a drive from this tab."""
        if testing != self.testing:
            self.testing = dict(testing)
            self.update_buttons()

    def guarded_by(self):
        """(tab title, what runs) when the drive picked here is under another tab's background job."""
        d = self.panel.current_drive()
        return self.testing.get(d.device) if d is not None and d.device else None

    def drive_changed(self, *_):
        self.apply_lock()                               # another drive was picked: it may be free, or not

    def apply_lock(self):
        """While another tab works: every button of this tab and its whole drive panel are off. While the drive
        picked here is under a background job (a self-test): every button is off, the drive list stays usable.
        Every button, not a list of them, so a button added later is covered without anyone thinking of it."""
        self.panel.setEnabled(self.locked_by is None)
        guard = self.guarded_by()
        if self.locked_by is not None:
            self.lock_note.setText(f"The {self.locked_by} tab is working. This tab can be used again when it is done.")
        elif guard is not None:
            self.lock_note.setText(f"A {guard[1]} is running on this drive (see the {guard[0]} tab). Other work on "
                                   "it would slow that down or could make the drive give it up, so nothing can be "
                                   f"started on this drive here. Pick another drive, or stop it on the {guard[0]} tab.")
        else:
            self.lock_note.setText("")
        if self.locked_by is not None or guard is not None:
            for name, widget in list(vars(self).items()):
                if isinstance(widget, QPushButton) and name not in self.LOCK_FREE:
                    widget.setEnabled(False)
        elif self._guard_shown:
            self._guard_shown = False
            self.update_buttons()                       # the drive picked now is free: the buttons come back
            return
        self._guard_shown = guard is not None

    _guard_shown = False

    # -- helpers for building the right-hand side ------------------------------------------------------------
    def progress_line(self):
        """A new progress bar for this tab; Stop notes on it are cleared when the job ends."""
        line = ProgressLine()
        self.progress_lines.append(line)
        return line

    def framed(self, widget):
        """The sunken frame around a map or a graph."""
        frame = QFrame()
        frame.setObjectName("mapframe")
        box = QVBoxLayout(frame)
        box.setContentsMargins(2, 2, 2, 2)
        box.addWidget(widget)
        return frame

    def legend(self, pairs, per_row=4):
        """Colour squares with labels, `per_row` to a line so a long legend does not force the window wide;
        pairs = (colour key, label). Colours are set in set_theme."""
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(3)
        for i, (key, label) in enumerate(pairs):
            sw = QLabel()
            sw.setFixedSize(13, 13)
            self.swatches.append((sw, key))
            grid.addWidget(sw, i // per_row, 3 * (i % per_row))
            grid.addWidget(QLabel(label), i // per_row, 3 * (i % per_row) + 1)
            grid.setColumnMinimumWidth(3 * (i % per_row) + 2, 10)
        grid.setColumnStretch(3 * per_row, 1)
        return grid

    def paint_legend(self, colours):
        for sw, key in self.swatches:
            sw.setStyleSheet(f"background: {colours[key]};")

    def assemble(self, right):
        col = QVBoxLayout(self)
        col.addWidget(self.lock_note)
        row = QHBoxLayout()
        row.addWidget(self.panel)
        row.addLayout(right, 1)
        col.addLayout(row, 1)

    # -- shared behaviour ------------------------------------------------------------------------------------
    OWN_TEST_FOLDER = False     # True for the Test tab only: it writes into the app's own folder in the home folder

    def _show_working_folder(self, folder, _hint):
        """The "Works in" box shows the folder this tab really works in (see `folder`)."""
        if folder and self.folder != folder:
            self.panel.folder_box.setText(self.folder)

    @property
    def folder(self):
        """The folder this tab works in. On the system drive the panel names the Test tab's own folder in the
        home folder, which exists only once a test made it: the other tabs work in the home folder itself
        (Defrag scans it, Speed puts its temporary file there and removes it). Found 2026-11-27: Defrag on the
        system drive said "Not a folder"."""
        f = self.panel.folder
        if f and not self.OWN_TEST_FOLDER and os.path.basename(f.rstrip("/")) == TEST_FOLDER:
            return os.path.dirname(f.rstrip("/"))
        return f

    @property
    def drives(self):
        return self.panel.drives

    def _safe_event(self, ev):
        try:
            self.on_event(ev)
        except Exception as e:          # a malformed event must not break the tab
            self.problems_seen.append(f"{ev.get('event')}: could not be shown ({e.__class__.__name__})")

    def _safe_finished(self, code, crash):
        """The tab is always freed at the end, even when showing the result fails."""
        try:
            self.on_finished(code, crash)
        except Exception as e:
            self.problems_seen.append(f"end: could not be shown ({e.__class__.__name__})")
            self.error = "The result could not be shown."
            for name in ("status", "maint_status", "test_status", "detail"):
                label = getattr(self, name, None)       # say so where this tab shows its results
                if label is not None:
                    label.setText(self.error)
                    break
        finally:
            if self.mode is not None and not self.continuing:
                self.set_busy(None)
            self.continuing = False

    def save_report(self, name, text):
        """Ask where (the home folder suggested), write the report, say so in the tip line. The saved path, or None
        when cancelled or it could not be written."""
        path = self.ask_path(os.path.join(os.path.expanduser("~"), name))
        if not path:
            return None
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            self.tip(f"The report was not saved: {e.strerror}.")
            return None
        self.tip(f"Report saved to {path}")
        return path

    def ask_path(self, suggested):                      # replaced in tests
        from PySide6.QtWidgets import QFileDialog
        return QFileDialog.getSaveFileName(self, "Save the report", suggested, "Text (*.txt)")[0]

    @staticmethod
    def report_name(kind, what):
        """'disky-test-PORTABLE-SSD-250-2026-12-05-1840.txt': the drive's model, safe for any file system."""
        import datetime
        import re
        safe = re.sub(r"[^A-Za-z0-9._]+", "-", what or "folder").strip("-")[:40] or "drive"
        return f"disky-{kind}-{safe}-{datetime.datetime.now():%Y-%m-%d-%H%M}.txt"

    def password_words(self):
        """What a question says about the password: asked once per session, or not at all any more."""
        s = self.runner.session
        if s is not None and s.is_open():
            return "The admin session is open, so no password is asked."
        return "The system will ask for the admin password, once for this session."

    def set_folder(self, path):
        self.panel.set_folder(path)

    @property
    def working(self):
        """True while anything is under way that another job must not cross: a job, a drive being mounted or
        unmounted, or the re-read of a drive before a job. The window locks the other tabs on this."""
        return (self.mode is not None and self.mode not in self.BACKGROUND) or self.panel.acting or self.verifying

    def working_changed(self):
        self.update_buttons()
        self.busy_changed.emit(self.working)

    def set_busy(self, mode):
        """Enter a job (a name) or leave it (None). Tells the window, which locks the other tabs."""
        was = self.mode
        if mode is not None and mode not in self.BACKGROUND:
            if self.locked_by is not None:
                raise RuntimeError(f"a job on this tab while the {self.locked_by} tab works")    # never two jobs
            if was is None and self.guarded_by() is not None:
                raise RuntimeError("a job on a drive that is under a background job")
        self.mode = mode
        if mode is None:
            for line in self.progress_lines:
                line.stopping = ""      # the job is over; the next one starts clean
        self.update_buttons()
        if (was is None) != (mode is None) or was in self.BACKGROUND or mode in self.BACKGROUND:
            self.busy_changed.emit(self.working)

    NO_STOP = ()                        # jobs that must run to their end (a repair)

    def stop_job(self):
        """Stop the job in hand, if it may be stopped (the Esc key)."""
        if self.mode is not None and self.mode not in self.NO_STOP and self.runner.running():
            self.runner.stop()

    def shutdown(self):
        try:
            if self.runner.running():
                self.runner.stop()
                if self.runner._proc is not None and not self.runner._proc.waitForFinished(3000):
                    self.runner.kill()
        except Exception:
            pass                        # closing must go on for every tab

    # -- hooks a tab fills in --------------------------------------------------------------------------------
    def set_theme(self, theme):
        self.theme = theme

    def update_buttons(self):
        self.panel.set_busy(self.mode is not None)
        self.apply_lock()

    def on_folder(self, folder, hint):
        self.update_buttons()

    def on_event(self, ev):
        pass

    def on_finished(self, code, crash):
        self.set_busy(None)
