# SPDX-License-Identifier: GPL-3.0-or-later
"""What the kernel logged about a drive since the computer started: read errors and drop-outs.

For a drive whose USB chip blocks SMART this is the only health record there is, and it also catches cable and
port trouble that SMART never sees (found 2026-12-18: a Seagate Expansion dropped out mid-write, and only the
kernel log said so). Only reads the log; no admin rights needed where the user may read the system log.
"""
import re
import subprocess

TROUBLE = re.compile(r"error|fail|offline|timed? ?out|reset", re.I)


def parse(text, name):
    """{"errors": lines about the drive that report trouble, "dropouts": the ones where it went offline}."""
    me = re.compile(rf"(?<![a-z0-9]){re.escape(name)}(p?\d+)?(?![a-z0-9])")
    bad = [line for line in text.splitlines() if me.search(line) and TROUBLE.search(line)]
    return {"errors": len(bad), "dropouts": sum("offline" in line.lower() for line in bad)}


def read(name, run=subprocess.run):
    """parse() of this boot's kernel log, or None when the log cannot be read."""
    if not re.fullmatch(r"sd[a-z]+|nvme\d+n\d+|mmcblk\d+", name or ""):
        return None
    try:
        done = run(["journalctl", "-k", "-b", "--no-pager", "-q", "-o", "cat"],
                   capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return parse(done.stdout, name) if done.returncode == 0 else None
