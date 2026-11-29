# SPDX-License-Identifier: GPL-3.0-or-later
"""The Defrag tab: scan how fragmented a drive's files are, and defragment one file where that is safe.

  btrfs, ext4, XFS   scan without a password; one file at a time can be defragmented with the system's tool
  exFAT              scan only, and it asks for the admin password (the drive's tables are read directly);
                     no defragmenter is offered because none can be trusted yet
  anything else      nothing is offered
"""
import os

from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from disky import frag, safety

from .drives import TEST_FOLDER, fs_name
from .mapmodel import BAD, GOOD, UNTOUCHED, WRITTEN, MapModel
from .mapwidget import BlockMap
from .adminsession import admin_wrap  # noqa: F401  (also imported from here by older code and tests)
from .tabbase import TabBase

LEGEND = (("free", "Free"), ("other", "Other data"), ("whole", "File in one piece"), ("fragmented", "File in pieces"))
AS_STATE = {"free": "untouched", "other": "written", "whole": "good", "fragmented": "bad"}
MAP_CODE = {"free": UNTOUCHED, "other": WRITTEN, "whole": GOOD, "fragmented": BAD}
CAPTION = "Drive layout: where the files lie (a scan only reads)"
NTFS_WHY = ("Windows (NTFS) drives are not scanned or defragmented here. Linux has no NTFS defragmenter that can "
            "be trusted, and Linux may change a damaged NTFS drive just by reading it. Windows defragments its "
            "own drives by itself (Optimise Drives).")
NO_TOOL = ("No defragmenter is offered for {fs}: none exists for Linux that can be trusted with your files.")


