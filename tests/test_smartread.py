# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading SMART with smartctl: what may be run with admin rights, and what comes back."""
import json
import subprocess
import unittest

from disky import smartread

ATA = {"smartctl": {"exit_status": 0}, "model_name": "EXAMPLE", "smart_status": {"passed": True},
       "ata_smart_attributes": {"table": []}, "local_time": {"asctime": "x"}, "serial_number": "SECRET123"}


def tool(answer, seen):
    def run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps(answer), "")
    return run


class Rules(unittest.TestCase):
    def test_only_whole_drive_names_reach_the_admin_command(self):
        for bad in ("../etc/passwd", "sdb1; reboot", "sdb1", "-d sat", "", "loop0", "/dev/../sdb x"):
            with self.assertRaises(ValueError):
                smartread.device_path(bad)
        self.assertEqual([smartread.device_path(x) for x in ("sdb", "/dev/sdab", "nvme0n1", "mmcblk0")],
                         ["/dev/sdb", "/dev/sdab", "/dev/nvme0n1", "/dev/mmcblk0"])

    def test_reads_only_and_never_passes_the_serial_number_on(self):
        seen = []
        data = smartread.read("sdz", run=tool(ATA, seen), is_root=True, is_block=lambda p: True)
        self.assertEqual(seen, [["smartctl", "-j", "-H", "-A", "-i", "/dev/sdz"]])     # no option that writes
        self.assertEqual(sorted(data), ["ata_smart_attributes", "model_name", "smart_status"])

    def test_refusals(self):
        seen = []
        with self.assertRaises(PermissionError):
            smartread.read("sdz", run=tool(ATA, seen), is_root=False, is_block=lambda p: True)
        with self.assertRaises(ValueError):
            smartread.read("sdz", run=tool(ATA, seen), is_root=True, is_block=lambda p: False)
        self.assertEqual(seen, [])
        nothing = {"smartctl": {"messages": [{"string": "Unknown USB bridge [0x1234:0x5678]", "severity": "error"}]}}
        with self.assertRaises(ValueError) as e:
            smartread.read("sdz", run=tool(nothing, seen), is_root=True, is_block=lambda p: True)
        self.assertIn("Unknown USB bridge", str(e.exception))

    def test_falls_back_to_plain_scsi_when_the_usb_chip_blocks_ata(self):
        """Found 2026-12-18: a Seagate Expansion 1 TB (0bc2:2030) refuses every ATA type, answers -d scsi."""
        blocked = {"smartctl": {"messages": [{"string": "Read Device Identity failed", "severity": "error"}]}}
        scsi = {"model_name": "Seagate Expansion HDD", "smart_status": {"passed": True},
                "temperature": {"current": 0}, "serial_number": "SECRET123"}
        seen, answers = [], iter([blocked, scsi])
        def run(cmd, **kw):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, json.dumps(next(answers)), "")
        data = smartread.read("sdz", run=run, is_root=True, is_block=lambda p: True)
        self.assertEqual(seen[1], ["smartctl", "-j", "-d", "scsi", "-H", "-A", "-i", "/dev/sdz"])
        self.assertTrue(data["limited"])
        self.assertNotIn("serial_number", data)
        from diskygui import smart
        rows = {r.name: r.value for r in smart.smartctl_rows(data)}
        self.assertEqual(rows["The drive's own verdict"], "Passed")
        self.assertEqual(rows["Detailed values"], "Not given")
        self.assertNotIn("Temperature", rows)            # the chip's 0 °C is not a reading


class SaysWhereTheDriveSits(unittest.TestCase):
    """Found 2026-11-27: an internal NVMe drive was told it sat in 'a USB case'."""

    def tree(self):
        import os
        import tempfile
        root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, root)
        dev = os.path.join(root, "devices")
        for name, where in (("nvme0n1", "pci0000:00/0000:00:01.1/nvme/nvme0/nvme0n1"),
                            ("sdg", "pci0000:00/0000:00:08.1/usb4/4-2/4-2:1.0/host9/target9:0:0/9:0:0:0/block/sdg")):
            os.makedirs(os.path.join(dev, where))
            os.makedirs(os.path.join(root, "block"), exist_ok=True)
            os.symlink(os.path.join(dev, where), os.path.join(root, "block", name))
        return os.path.join(root, "block")

    def test_usb_or_internal_from_the_device_tree(self):
        sys_block = self.tree()
        self.assertTrue(smartread.on_usb("sdg", sys_block))
        self.assertFalse(smartread.on_usb("nvme0n1", sys_block))
        self.assertFalse(smartread.on_usb("sdz", sys_block))        # not there: not called USB

    def test_the_words_fit_the_drive(self):
        self.assertIn("internal drive", smartread.needs_admin_words("nvme0n1", usb=False))
        self.assertNotIn("USB", smartread.needs_admin_words("nvme0n1", usb=False))
        self.assertIn("USB case", smartread.needs_admin_words("sdg", usb=True))
        with self.assertRaises(PermissionError) as e:
            smartread.read("nvme0n1", is_root=False, usb=False, is_block=lambda p: True)
        self.assertIn("internal drive", str(e.exception))


if __name__ == "__main__":
    unittest.main()


class KernelLog(unittest.TestCase):
    """Found 2026-12-18: a USB drive dropped out mid-write; only the kernel log said so."""
    LOG = ("device offline error, dev sde, sector 0 op 0x1:(WRITE) flags 0x800\n"
           "ntfs3(sde2): failed to read volume at offset 0x1d1bf85000\n"
           "sd 7:0:0:0: [sde] Attached SCSI disk\n"
           "I/O error, dev sdef, sector 8\n"
           "blk_update_request: I/O error, dev nvme0n1p2, sector 1\n")

    def test_counts_only_trouble_on_this_drive_and_its_partitions(self):
        from disky import kernlog
        self.assertEqual(kernlog.parse(self.LOG, "sde"), {"errors": 2, "dropouts": 1})
        self.assertEqual(kernlog.parse(self.LOG, "nvme0n1"), {"errors": 1, "dropouts": 0})
        self.assertEqual(kernlog.parse(self.LOG, "sdb"), {"errors": 0, "dropouts": 0})
        self.assertIsNone(kernlog.read("../x"))                   # never a made-up name

    def test_rows(self):
        from diskygui import smart
        self.assertEqual(smart.kernel_rows(None), [])
        bad = smart.kernel_rows({"errors": 2, "dropouts": 1})[0]
        self.assertTrue(bad.bad)
        self.assertEqual(bad.value, "2 errors, 1 drop-out")
        self.assertFalse(smart.kernel_rows({"errors": 0, "dropouts": 0})[0].bad)


class DeepScanFallback(unittest.TestCase):
    def test_deep_scan_falls_back_to_plain_scsi(self):
        from disky import smartdeep
        answers = iter([{"smartctl": {}}, {"model_name": "Seagate Expansion HDD", "smart_status": {"passed": True}}])
        seen = []
        def run(cmd, **kw):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, json.dumps(next(answers)), "")
        data = smartdeep.read("sdz", run=run, is_root=True, is_block=lambda p: True)
        self.assertEqual(seen[1][2:5], ["-d", "scsi", "-x"])
        self.assertEqual(data["model_name"], "Seagate Expansion HDD")
