# SPDX-License-Identifier: GPL-3.0-or-later
"""A folder in the computer's memory (tmpfs, ramfs) is not a drive. Found 2026-11-29 on a laptop: `disky speed`
in /tmp (tmpfs) said "This drive runs your system" and printed 6164 MiB/s as the drive's write speed; `disky test`
there said "this drive runs your system" and ended with "Unplug the drive, plug it back in". The reserve stays
(filling a memory folder fills memory); only the words change."""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from disky import cli, safety
from tests.util import Folder, fs_type

MOUNTS = """\
30 1 0:27 /@ / rw shared:1 - btrfs /dev/sysdisk2 rw,subvol=/@
31 30 0:28 /@home /home rw shared:2 - btrfs /dev/sysdisk2 rw,subvol=/@home
32 30 0:29 / /tmp rw shared:5 - tmpfs tmpfs rw
33 30 0:30 / /mnt/ram rw shared:6 - ramfs none rw
41 30 8:17 / /mnt/data rw shared:4 - ext4 /dev/data1 rw
"""


def disky(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(args))
    return code, out.getvalue()


def memory_folder():
    """A writable folder on a real tmpfs (/dev/shm on Linux), or None."""
    for top in ("/dev/shm",):
        if os.path.isdir(top) and os.access(top, os.W_OK) and fs_type(top) == "tmpfs":
            return tempfile.mkdtemp(prefix="disky-mem-", dir=top)
    return None


class InMemory(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".mountinfo", delete=False)
        f.write(MOUNTS)
        f.close()
        self.info = f.name
        self.addCleanup(os.unlink, f.name)

    def test_memory_file_systems_are_recognised(self):
        self.assertTrue(safety.in_memory("/tmp/x", self.info))
        self.assertTrue(safety.in_memory("/mnt/ram", self.info))
        self.assertFalse(safety.in_memory("/home/someone", self.info))
        self.assertFalse(safety.in_memory("/mnt/data/x", self.info))
        self.assertFalse(safety.in_memory("/mnt/database", self.info))   # a name that only starts like one

    def test_reserve_kept_for_memory_folders(self):
        self.assertTrue(safety.is_system_drive("/tmp/x", self.info, home="/home/someone"))


class MemoryFolderWords(unittest.TestCase):
    """The command line, with the folder taken to be in memory (any machine) and on a real tmpfs (Linux)."""

    def run_json(self, *args):
        code, out = disky(*args, "--json")
        return code, [json.loads(line) for line in out.splitlines() if line.strip()]

    def test_speed_says_memory_not_drive(self):
        with Folder() as folder, mock.patch.object(safety, "in_memory", return_value=True):
            _code, events = self.run_json("speed", folder, "--size", "1M", "--seconds", "0.2")
        codes = [e.get("code") for e in events if e["event"] == "warning"]
        self.assertIn("memory_folder", codes)
        self.assertNotIn("system_drive", codes)
        msg = next(e["message"] for e in events if e.get("code") == "memory_folder")
        self.assertIn("memory", msg)
        self.assertIn("not a drive", msg)

    def test_test_says_memory_and_never_unplug(self):
        with Folder() as folder, mock.patch.object(safety, "in_memory", return_value=True), \
                mock.patch.object(safety, "is_system_drive", return_value=True):
            code, out = disky("test", folder, "--size", "1M")
        self.assertIn("memory", out)
        self.assertNotIn("runs your system", out)
        self.assertNotIn("Unplug", out)
        if code == 2:                                    # not verified: the data came from memory
            self.assertIn("NOT VERIFIED", out)

    def test_system_drive_words_unchanged(self):
        with Folder() as folder, mock.patch.object(safety, "in_memory", return_value=False), \
                mock.patch.object(safety, "is_system_drive", return_value=True):
            _code, events = self.run_json("speed", folder, "--size", "1M", "--seconds", "0.2")
        codes = [e.get("code") for e in events if e["event"] == "warning"]
        self.assertIn("system_drive", codes)
        self.assertNotIn("memory_folder", codes)

    def test_real_tmpfs(self):
        folder = memory_folder()
        if folder is None:
            self.skipTest("no writable tmpfs here")
        self.addCleanup(shutil.rmtree, folder)
        _code, events = self.run_json("speed", folder, "--size", "1M", "--seconds", "0.2")
        self.assertIn("memory_folder", [e.get("code") for e in events if e["event"] == "warning"])
        code, out = disky("test", folder, "--size", "1M")
        self.assertIn("memory", out)
        self.assertNotIn("Unplug", out)
        self.assertEqual(code, 2, out)                   # never "good": no drive was read


class PrinterWords(unittest.TestCase):
    def test_not_verified_after_memory_warning_never_says_unplug(self):
        summary = {"event": "summary", "verdict": "not_verified", "bytes_read": 1 << 20, "read_from_drive_pct": 0.0,
                   "sectors": {"good": 2048, "changed": 0, "bad": 0, "overwritten": 0}, "missing_bytes": 0}
        for memory, unplug in ((True, False), (False, True)):
            out = io.StringIO()
            p = cli.Printer(False, out=out, err=io.StringIO())
            if memory:
                p({"event": "warning", "code": "memory_folder", "message": cli.MEMORY_FOLDER + "."})
            p(summary)
            self.assertEqual("Unplug" in out.getvalue(), unplug, out.getvalue())
            self.assertIn("NOT VERIFIED", out.getvalue())


class WindowPlan(unittest.TestCase):
    def test_plan_names_memory_not_system(self):
        from diskygui.window import test_plan

        class Space:
            f_bavail, f_frsize, f_blocks = 100_000, 1 << 20, 400_000     # as in test_gui_window
        text = test_plan("/x", statvfs=lambda p: Space, files=lambda p: [], system=lambda p: True,
                         memory=lambda p: True)
        self.assertIn("memory", text)
        self.assertNotIn("Your system runs from this drive", text)
        self.assertIn("left free", text)                 # the reserve is still said
        plain = test_plan("/x", statvfs=lambda p: Space, files=lambda p: [], system=lambda p: True,
                          memory=lambda p: False)
        self.assertIn("Your system runs from this drive", plain)


if __name__ == "__main__":
    unittest.main()
