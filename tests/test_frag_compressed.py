# SPDX-License-Identifier: GPL-3.0-or-later
"""btrfs files whose every piece is compressed are listed, explained, and never handed to the system's tool.

Found 2026-11-29 on a real btrfs (compress=zstd:1): a 13 MB compressible file lay in 101 scattered compressed
pieces; 'Defragment all' gave it to `btrfs filesystem defragment` and it stayed 101 (plain), 100 (-czstd). The
kernel says why (fs/btrfs/defrag.c, defrag_collect_targets): "Skip extents already at its max capacity, this is
mostly for compressed extents, which max cap is only 128K" (BTRFS_MAX_COMPRESSED). So like shared files, they
are listed and left alone. A file with some uncompressed pieces is still offered: those parts can be joined."""
import io
import os
import unittest
from unittest import mock

from disky import cli, contract, frag
from tests.util import Folder

E, C = 0, frag.ENCODED
FAKE = {     # three pieces each, far apart on the drive
    "packed.bin": [(0, 1 << 30, 131072, C), (131072, 2 << 30, 131072, C), (262144, 3 << 30, 4096, C | 1)],
    "plain.bin": [(0, 4 << 30, 4096, E), (4096, 5 << 30, 4096, E), (8192, 6 << 30, 4096, E | 1)],
    "mixed.bin": [(0, 7 << 30, 131072, C), (131072, 8 << 30, 4096, E), (135168, 9 << 30, 4096, C | 1)],
}


class Compressed(unittest.TestCase):
    def test_only_a_file_compressed_all_through_counts(self):
        self.assertTrue(frag.compressed(FAKE["packed.bin"]))
        self.assertFalse(frag.compressed(FAKE["plain.bin"]))
        self.assertFalse(frag.compressed(FAKE["mixed.bin"]))
        self.assertFalse(frag.compressed([]))

    def scan(self):
        with Folder() as d:
            for name in FAKE:
                with open(os.path.join(d, name), "wb") as f:
                    f.write(b"x" * 8192)
            with mock.patch.object(frag, "extents", lambda p: FAKE[os.path.basename(p)]), \
                    mock.patch.object(frag, "fs_type", lambda p: "btrfs"):
                return frag.scan_folder(d)

    def test_scan_counts_them_apart(self):
        r = self.scan()
        self.assertEqual(r["fragmented_files"], 3)
        self.assertEqual(r["compressed_files"], 1)
        flags = {os.path.basename(w["path"]): w.get("compressed") for w in r["worst"]}
        self.assertEqual(flags, {"packed.bin": True, "plain.bin": False, "mixed.bin": False})
        self.assertEqual(contract.problems({"event": "frag_files", **{k: v for k, v in r.items() if k != "layout"}}), [])

    def test_defragment_all_never_hands_them_to_the_tool(self):
        r = self.scan()
        tried = []
        out = frag.defrag_all("/x", lambda ev: None, scan=lambda *a, **k: r,
                              one=lambda p, stop=None: tried.append(os.path.basename(p)) or
                              {"before": 3, "after": 1, "exit": 0, "ended": ""})
        self.assertEqual(sorted(tried), ["mixed.bin", "plain.bin"])
        self.assertEqual((out["files"], out["compressed"]), (2, 1))

    def test_one_compressed_file_is_refused_with_the_reason(self):
        ran = []
        with Folder() as d:
            p = os.path.join(d, "packed.bin")
            with open(p, "wb") as f:
                f.write(b"x" * 8192)
            with mock.patch.object(frag, "fs_type", lambda p: "btrfs"), \
                    mock.patch.object(frag.shutil, "which", lambda t: "/usr/bin/" + t), \
                    mock.patch.object(frag, "extents", lambda p: FAKE["packed.bin"]):
                with self.assertRaises(frag.NotSupported) as e:
                    frag.defrag_file(p, run=lambda *a, **k: ran.append(a))
        self.assertEqual(ran, [])
        self.assertIn("compressed", str(e.exception))

    def test_command_line_says_so(self):
        out = io.StringIO()
        p = cli.Printer(False, out=out, err=io.StringIO())
        p({"event": "frag_files", "files": 3, "fragmented_files": 3, "file_bytes": 3, "fragmented_bytes": 3,
           "pieces": 9, "compressed_files": 1, "compressed_bytes": 1,
           "worst": [{"pieces": 3, "bytes": 1, "path": "/a/packed.bin", "compressed": True}]})
        self.assertIn("compressed", out.getvalue())
        self.assertIn("(compressed)", out.getvalue())


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen" or os.environ.get("DISPLAY"), "no screen")
class Tab(unittest.TestCase):
    def test_the_tab_lists_them_and_does_not_count_them_as_to_do(self):
        from PySide6.QtWidgets import QApplication
        from diskygui.defragtab import DefragTab
        from diskygui.theme import THEMES, DEFAULT_THEME
        QApplication.instance() or QApplication([])
        tab = DefragTab(THEMES[DEFAULT_THEME], drives=lambda: [])
        tab.on_event({"event": "frag_files", "files": 3, "fragmented_files": 3, "file_bytes": 3, "fragmented_bytes": 3,
                      "pieces": 9, "compressed_files": 1, "compressed_bytes": 1,
                      "worst": [{"pieces": 3, "bytes": 1, "path": "/a/packed.bin", "compressed": True},
                                {"pieces": 3, "bytes": 1, "path": "/a/plain.bin", "compressed": False}]})
        self.assertEqual(tab.fragmented, 2)
        self.assertIn("compressed", tab.summary)
        self.assertIn("compressed", tab.files.item(0).text())
        self.assertNotIn("compressed", tab.files.item(1).text())


if __name__ == "__main__":
    unittest.main()
