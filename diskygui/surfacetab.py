# SPDX-License-Identifier: GPL-3.0-or-later
"""The Surface tab: read a whole drive once, without writing, and show which blocks were slow or unreadable."""
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .adminsession import admin_wrap
from .drives import NTFS
from .mapmodel import BAD, CHANGED, GOOD, OVERWRITTEN, MapModel
from .mapwidget import BlockMap, places
from .tabbase import TabBase, VerdictCard
from .trimtab import size_text

ABOUT = ("A surface scan reads the whole drive once, from the first block to the last, and times every block. "
         "It writes nothing. Slow blocks are places the drive struggles to read; unreadable ones are damage.")
# The map's own rule (the worst block in a square wins) is what a surface map needs too, so the scan's words
# are laid over the map's states: slow and worse are never hidden by the fast blocks around them.
CODES = {"fast": GOOD, "slow": CHANGED, "very_slow": OVERWRITTEN, "unreadable": BAD}
LEGEND = (("untouched", "Not read yet"), ("working", "Reading now"), ("good", "Fast"), ("changed", "Slow"),
          ("overwritten", "Very slow"), ("bad", "Unreadable"))
IDLE = "Pick a drive, then press Start surface scan."
NTFS_WORDS = "This drive holds a Windows (NTFS) partition. This program leaves such drives alone."


def time_left(seconds):
    if seconds is None:
        return ""
    if seconds >= 3600:
        return f"{seconds / 3600:.1f} h left"
    return f"{round(seconds / 60)} min left" if seconds >= 90 else f"{int(seconds)} s left"


