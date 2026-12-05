# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules that keep a test from hurting the running system."""
import os

GIB = 1 << 30
# A first choice; it may change.
RESERVE_FRACTION = 0.05
RESERVE_MIN = 2 * GIB


def mount_source(path, mountinfo="/proc/self/mountinfo"):
    """Return the device a path lives on, by longest matching mount point (paths decoded as the kernel encodes
    them, every escape, not only space, tab and backslash)."""
    from .mounts import holding
    return holding(path, mountinfo)[2]


MEMORY_FS = {"tmpfs", "ramfs", "devtmpfs"}


def in_memory(path, mountinfo="/proc/self/mountinfo"):
    """True when the folder lives in the computer's memory (tmpfs, ramfs): there is no drive there to test."""
    from .mounts import holding
    return holding(path, mountinfo)[1] in MEMORY_FS


def is_system_drive(path, mountinfo="/proc/self/mountinfo", home=None):
    """True when the folder is on a device that holds /, /boot, /usr, /var or the home folder, or lives in memory (tmpfs),
    where filling it would fill the computer's memory."""
    from .mounts import holding
    if holding(path, mountinfo)[1] in MEMORY_FS:
        return True
    here = mount_source(path, mountinfo)
    # The system's own places, each of which may be a partition of its own: filling any of them hurts the system.
    places = ("/", "/boot", "/usr", "/var", home or os.path.expanduser("~"))
    system = {mount_source(p, mountinfo) for p in places}
    return here is not None and here in system


def system_reserve(total_bytes):
    """Free space to leave on a system drive."""
    return max(int(total_bytes * RESERVE_FRACTION), RESERVE_MIN)
