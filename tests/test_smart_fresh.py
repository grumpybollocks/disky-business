# SPDX-License-Identifier: GPL-3.0-or-later
"""SMART tab: 'Read again' gives fresh values; 'Show all items' only where there is more; a drive still busy
after its last self-test is said in plain words.

Found 2026-11-29 on a real NVMe: after 'Read again' the tab showed 665.7 GB written while the drive itself said
739.6 GB. The tab only re-read udisks' copy, which udisks renews about every 10 minutes. GNOME Disks' Refresh
(gdu-ata-smart-dialog.c, refresh_do) asks udisks to read the drive first (SmartUpdate; polkit allows it for the
logged-in user without a password, for ATA and NVMe). The same NVMe refused a new self-test for ~17 s after
reporting the last one done (measured twice) and the tab showed udisks' raw words."""
import os
import subprocess
import unittest

from diskygui import smart
from disky import selftest
from tests.test_gui_smart import ATA, NAMES, NVME, answer, drive


class Refresh(unittest.TestCase):
    def test_refresh_asks_udisks_to_read_the_drive(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "{}", "")
        self.assertEqual(smart.refresh(drive("nvme"), run=run), "")
        self.assertEqual(calls[0][-4:], ["org.freedesktop.UDisks2.NVMe.Controller", "SmartUpdate", "a{sv}", "0"])
        self.assertIn("/org/freedesktop/UDisks2/drives/X", calls[0])
        calls.clear()
        smart.refresh(drive("ata"), run=run)
        self.assertIn("org.freedesktop.UDisks2.Drive.Ata", calls[0])

    def test_a_failed_refresh_is_said_and_nothing_breaks(self):
        msg = smart.refresh(drive("ata"), run=lambda c, **k: subprocess.CompletedProcess(c, 1, "", "Error: busy"))
        self.assertIn("busy", msg)
        self.assertEqual(smart.refresh(drive(""), run=lambda c, **k: self.fail("no call for a drive without SMART")), "")


class Plain(unittest.TestCase):
    def test_a_drive_still_finishing_its_last_self_test(self):
        words = selftest._plain("Call failed: There is already device self-test running")
        self.assertIn("still", words)
        self.assertNotIn("Call failed", words)


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen" or os.environ.get("DISPLAY"), "no screen")
class Tab(unittest.TestCase):
    def tab(self, kind):
        from PySide6.QtWidgets import QApplication
        from diskygui.smarttab import SmartTab
        from diskygui.theme import THEMES, DEFAULT_THEME
        QApplication.instance() or QApplication([])
        tab = SmartTab(THEMES[DEFAULT_THEME], drives=lambda: [drive(kind)])
        self.order = []
        data = ATA if kind == "ata" else NVME
        tab.read_smart = lambda d: (self.order.append("read"), smart.read(d, run=answer(data), names_of=lambda *a: NAMES))[1]
        tab.refresh_smart = lambda d: (self.order.append("refresh"), "")[1]
        tab.panel.read_smart = tab.read_smart
        tab.panel.drive_list.setCurrentRow(0)
        self.assertTrue(tab.panel.settle())
        return tab

    def test_read_again_reads_the_drive_first_but_picking_a_drive_does_not(self):
        tab = self.tab("nvme")
        self.assertNotIn("refresh", self.order, "just picking a drive must not wake it")
        self.order.clear()
        tab.again.click()
        self.assertTrue(tab.panel.settle())
        self.assertEqual(self.order, ["refresh", "read"])

    def test_show_all_items_only_when_there_are_more(self):
        nvme = self.tab("nvme")
        self.assertTrue(nvme.show_all.isHidden(), "every NVMe item is already shown")
        ata = self.tab("ata")
        self.assertFalse(ata.show_all.isHidden(), "the ATA drive has 2 more items")
