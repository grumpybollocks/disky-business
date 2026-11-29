# SPDX-License-Identifier: GPL-3.0-or-later
"""The USB link of a drive, read from sysfs, and the health-box line when it holds the drive back.

Found 2026-11-29: a USB 3 SSD ran at 35-50 MB/s because it sat in a USB 2 only port (usb3-port1: speed 480,
no USB 3 peer); in the laptop's other port it ran at 5000 Mbit/s (Check again: 390 MB/s). Disky said nothing.
The kernel tells it (Documentation/ABI/testing/sysfs-bus-usb): a USB device's `speed` in Mbit/s, and a port's
`peer`, the other half (USB 2 / USB 3) of the same connector. The fake trees below have the real one's shape."""
import os
import tempfile
import unittest

from diskygui import usblink
from diskygui.drives import Drive, Health


def fake_sys(speed, peer=None, usb=True):
    """A /sys with one drive 'sdz'. peer: None = the port has no other half, True = it has one."""
    root = tempfile.mkdtemp(prefix="disky-sys-")
    pci = os.path.join(root, "devices/pci0000:00/0000:00:14.0")
    if usb:
        dev = os.path.join(pci, "usb3/3-1")
        scsi = os.path.join(dev, "3-1:1.0/host1/target1:0:0/1:0:0:0")
        os.makedirs(scsi)
        for name, value in (("speed", f"{speed}\n"), ("busnum", "3\n")):
            with open(os.path.join(dev, name), "w") as f:
                f.write(value)
        port = os.path.join(pci, "usb3/3-0:1.0/usb3-port1")
        os.makedirs(port)
        if peer:
            other = os.path.join(pci, "usb4/4-0:1.0/usb4-port1")
            os.makedirs(other)
            os.symlink(other, os.path.join(port, "peer"))
        os.symlink(port, os.path.join(dev, "port"))
    else:
        scsi = os.path.join(pci, "nvme/nvme0")
        os.makedirs(scsi)
    os.makedirs(os.path.join(root, "block/sdz"))
    os.symlink(scsi, os.path.join(root, "block/sdz/device"))
    return root


class Link(unittest.TestCase):
    def test_usb2_only_port(self):
        root = fake_sys("480")
        self.assertEqual(usblink.link("sdz", root), (480.0, False))
        words = usblink.words(*usblink.link("sdz", root))
        self.assertIn("USB 2 speed (480 Mbit/s)", words)
        self.assertIn("USB 2 only", words)

    def test_usb3_port_at_usb2_speed(self):
        words = usblink.words(*usblink.link("sdz", fake_sys("480", peer=True)))
        self.assertIn("USB 2 speed", words)
        self.assertIn("cable", words)
        self.assertNotIn("USB 2 only", words)

    def test_usb3_speed_says_nothing(self):
        root = fake_sys("5000", peer=True)
        self.assertEqual(usblink.link("sdz", root), (5000.0, True))
        self.assertIsNone(usblink.words(5000.0, True))

    def test_usb1(self):
        self.assertIn("USB 1 speed (12 Mbit/s)", usblink.words(*usblink.link("sdz", fake_sys("12"))))

    def test_not_usb_or_unknown(self):
        self.assertIsNone(usblink.link("sdz", fake_sys("480", usb=False)))
        self.assertIsNone(usblink.link("nosuch", fake_sys("480")))
        self.assertIsNone(usblink.link("", fake_sys("480")))


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen" or os.environ.get("DISPLAY"), "no screen")
class HealthBox(unittest.TestCase):
    def test_the_health_box_says_it_for_a_usb_drive_only(self):
        from PySide6.QtWidgets import QApplication
        from diskygui.smarttab import SmartTab
        from diskygui.theme import THEMES, DEFAULT_THEME
        QApplication.instance() or QApplication([])
        usb = Drive("WD Elements SE SSD", 1000, "SSD", True, Health(), device="sdz")
        nvme = Drive("SKHynix", 1000, "NVMe", False, Health(), device="nvme0n1")
        tab = SmartTab(THEMES[DEFAULT_THEME], drives=lambda: [usb, nvme])
        tab.panel.usb_link = lambda device: (480.0, False) if device == "sdz" else self.fail("asked for a non-USB drive")
        tab.panel.read_smart = lambda d: ([], "")
        tab.panel.drive_list.setCurrentRow(0)
        tab.panel.settle()
        self.assertIn("USB 2 only", tab.panel.health.text())
        tab.panel.drive_list.setCurrentRow(1)
        tab.panel.settle()
        self.assertNotIn("USB", tab.panel.health.text())


if __name__ == "__main__":
    unittest.main()