def verdict(result):
    """The result in plain words."""
    b = result.get("blocks") or {}
    fast, slow, very, bad = (int(b.get(k) or 0) for k in ("fast", "slow", "very_slow", "unreadable"))
    read = fast + slow + very + bad
    total = result.get("total_bytes") or 0
    head = ""
    if result.get("stopped"):
        done = min(100, 100 * read * (1 << 20) // total) if total else 0
        head = f"Stopped at {done} %. So far: "
    if not (slow or very or bad):
        return head + (f"all {read} blocks read in good time." if head else "Every block was read in good time.")
    parts = [f"{n} {word}" for n, word in ((bad, "unreadable"), (very, "very slow"), (slow, "slow")) if n]
    words = head + ", ".join(parts) + f" of {read} blocks. "
    if bad:
        return words + "Unreadable blocks are damage: copy your files off this drive now."
    if very:
        return words + "Very slow blocks are often the first sign of a failing drive: keep a backup and scan again."
    return words + "A few slow blocks are common (the drive was busy or waking up); many in one place deserve a second scan."


def headline(result):
    """(state colour key, title) for the result card: the worst thing found decides, as on the map."""
    b = result.get("blocks") or {}
    if b.get("unreadable"):
        return "bad", "Unreadable blocks found."
    if b.get("very_slow"):
        return "overwritten", "Very slow blocks found."         # this tab draws "overwritten" in its orange
    if b.get("slow"):
        return "changed", "Slow blocks found."
    if result.get("stopped"):
        return "untouched", "Stopped."                          # nothing found, but not all was read
    return "good", "Every block read in good time."


class SurfaceTab(TabBase):
    title = "Surface"
    NOTE = ""
    USES_FOLDER = False                 # it works on the drive itself

    def __init__(self, theme, runner=None, tip=None, drives=None, parent=None):
        super().__init__(theme, runner, tip, drives, parent)
        self.wrap = admin_wrap                          # the password prompt; replaced in tests
        self.result = None
        self.shown_for = None                           # the drive (its path) the map and the words belong to
        self.model = MapModel()
        self.map = BlockMap(self.model, theme)
        self.map.words = dict(LEGEND)                   # hover in this tab's words: fast, slow, unreadable
        about = QLabel(ABOUT)
        about.setObjectName("intro")
        about.setWordWrap(True)
        caption = QLabel("Surface map: every block of the drive, by how long it took to read")
        caption.setObjectName("heading")
        self.status = QLabel(IDLE)
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.progress = self.progress_line()
        self.go = QPushButton("Start surface scan")
        self.go.setObjectName("primary")
        self.go.clicked.connect(self.start_or_stop)
        bottom = QHBoxLayout()
        self.card = VerdictCard()                       # the result, shown as the Test tab shows its verdict
        self.card_on = False                            # True while the card holds this drive's result
        words = QVBoxLayout()
        words.addWidget(self.status)
        words.addWidget(self.card)
        words.addWidget(self.progress)
        self.save = QPushButton("Save report...")
        self.save.setToolTip("Save the result as a text file: the drive, the counts and every slow or unreadable "
                             "place. The serial number is not included")
        self.save.clicked.connect(self.save_surface_report)
        buttons = QVBoxLayout()
        buttons.addWidget(self.go)
        buttons.addWidget(self.save)
        bottom.addLayout(words, 1)
        bottom.addLayout(buttons)
        right = QVBoxLayout()
        right.addWidget(about)
        right.addWidget(caption)
        right.addWidget(self.framed(self.map), 1)
        right.addLayout(self.legend(LEGEND, per_row=3))
        right.addLayout(bottom)
        self.assemble(right)
        self.set_theme(theme)
        self.update_buttons()

    def set_theme(self, theme):
        self.theme = theme
        # "Very slow" is drawn in the slot of the Test map's "wrong place" (a blue or violet there): here it gets
        # the look's orange, between slow (yellow) and unreadable (red), so the colours rise with the trouble.
        self.colours = dict(theme.states, overwritten=theme.very_slow or theme.states["overwritten"])
        self.map.set_look(theme, None, {"overwritten": self.colours["overwritten"]})
        self.paint_legend(self.colours)
        if getattr(self, "card_on", False) and self.result:     # the card's colours are set once: set them again
            self.card.paint(self.colours[headline(self.result)[0]], theme)

    # -- what may be scanned ---------------------------------------------------------------------------------
    def refusal(self, d):
        """Why this drive cannot be scanned, or "" when it can."""
        if d is None:
            return IDLE
        if not d.device:
            return "This drive has no device name the scan could read."
        if any(v.fstype in NTFS for v in d.volumes):
            return NTFS_WORDS
        return ""

    def update_buttons(self):
        running = self.mode is not None
        d = self.panel.current_drive()
        self.go.setText("Stop scan" if running else "Start surface scan")
        self.go.setEnabled(running or not self.refusal(d))
        self.progress.setVisible(running)
        self.status.setVisible(not running and not self.card_on)
        self.card.setVisible(not running and self.card_on)
        self.save.setEnabled(not running and self.card_on)
        self.panel.set_busy(running)

    def on_folder(self, folder, hint):
        d = self.panel.current_drive()
        if self.mode is None and (d.path if d else None) != self.shown_for:
            self.shown_for = d.path if d else None      # another drive: the last drive's map says nothing here
            self.result, self.card_on = None, False
            self.model.reset()
            self.model.version += 1
            self.status.setText(self.refusal(d) or f"{d.model}, {size_text(d.size)}. Press Start surface scan.")
        self.update_buttons()

    # -- the job ---------------------------------------------------------------------------------------------
    def start_or_stop(self):
        if self.mode is not None:
            self.progress.show_stopping()
            self.runner.stop()
            return
        d = self.panel.current_drive()
        if self.refusal(d):
            return
        if self.confirm(f"Surface scan of {d.model}?\nIt reads the whole drive ({size_text(d.size)}) once and "
                        "writes nothing. A large or slow drive takes hours; it can be stopped at any time. "
                        + self.password_words()):
            self.error = self.result = None
            self.card_on = False
            self.shown_for = d.path
            self.model.reset()
            self.model.version += 1
            self.progress.show_progress("Starting...")
            self.set_busy("surface")
            if not self.runner.start("surface", d.device, wrap=self.wrap()):
                self.on_finished(1, self.ADMIN_BUSY)

    def save_surface_report(self):
        r = self.result
        if self.mode is not None or not r or not self.card_on:
            return None
        import datetime
        from disky import __version__
        d = self.panel.current_drive()
        b = r.get("blocks") or {}
        lines = ["Disky Business surface scan report",
                 f"Disky Business {__version__}, saved {datetime.datetime.now():%Y-%m-%d %H:%M}"]
        if d is not None:
            lines.append(f"Drive: {d.model}, {d.kind_text()}, {d.device}")
        lines += [f"Read: {size_text(r.get('read_bytes') or 0)} of {size_text(r.get('total_bytes') or 0)}", "",
                  self.card.title.text(), self.card.detail.text(), "",
                  "Blocks of 1 MiB: " + ", ".join(f"{word.lower()} {int(b.get(key) or 0):,}".replace(",", " ")
                                                  for key, word in
                                                  (("fast", "Fast"), ("slow", "Slow"), ("very_slow", "Very slow"),
                                                   ("unreadable", "Unreadable"))),
                  f"Slowest block that could be read: {r.get('slowest_ms', 0)} ms"]
        if r.get("first_unreadable_offset") is not None:
            lines.append(f"First unreadable block at: {size_text(r['first_unreadable_offset'])}")
        lines += ["", "Slow and unreadable places:"] + places(self.model, (CHANGED, OVERWRITTEN, BAD), dict(LEGEND))
        return self.save_report(self.report_name("surface", d.model if d else r.get("device", "")),
                                "\n".join(lines) + "\n")

    def on_event(self, ev):
        kind = ev.get("event")
        if kind == "surface_start":
            self.model.set_total_blocks(int(ev.get("blocks") or 0))
            self.model.cursor = 0
            self.model.version += 1
        elif kind == "surface_blocks":
            code = CODES.get(ev.get("state"))
            if code is not None:
                self.model.set_blocks(int(ev["first"]), int(ev["count"]), code)
        elif kind == "surface_progress":
            total = ev.get("total_bytes")
            self.progress.show_progress("Reading the drive", 100 * ev["done_bytes"] / total if total else None,
                                        f"{ev.get('mib_per_s', 0):.0f} MiB/s", time_left(ev.get("eta_s")))
        elif kind == "surface_result":
            self.result = ev
        elif kind == "error":
            self.error = ev.get("message") or "The engine reported an error."

    def on_finished(self, code, crash):
        self.model.cursor = None
        self.model.version += 1
        if crash:
            self.status.setText("It did not finish. " + crash)
        elif self.error:
            self.status.setText(self.error)
        elif code in (126, 127):
            self.status.setText("Not scanned: the admin password was not given.")
        elif self.result:
            self.status.setText(verdict(self.result))
            state, title = headline(self.result)
            self.card.say(self.colours[state], self.theme, title, verdict(self.result))
            self.card_on = True
        else:
            self.status.setText(f"Ended without a result (exit {code}).")
        self.set_busy(None)
