# SPDX-License-Identifier: GPL-3.0-or-later
"""The window: tabs on top, the Test tab, the tip line at the bottom.

Each tab is its own widget added in MainWindow.TABS; a tab appears only when its piece works.
"""
import os
import time

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
                               QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from disky import advice, tips

from . import drives as drives_mod
from .chrome import font as theme_font, stylesheet
from .drivepanel import LOOKING
from .mapmodel import BAD, CHANGED, OVERWRITTEN, MapModel
from .mapwidget import BlockMap, places
from .adminsession import AdminSession
from .maintenancetab import MaintenanceTab
from .defragtab import DefragTab
from .smarttab import SmartTab
from .speedtab import SpeedTab
from .surfacetab import SurfaceTab, time_left as time_text
from .tabbase import TabBase, VerdictCard
from .icons import dress
from .theme import DEFAULT_THEME, THEMES, default_theme

LEGEND = (("untouched", "Not touched"), ("written", "Written"), ("working", "Working now"), ("good", "Good"),
          ("changed", "Few bits changed"), ("bad", "Bad"), ("overwritten", "Wrong place"))
PHASES = {"write": "Writing", "verify": "Checking"}
RUNS = ("test", "verify")        # jobs that fill the map and can be stopped


def size_text(n):
    for unit, step in (("GiB", 1 << 30), ("MiB", 1 << 20)):
        if n >= step:
            return f"{n / step:.1f} {unit}"
    return f"{n} bytes"


START_TIP = "Fill the drive's free space with test files, then read all of it back"
OLD_FILES_TIP = ("Test files from an earlier test are still here. \"Check test files again\" reads them back; "
                 "\"Delete test files\" removes them. Then a new test can start.")


def has_test_files(folder):
    """True when Disky test files from an earlier test lie in this folder."""
    from disky import engine
    try:
        return bool(engine.test_files(folder))
    except OSError:
        return False


def test_plan(folder, statvfs=os.statvfs, files=None, system=None, memory=None):
    """What pressing Start will do in this folder, in one plain paragraph. Nothing is written to find out."""
    from disky import engine, safety
    try:
        exists = os.path.isdir(folder)
        there = (files or engine.test_files)(folder) if exists or files else []
        where = folder
        while not exists and where != os.path.dirname(where) and not os.path.isdir(where):
            where = os.path.dirname(where)          # our own folder is made on Start: its drive is its parent's
        vfs = statvfs(where)
    except OSError:
        return "Press \"Start test\" to test this drive."
    if there:
        n = len(there)
        return (f"This drive already holds {n} Disky test file{'s' if n != 1 else ''} from an earlier test. "
                "\"Check test files again\" reads them back and gives a verdict. \"Delete test files\" removes "
                "them. A new test can start once they are deleted.")
    free = vfs.f_bavail * vfs.f_frsize
    on_system = (system or safety.is_system_drive)(folder)
    in_memory = (memory or safety.in_memory)(folder)
    keep = safety.system_reserve(vfs.f_blocks * vfs.f_frsize) if on_system else 0
    amount = max(0, free - keep)
    if amount < (1 << 20):
        return "There is no free space here to test."
    text = (f"\"Start test\" fills the free space here ({drives_mod.size_text(amount)}) with test files, reads all "
            "of it back, and says whether the drive can be trusted. Your own files are not touched. The test "
            "files stay until you press \"Delete test files\".")
    if in_memory:
        text += (" This folder is in the computer's memory (a RAM disk), not on a drive, so the test checks memory "
                 f"only; {drives_mod.size_text(keep)} is left free so the memory does not fill up.")
    elif on_system:
        text += f" Your system runs from this drive, so {drives_mod.size_text(keep)} is left free."
    return text + " It takes from minutes to hours, depending on the drive."