def size_text(n):
    for unit, step in (("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if n >= step:
            return f"{n / step:.1f} {unit}"
    return f"{n} bytes"


def share_text(part, whole):
    """A share in words a person reads right: never "0.0 %" for something that is there."""
    if not part:
        return "0 %"
    share = 100 * part / whole
    return "under 0.1 %" if share < 0.1 else f"{share:.1f} %"


class DefragTab(TabBase):
    title = "Defrag"
    NOTE = "Pick a drive above."

    def __init__(self, theme, runner=None, tip=None, drives=None, parent=None):
        super().__init__(theme, runner, tip, drives, parent)
        self.fs_type = frag.fs_type                 # replaced in tests
        self.device_of = safety.mount_source
        self.worst = []
        self.summary = self.result = None
        self.model = MapModel(layout=True)
        self.map = BlockMap(self.model, theme)
        self.map.setMinimumHeight(120)
        frame = self.framed(self.map)
        key = self.legend(LEGEND)

        self.files = QListWidget()
        self.files.setFixedHeight(170)
        self.files.itemSelectionChanged.connect(self.update_buttons)
        self.status = QLabel("Pick a drive, then press Scan.")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.scan_button = QPushButton("Scan")
        self.scan_button.setObjectName("primary")
        self.scan_button.clicked.connect(self.scan_or_stop)
        self.defrag_button = QPushButton("Defragment all")
        self.defrag_button.setToolTip("Work through every fragmented file with the system's own tool. Each file "
                                      "is checked afterwards to be unchanged")
        self.defrag_button.clicked.connect(self.defrag_or_stop)
        self.fragmented = 0                             # fragmented files the last scan found
        buttons = QVBoxLayout()
        buttons.addWidget(self.scan_button)
        buttons.addWidget(self.defrag_button)
        self.progress = self.progress_line()                  # shown while "Defragment all" works
        self.progress.hide()
        words = QVBoxLayout()
        words.addWidget(self.status)
        words.addWidget(self.progress)
        bottom = QHBoxLayout()
        bottom.addLayout(words, 1)
        bottom.addLayout(buttons)

        self.caption = caption = QLabel(CAPTION)
        caption.setObjectName("heading")
        caption.setObjectName("caption")
        caption.setWordWrap(True)
        right = QVBoxLayout()
        right.addWidget(caption)
        right.addWidget(frame, 1)
        right.addLayout(key)
        worst = QLabel("Most fragmented files")
        worst.setObjectName("heading")
        right.addWidget(worst)
        right.addWidget(self.files)
        right.addLayout(bottom)
        self.assemble(right)
        self.set_theme(theme)
        self.update_buttons()

    def set_theme(self, theme):
        self.theme = theme
        self.map.set_look(theme, theme.frag_style, {AS_STATE[k]: c for k, c in theme.frag.items()})
        self.paint_legend(theme.frag)

    def kind(self):
        return self.fs_type(self.folder) if self.folder else ""

    def on_folder(self, folder, hint):
        if self.mode is None:
            self.worst = []
            self.fragmented = 0                         # Defragment all waits for this drive's own scan
            self.files.clear()
            self.fragmented = 0                 # the last scan was of another place: nothing to defragment here yet
            self.caption.setText(CAPTION)
            self.model.reset()
            self.model.version += 1
            fs = self.kind()
            picked = self.panel.current_drive()
            windows = fs in frag.HANDS_OFF if folder else bool(
                picked and any(v.fstype in frag.HANDS_OFF for v in picked.volumes))
            if windows:
                self.status.setText(NTFS_WHY)
            elif not folder:
                self.status.setText(hint or "Pick a drive, then press Scan.")
            elif fs in frag.TOOLS:
                self.status.setText(f"{fs_name(fs)}: press Scan. Scanning only reads.")
            elif fs == "exfat":
                self.status.setText("exFAT: press Scan. It only reads, and asks for the admin password because "
                                    "the drive's tables are read directly. " + NO_TOOL.format(fs="exFAT"))
            else:
                self.status.setText(f"No fragmentation information for {fs_name(fs) if fs else 'this file system'} yet.")
        self.update_buttons()

    def _picked(self):
        """The file the user picked; -1 when none (keyboard focus alone picks nothing)."""
        rows = self.files.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def update_buttons(self):
        self.progress.setVisible(self.mode == "defrag")
        self.status.setVisible(self.mode != "defrag")
        fs = self.kind()
        busy = self.mode is not None
        self.scan_button.setText("Stop" if self.mode == "scan" else "Scan")
        self.scan_button.setEnabled(bool(self.folder) and (fs in frag.TOOLS or fs == "exfat") and self.mode != "defrag")
        self.defrag_button.setText("Stop" if self.mode == "defrag" else "Defragment all")
        self.defrag_button.setEnabled(self.mode == "defrag" or (not busy and fs in frag.TOOLS and self.fragmented > 0))
        self.panel.set_busy(busy)

    def files_folder(self):
        """The folder whose files are looked at. For the system drive the panel names the app's own test folder,
        which holds nothing of the user's: there the home folder around it is meant."""
        folder = self.folder
        if os.path.basename(folder) == TEST_FOLDER:
            return os.path.dirname(folder)
        return folder

    def scan_command(self):
        """(mode, target, wrapper) for the folder's file system, or None."""
        fs = self.kind()
        if fs in frag.TOOLS:
            return "fragfiles", self.files_folder(), ()
        if fs == "exfat":
            device = self.device_of(self.folder)
            if device:
                return "fragscan", device, tuple(admin_wrap())
        return None

    def scan_or_stop(self):
        if self.mode == "scan":
            self.status.setText("Stopping...")
            self.runner.stop()
            return
        cmd = self.scan_command()
        if self.mode is None and cmd:
            mode, target, wrap = cmd
            if wrap and not self.confirm(
                    f"Scan {target}?\nReading an exFAT drive directly needs admin rights. The scan only reads; "
                    "nothing on the drive is changed. " + self.password_words()):
                return
            self._begin("scan", "Scanning...")
            self.worst = []
            self.files.clear()
            self.fragmented = 0
            self.caption.setText(CAPTION)
            self.model.reset()
            self.model.version += 1
            self.runner.start(mode, target, wrap=wrap)

    def defrag_or_stop(self):
        if self.mode == "defrag":
            self.status.setText("Stopping after the file in hand...")
            self.progress.show_stopping("Stopping after the file in hand...")
            self.runner.stop()
            return
        if self.mode is not None or self.kind() not in frag.TOOLS or self.fragmented <= 0:
            return
        n = self.fragmented
        if self.confirm(f"Defragment all {n} fragmented file{'s' if n != 1 else ''} here with the system's own "
                        f"tool?\n{self.files_folder()}\n\nEach file's content is checked afterwards to be unchanged. "
                        "It can take long. Stop ends it after the file in hand."):
            self.result = None
            self.progress.show_progress("Defragmenting", None, "looking for the fragmented files", "")
            self._begin("defrag", "Defragmenting...")
            self.runner.start("defragall", self.files_folder())

    def _begin(self, mode, text):
        self.error = None
        self.status.setText(text)
        self.set_busy(mode)

    def _show_worst(self):
        self.files.clear()
        self.files.addItems([f"{w['pieces']} pieces    {size_text(w['bytes'])}    {w['path']}"
                             + ("    (shared with a snapshot or a copy: left alone)" if w.get("shared") else "")
                             + ("    (compressed: the system's tool cannot join it, left alone)" if w.get("compressed")
                                else "")
                             for w in self.worst])

    def on_event(self, ev):
        kind = ev.get("event")
        if kind in ("frag_files", "frag_summary"):
            self.worst = list(ev.get("worst", []))
            self._show_worst()
            files, bad = ev.get("files", 0), ev.get("fragmented_files", 0)
            common = int(ev.get("shared_files") or 0)
            packed = int(ev.get("compressed_files") or 0)
            self.fragmented = int(bad) - common - packed if kind == "frag_files" else 0     # exFAT: scan only
            pct = f" ({share_text(bad, files)})" if files else ""
            self.summary = (f"{bad} of {files} files are in more than one piece{pct}, holding "
                            f"{size_text(ev.get('fragmented_bytes', 0))} of {size_text(ev.get('file_bytes', 0))}.")
            if common:
                self.summary += (f" {common} of them ({size_text(ev.get('shared_bytes', 0))}) share their data with "
                                 "a snapshot or a copy: they are left alone, because defragmenting would store them "
                                 f"a second time. {self.fragmented} can be defragmented.")
            if packed:
                self.summary += (f" {packed} of them ({size_text(ev.get('compressed_bytes', 0))}) {'is' if packed == 1 else 'are'} compressed by "
                                 "btrfs: its defragmenter cannot join compressed pieces, so they are left alone. "
                                 f"{self.fragmented} can be defragmented.")
            if ev.get("skipped"):
                n, named = int(ev["skipped"]), list(ev.get("skipped_files") or [])
                self.summary += f" {n} could not be read"
                if named:
                    first = named[0]
                    self.summary += (f", e.g. {os.path.basename(str(first.get('path', '')).rstrip('/')) or '?'} "
                                     f"({first.get('why', 'no reason given')})")
                self.summary += "."
            elif not files:
                self.summary = "No files with data here to scan."
            if kind == "frag_summary":
                self.model.set_total_blocks(int(ev.get("clusters", 0)))
        elif kind == "frag_layout":
            self.model.set_total_blocks(int(ev.get("blocks", 0)))
            if ev.get("address") == "btrfs":
                self.caption.setText("Where the files lie, in btrfs's own address space, not the order on the disk "
                                     "(a scan only reads)")
            note = "" if ev.get("whole_drive", True) else (" The map shows only the files in this folder; the rest "
                                                            "of the drive shows as free.")
            if self.summary is not None:
                self.summary += note
        elif kind == "frag_blocks":
            code = MAP_CODE.get(ev.get("state"))
            if code is not None and code != UNTOUCHED:
                self.model.set_blocks(int(ev["first"]), int(ev["count"]), code)
                self.model.cursor = None
        elif kind == "defrag_progress":
            name = os.path.basename(str(ev.get("path", "")))
            self.status.setText(f"Defragmenting {ev.get('index')} of {ev.get('total')}: {name}")
            done, total = int(ev.get("index") or 0), int(ev.get("total") or 0)
            self.progress.show_progress("Defragmenting", 100 * done / total if total else None,
                                        f"file {done} of {total}", name)
            for w in self.worst:
                if w.get("path") == ev.get("path"):
                    w["pieces"] = ev.get("after", w["pieces"])
            self._show_worst()
        elif kind == "defragall_result":
            self.result = ev
        elif kind == "warning":
            self.tip(ev.get("message", ""))
        elif kind == "error":
            self.error = ev.get("message") or "The engine reported an error."

    def on_finished(self, code, crash):
        mode = self.mode
        self.model.cursor = None
        self.model.version += 1
        if crash:
            self.status.setText("It did not finish. " + crash)
        elif self.error:
            self.status.setText(self.error)
        elif code in (126, 127) and mode == "scan":
            self.status.setText("Not scanned: the admin password was not given.")
        elif mode == "defrag" and getattr(self, "result", None):
            r = self.result
            text = (f"Stopped after {r.get('done')} of {r.get('files')} files. " if r.get("stopped")
                    else f"Done: {r.get('done')} of {r.get('files')} files. ")
            text += (f"{r.get('pieces_before')} pieces before, {r.get('pieces_after')} after. "
                     "The content of every file was checked: unchanged.")
            other = int(r.get("skipped") or 0)
            if r.get("shared"):
                text += (f" {r['shared']} share their data with a snapshot or a copy and were left as they were "
                         "(defragmenting them would store them twice).")
            if r.get("compressed"):
                text += (f" {r['compressed']} compressed by btrfs were left as they were (its defragmenter cannot "
                         "join compressed pieces).")
            if other > 0:
                text += f" {other} could not be defragmented by the system's tool and were left as they were."
            self.status.setText(text + " Scan again to see the drive as it is now.")
            self.fragmented = 0 if not r.get("stopped") else self.fragmented
        elif code == 130:
            self.status.setText("Stopped.")
        elif mode == "scan" and getattr(self, "summary", None):
            self.status.setText(self.summary + ("" if self.kind() in frag.TOOLS else " " + NO_TOOL.format(fs=fs_name(self.kind()))))
        else:
            self.status.setText(f"Ended without a result (exit {code}).")
        self.summary = self.result = None
        self.set_busy(None)