class TestTab(TabBase):
    title = "Test"
    OWN_TEST_FOLDER = True
    NOTE = "Pick a drive above. The test fills the drive's free space, then reads it all back."

    def __init__(self, theme, runner=None, tip=None, drives=None, parent=None):
        super().__init__(theme, runner, tip, drives, parent)
        self.model = MapModel()
        self.map_of = ""                                # the folder the map was drawn for
        self.summary = None
        self.written = {}                               # folder -> bytes the last test there wrote
        self.verdict_state = None
        self.drive_list, self.health, self.refresh = self.panel.drive_list, self.panel.health, self.panel.refresh
        self.folder_box, self.choose = self.panel.folder_box, self.panel.choose

        self.map = BlockMap(self.model, theme)
        self.map.words = dict(LEGEND)                   # hover: "At 2.3 GiB – 2.4 GiB: bad 4, good 60"
        frame = self.framed(self.map)
        legend = self.legend(LEGEND)
        self.paint_legend(theme.states)

        self.status = QLabel("Pick a drive, then press Start test.")
        self.status.setWordWrap(True)                   # a long reason must never force the window wide
        self.status.setObjectName("status")
        self.verdict = VerdictCard()
        self.verdict_mark, self.verdict_title, self.verdict_detail = self.verdict.mark, self.verdict.title, \
            self.verdict.detail
        self.stack = QStackedWidget()
        self.plan = QLabel("")                          # what Start will do, in plain words, before it is pressed
        self.plan.setWordWrap(True)
        self.plan.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.stack.addWidget(self.status)
        self.stack.addWidget(self.verdict)
        self.stack.addWidget(self.plan)
        self.progress = self.progress_line()                  # a running test: bar, speed, time left
        self.stack.addWidget(self.progress)
        # At least 84 px, taller when the text needs it: a fixed 84 cut a three-line verdict off in the looks
        # with larger letters (seen on the picture sheet, 2026-12-05). A stack is as tall as its tallest page,
        # so it does not jump between pages.
        self.stack.setMinimumHeight(84)

        self.plan_of = test_plan                        # replaced in tests
        self.go = QPushButton("Start test")
        self.go.setObjectName("primary")                # the main action of the tab
        self.go.setToolTip(START_TIP)
        self.old_of = has_test_files                    # replaced in tests
        self.old_files = False
        self.go.clicked.connect(self.start_or_stop)
        self.remove = QPushButton("Delete test files")
        self.remove.setToolTip("Delete the test files Disky wrote here, after asking. Nothing else is deleted")
        self.remove.clicked.connect(self.remove_files)
        self.check = QPushButton("Check test files again")
        self.check.setToolTip("Read back test files from an earlier test, for example after plugging the drive "
                              "in again, and give a verdict")
        self.check.clicked.connect(self.check_existing)
        buttons = QVBoxLayout()
        self.save = QPushButton("Save report...")
        self.save.setToolTip("Save the result as a text file: the drive, the verdict, the numbers and every "
                             "damaged place. The serial number is not included")
        self.save.clicked.connect(self.save_test_report)
        buttons.addWidget(self.go)
        buttons.addWidget(self.check)
        buttons.addWidget(self.remove)
        buttons.addWidget(self.save)
        bottom = QHBoxLayout()
        bottom.addWidget(self.stack, 1)
        bottom.addLayout(buttons)

        caption = QLabel("Test map: every part of the drive is written, then read back")
        caption.setObjectName("caption")
        right = QVBoxLayout()
        right.addWidget(caption)
        right.addWidget(frame, 1)
        right.addLayout(legend)
        right.addLayout(bottom)
        self.assemble(right)
        self.update_buttons()

    def set_theme(self, theme):
        self.theme = theme
        self.map.set_look(theme)
        self.paint_legend(theme.states)
        if self.verdict_state:
            self.verdict.paint(theme.states[self.verdict_state], theme)

    # -- actions -------------------------------------------------------------------------------------------
    def on_folder(self, _folder, hint):
        if self.mode is None and hint != LOOKING and _folder != self.map_of:
            self.map_of = _folder                       # the map belongs to the drive it was drawn for
            self.model.reset()
            self.model.version += 1
            self.summary = None                         # and so does the result: no report of it for another drive
        if self.mode is None and _folder:
            self.plan.setText(LOOKING)                  # the drive may be slow: it answers off this thread
            self.stack.setCurrentWidget(self.plan)
            plan_of, old_of = self.plan_of, self.old_of
            self.plans = getattr(self, "plans", 0) + 1     # only the newest answer counts
            self.old_files = False
            self.panel.later(lambda: (plan_of(_folder), old_of(_folder)), self.plan_read, _folder, self.plans)
        elif self.mode is None and hint:
            self.stack.setCurrentWidget(self.status)
            self.status.setText(hint)
        self.update_buttons()

    def plan_read(self, folder, number, result):
        if self.mode is None and self.folder == folder and number == self.plans:
            text, old = result if isinstance(result, tuple) else (None, False)
            self.plan.setText(text if isinstance(text, str) else "Press \"Start test\" to test this drive.")
            self.old_files = bool(old)                  # test files from before: check or delete them first
            self.forget_written(folder)
            self.update_buttons()

    def update_buttons(self):
        busy = self.mode is not None
        self.go.setText("Stop test" if self.mode in RUNS else "Start test")
        # No new test over old test files: the plan under the map says to check or delete them first.
        self.go.setEnabled(bool(self.folder) and self.mode != "clean"
                           and not (self.mode is None and getattr(self, "old_files", False)))
        self.go.setToolTip(OLD_FILES_TIP if self.mode is None and getattr(self, "old_files", False) else START_TIP)
        self.remove.setEnabled(bool(self.folder) and not busy)
        self.check.setEnabled(bool(self.folder) and not busy)
        self.save.setEnabled(not busy and (self.summary or {}).get("event") == "summary")   # a verdict to save
        self.panel.set_busy(busy)

    def start_or_stop(self):
        if self.mode in RUNS:
            self.status.setText("Stopping...")
            self.progress.show_stopping()
            self.runner.stop()
        elif self.mode is None and self.folder:
            self._begin("test")

    def check_existing(self):
        if self.mode is None and self.folder:
            # How much the test wrote here, so a check after re-plugging notices a lost end of the data too.
            # shortcut: kept only while the window is open; a check after restarting the app cannot notice it.
            n = self.written.get(self.folder)
            self._begin("verify", *(("--expect-bytes", str(n)) if n else ()))

    def remove_files(self):
        if self.mode is None and self.folder and self.confirm(
                f"Delete the test files Disky Business wrote in\n{self.folder} ?\nNothing else is touched."):
            self._begin("clean", "--yes")

    def _begin(self, mode, *extra):
        self.summary, self.error, self.error_code = None, None, None
        self.speeds, self.began = {}, time.monotonic()  # average MiB/s per phase, as the engine last said it
        self.tested = (self.panel.current_drive(), self.folder)     # what a report of this run names
        self.phase = ""
        self.removed = 0
        self.stack.setCurrentWidget(self.status)
        self.status.setText("Deleting test files..." if mode == "clean" else "Starting...")
        if mode == "test" and os.path.basename(self.folder) == drives_mod.TEST_FOLDER:
            try:
                os.makedirs(self.folder, exist_ok=True)     # the app's own folder, on a drive with none to write to
            except OSError as e:
                self.status.setText(f"Could not make the test folder: {e.strerror}.")
                return
        self.set_busy(mode)
        self.runner.start(mode, self.folder, *extra)

    # -- from the engine -----------------------------------------------------------------------------------
    def on_event(self, ev):
        kind = ev.get("event")
        if self.mode in RUNS:
            self.model.apply(ev)
        if kind == "phase":
            self.phase = PHASES.get(ev.get("phase"), "Working")
            self.status.setText(self.phase + "...")
            if self.mode in RUNS:
                self.progress.show_progress(self.phase + "...", 0 if ev.get("total_bytes") else None)
                self.stack.setCurrentWidget(self.progress)
        elif kind == "progress" and self.mode in RUNS:
            if isinstance(ev.get("avg_mib_per_s"), (int, float)):
                self.speeds[ev.get("phase")] = ev["avg_mib_per_s"]
            parts = [self.phase or "Working"]
            if ev.get("total_bytes"):
                parts[0] += f" {min(100, 100 * ev['done_bytes'] // ev['total_bytes'])} %"
            parts.append(f"{ev.get('mib_per_s', 0):.0f} MiB/s")
            parts.append(time_text(ev.get("eta_s")))
            self.status.setText("     ".join(p for p in parts if p))
            total = ev.get("total_bytes")
            self.progress.show_progress(
                self.phase or "Working", 100 * ev["done_bytes"] / total if total else None,
                f"{ev.get('mib_per_s', 0):.0f} MiB/s", time_text(ev.get("eta_s")) or "")
            self.stack.setCurrentWidget(self.progress)
        elif kind == "warning":
            self.tip(ev.get("message", ""))
        elif kind == "error":
            self.error = ev.get("message") or "The engine reported an error."
            self.error_code = ev.get("code")
            if ev.get("code") == "existing_files":
                self.error = ("This drive already holds Disky test files. Press \"Check test files again\" to "
                              "read them back, or \"Delete test files\" first.")
        elif kind == "summary":
            self.summary = ev
        elif kind == "done" and self.mode == "clean":
            self.summary = ev

    def on_finished(self, code, crash):
        mode = self.mode
        # Red is for the drive. A refusal or an engine crash says nothing about the drive: grey (a known limit was
        # "a red Could not run reads like a bad drive"). Only the drive failing to answer stays red.
        if crash:
            self._verdict("untouched", "The test did not finish.", crash)
        elif self.error and getattr(self, "error_code", None) == "io_error":
            self._verdict("bad", "The drive stopped answering.", self.error + " Try another port and another "
                          "cable, then test again; if it happens again, the drive is failing.")
        elif self.error:
            self._verdict("untouched", "Could not run.", self.error)
        elif mode == "clean":
            self.stack.setCurrentWidget(self.status)
            kept = (self.summary or {}).get("kept_files") or 0
            text = "Test files deleted." if code == 0 else "Nothing was deleted."
            if code == 0 and not kept and os.path.basename(self.folder.rstrip("/")) == drives_mod.TEST_FOLDER:
                try:
                    os.rmdir(self.folder)       # the app's own folder (made on Start); only ever an empty one
                except OSError:
                    pass                        # something else is in it, or it is gone: leave it
            if kept:
                text += (f" {kept} file{'s' if kept > 1 else ''} with a test file's name kept: no test data inside, "
                         "so it may not be ours. Delete by hand if you are sure.")
            self.status.setText(text)
        else:
            s = self.summary or {}
            if mode == "test" and s.get("verdict") in ("good", "bad", "not_verified"):
                # every sector checked (unreadable ones too) plus what was missing: what the test wrote
                self.written[self.folder] = sum((s.get("sectors") or {}).values()) * 512 + int(s.get("missing_bytes") or 0)
            self._verdict(*self._judge(code))
        self.set_busy(None)
        folder, old_of = self.folder, self.old_of
        if folder:                                      # a test leaves its files, Delete takes them away:
            self.panel.later(lambda: old_of(folder), self.old_read, folder)     # look again, off this thread

    def old_read(self, folder, result):
        if self.folder == folder and self.mode is None:
            self.old_files = result is True
            self.forget_written(folder)
            self.update_buttons()

    def forget_written(self, folder):
        """No test files there now: what a test once wrote there no longer describes them. Kept, it would make a
        later check call files from another test (made outside the app) incomplete: a false "Drive is bad"."""
        if not self.old_files:
            self.written.pop(folder, None)

    def _judge(self, code):
        s = self.summary or {}
        verdict = s.get("verdict") or ("stopped" if code == 130 else None)
        read = size_text(s.get("bytes_read", 0))
        if verdict == "good":
            return "good", "Drive is good.", (f"{read} read back. Every block matched." if self.mode == "verify"
                                               else f"{read} written and read back. Every block matched.") + self._pace()
        if verdict == "bad":
            c = self.model.counts()
            n = c["bad"] + c["changed"] + c["overwritten"]
            first = s.get("first_bad_offset")
            title = "Drive is bad"
            if n:
                title += f": {n} block{'s' if n != 1 else ''}"
                if first is not None:
                    title += f", first at {size_text(first)}"
            detail = f"{read} read back."
            if s.get("missing_bytes"):
                detail += f" {size_text(s['missing_bytes'])} of test data is missing."
            return "bad", title + ".", detail + " Do not trust this drive with anything you like. " + advice.BAD_DRIVE
        if verdict == "not_verified":
            return "changed", "Not verified.", ("The data matched, but the computer answered from its own memory "
                                               "and not from the drive, so this proves nothing.")
        if verdict == "nothing_to_check":
            return "untouched", "Nothing to check.", "There are no test files in this folder."
        if verdict == "stopped":
            return "untouched", "Stopped.", "The test files are left in place."
        return "untouched", "The test did not finish.", f"The engine ended without a result (exit {code})."

    def save_test_report(self):
        s = self.summary or {}
        if self.mode is not None or s.get("event") != "summary":
            return None
        import datetime
        from disky import __version__
        d, folder = getattr(self, "tested", (None, self.folder))    # the drive tested, not the one picked now
        words, sectors = dict(LEGEND), s.get("sectors") or {}
        lines = ["Disky Business test report",
                 f"Disky Business {__version__}, saved {datetime.datetime.now():%Y-%m-%d %H:%M}"]
        if d is not None:
            lines.append(f"Drive: {d.model}, {d.kind_text()}, {drives_mod.size_text(d.size)}")
        lines += [f"Folder: {folder}", "", self.verdict_title.text(), self.verdict_detail.text(), "",
                  f"Read back: {size_text(s.get('bytes_read') or 0)}",
                  f"Missing: {size_text(s.get('missing_bytes') or 0)}"]
        if s.get("first_bad_offset") is not None:
            lines.append(f"First damage at: {size_text(s['first_bad_offset'])}")
        if s.get("read_from_drive_pct") is not None:
            lines.append(f"Read from the drive (not from memory): {s['read_from_drive_pct']} %")
        lines.append("Sectors of 512 bytes: " + ", ".join(f"{words[n].lower()} {sectors.get(n, 0):,}".replace(",", " ")
                                                         for n in ("good", "changed", "bad", "overwritten")))
        lines += ["", "Damaged places:"] + places(self.model, (CHANGED, OVERWRITTEN, BAD), words)
        return self.save_report(self.report_name("test", d.model if d else ""), "\n".join(lines) + "\n")

    def _pace(self):
        """" Writing 410 MiB/s, reading 520 MiB/s; 12 min in all." from the engine's own averages; "" when none
        came. A fake-capacity stick or a worn drive often shows itself by being slow."""
        speeds = getattr(self, "speeds", {})
        phases = (("verify", "reading"),) if self.mode == "verify" else (("write", "writing"), ("verify", "reading"))
        # a check wrote nothing; below 10 MiB/s one decimal, so a crawling drive never reads "0 MiB/s"
        parts = [f"{what} {speeds[phase]:.{1 if speeds[phase] < 10 else 0}f} MiB/s" for phase, what in phases
                 if speeds.get(phase) is not None]
        if not parts:
            return ""
        took = time.monotonic() - self.began
        took = f"{took / 3600:.1f} h" if took >= 3600 else f"{round(took / 60)} min" if took >= 90 else f"{int(took)} s"
        text = ", ".join(parts)
        return f" {text[0].upper()}{text[1:]}; {took} in all."

    def _verdict(self, state, title, detail):
        self.verdict_state = state
        self.verdict.say(self.theme.states[state], self.theme, title, detail)
        self.stack.setCurrentWidget(self.verdict)


def system_is_dark():
    """True when the desktop is set to a dark look (Qt 6.5 and later can tell)."""
    try:
        return QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except (AttributeError, RuntimeError):
        return False


TIP_SECONDS = 30            # how long one tip stays; long enough to read it and get the joke


ADMIN_TIP = ("The password was given once for this session. End it now; the next admin job asks again. It also "
             "ends when you close the app")
CLOSE_DRIVE = ("A drive is being mounted, unmounted or looked at right now. Closing the window now can leave that "
               "half done. Close anyway?")
CLOSE_REPAIR = ("A repair is running. Stopping it half way can leave the file system worse than before. Wait "
                "until it has finished. Close anyway?")


class MainWindow(QMainWindow):
    TABS = (TestTab, SpeedTab, SmartTab, SurfaceTab, DefragTab, MaintenanceTab)

    def __init__(self, theme=None, runner=None, drives=None, runners=None, admin=None):
        runners = dict(runners or {})
        if runner is not None:
            runners.setdefault("Test", runner)
        super().__init__()
        self.remember = theme is None           # a look passed in (tests) is neither loaded nor saved
        # A first start gets the modern look, light or dark as the system is; after that, the look last chosen.
        saved = QSettings("disky-business", "disky-business").value("look", default_theme(system_is_dark())) \
            if self.remember else None
        self.theme = theme or THEMES.get(saved, THEMES[DEFAULT_THEME])
        self.setWindowTitle("Disky Business")
        self._apply_font()
        self.setStyleSheet(stylesheet(self.theme))
        self.theme_button = QPushButton()
        self.theme_button.setObjectName("themebutton")
        self.theme_button.clicked.connect(self.next_theme)
        self.tip_line = QLabel()
        self.tip_line.setWordWrap(True)
        self.tip_line.setObjectName("tipline")
        self.tip_line.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.tabs = QTabWidget()
        self.pages = []
        # One admin session for the whole window: the password is asked once, not once per job.
        self.admin = admin or AdminSession(parent=self)
        self.admin.changed.connect(self.on_admin)
        self.admin_button = QPushButton("Admin session open: End")
        self.admin_button.setToolTip(ADMIN_TIP)
        self.admin_button.clicked.connect(self.end_admin)
        self.admin_button.hide()
        for cls in self.TABS:
            page = cls(self.theme, runner=runners.get(cls.title), tip=self.show_tip, drives=drives)
            page.runner.session = self.admin
            page.busy_changed.connect(self.on_busy)
            self.pages.append(page)
            self.tabs.addTab(page, cls.title)
        self.tabs.setCornerWidget(self.theme_button, Qt.TopRightCorner)
        self._tab = 0
        self.tabs.currentChanged.connect(self.on_tab)
        self._label_theme_button()
        body = QWidget()
        col = QVBoxLayout(body)
        col.addWidget(self.tabs, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.tip_line, 1)
        bottom.addWidget(self.admin_button)
        col.addLayout(bottom)
        self.setCentralWidget(body)
        self.resize(1180, 760)
        if self.remember:                       # open at the size the user left it
            size = QSettings("disky-business", "disky-business").value("size")
            if size is not None and hasattr(size, "isValid") and size.isValid():
                self.resize(size)
        dress(self, self.theme)
        self._tip_no = int.from_bytes(os.urandom(2), "big") % len(tips.TIPS)
        self._held = False
        self.confirm_close = self.ask_close             # replaced in tests
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.next_tip)
        self._timer.start(TIP_SECONDS * 1000)
        self.next_tip()

    def _apply_font(self):
        f = theme_font(self.theme)
        app = QApplication.instance()
        if app is not None:
            app.setFont(f)          # reaches every widget, also ones a style rule gives another size
        self.setFont(f)

    def on_tab(self, index):
        """The drive picked on one tab is the drive on the next. While a tab works the others can be looked at
        but are locked; such a tab takes the drive over when the work is done."""
        if any(p.working for p in self.pages):
            return
        if self.pages[index].mode is None:              # a tab with a background job keeps the drive it runs on
            self.pages[index].panel.adopt(self.pages[self._tab].panel)
        if self._held and index != self._tab:           # a message from the last tab means nothing on this one
            self._held = False
            self.next_tip()
        self._tab = index

    def keyPressEvent(self, event):
        """F5 reads the drive list again, Esc stops the job in hand (never a repair), Ctrl+Q closes (asking
        first if a job runs). Handled here, with no extra objects to keep alive."""
        key, ctrl = event.key(), bool(event.modifiers() & Qt.ControlModifier)
        if key == Qt.Key_F5:
            self.key_refresh()
        elif key == Qt.Key_Escape:
            self.key_stop()
        elif key == Qt.Key_Q and ctrl:
            self.close()
        else:
            super().keyPressEvent(event)

    def key_refresh(self):
        panel = self.pages[self.tabs.currentIndex()].panel
        if panel.refresh.isEnabled():
            panel.refresh_clicked()

    def key_stop(self):
        self.pages[self.tabs.currentIndex()].stop_job()

    def on_admin(self, is_open):
        self.admin_button.setVisible(is_open)

    def end_admin(self):
        if not any(p.working for p in self.pages):              # never under a running job
            self.admin.end()

    def on_busy(self, busy):
        """One job at a time: while a tab works, the others can be looked at and nothing more."""
        worker = next((p for p in self.pages if p.working), None)
        for page in self.pages:
            page.set_locked(worker.title if worker is not None and page is not worker else None)
        testing = {}
        for page in self.pages:
            d = page.background()
            if d is not None and d.device:
                testing[d.device] = (page.title, page.BACKGROUND_WORDS)
        for page in self.pages:
            page.panel.testing = testing
            page.set_testing({} if page.background() is not None else testing)
        working = worker is not None or self.admin.client is not None
        if not working and self.tabs.currentIndex() != self._tab:
            self.on_tab(self.tabs.currentIndex())       # the tab looked at meanwhile now takes the drive over
        self.admin_button.setEnabled(not working)       # it cannot end under a running job: say so, not nothing
        self.admin_button.setToolTip("A job is running: the admin session can be ended when it is done." if working
                                     else ADMIN_TIP)
        dress(self, self.theme)                         # Start became Stop, or the other way round

    def _label_theme_button(self):
        self.theme_button.setText("Look: " + self.theme.label)
        self.theme_button.setToolTip("Change the colours")

    def set_theme(self, theme):
        self.theme = theme
        self._apply_font()
        self.setStyleSheet(stylesheet(theme))
        for page in self.pages:
            page.set_theme(theme)
        self._label_theme_button()
        dress(self, theme)
        if self.remember:
            QSettings("disky-business", "disky-business").setValue("look", theme.name)

    def next_theme(self):
        names = list(THEMES)
        self.set_theme(THEMES[names[(names.index(self.theme.name) + 1) % len(names)]])

    def next_tip(self):
        if self._held:              # a warning stays for one turn before the tips carry on
            self._held = False
            return
        self._tip_no = (self._tip_no + 1) % len(tips.TIPS)
        self.tip_line.setText(tips.TIPS[self._tip_no])

    def show_tip(self, text):
        if text:
            self._held = True
            self.tip_line.setText(text)

    def ask_close(self, text):
        return QMessageBox.question(self, "Close Disky Business?", text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def closeEvent(self, event):
        busy = next((p for p in self.pages if p.working), None)
        behind = next((p for p in self.pages if p.background() is not None), None)
        if busy is None and behind is not None:
            if not self.confirm_close(f"A {behind.BACKGROUND_WORDS} is running inside {behind.background().model}. "
                                      "It goes on by itself after this window closes; its result is then in the "
                                      "drive's own record (SMART tab, Deep scan). Close?"):
                event.ignore()
                return
        if busy is not None:
            if busy.mode == "repair":
                text = CLOSE_REPAIR
            elif busy.mode is not None:
                text = f"The {busy.title} tab is still working ({busy.mode}). Closing the window stops it. Close anyway?"
            else:
                text = CLOSE_DRIVE
            if not self.confirm_close(text):
                event.ignore()
                return
        if self.remember and not self.isMaximized():
            QSettings("disky-business", "disky-business").setValue("size", self.size())
        for page in self.pages:
            page.shutdown()
        self.admin.end()                                # the helper's input closes: it ends with the window
        self._timer.stop()                              # no tips for a closed window (tests/test_timers.py)
        super().closeEvent(event)
