# SPDX-License-Identifier: GPL-3.0-or-later
"""How fast a drive's USB link is, read from the kernel (sysfs; read-only, no password).

Documentation/ABI/testing/sysfs-bus-usb: a USB device's `speed` is its link speed in Mbit/s (1.5, 12, 480, 5000,
10000, 20000), and a port's `peer` is the other half of the same connector (USB 2 and USB 3 run on separate wires
and appear as two ports). A port at 480 Mbit/s with no peer is a USB 2 only connector. Found 2026-11-29: a USB 3 SSD
in such a port gave 35-50 MB/s; in a USB 3 port it gave 390 MB/s."""
import os


def link(device, sys_root="/sys"):
    """(speed in Mbit/s, the port also has a USB 3 half: True/False/None) for a drive like 'sdb'; None when the
    drive is not on USB or the kernel does not say."""
    if not device:
        return None
    root = os.path.realpath(sys_root)
    path = os.path.realpath(os.path.join(sys_root, "block", device, "device"))
    if not os.path.exists(path):
        return None
    while path.startswith(root + os.sep) and path != root:
        if os.path.isfile(os.path.join(path, "speed")) and os.path.isfile(os.path.join(path, "busnum")):
            try:
                with open(os.path.join(path, "speed")) as f:
                    mbit = float(f.read().strip())
            except (OSError, ValueError):
                return None
            port = os.path.join(path, "port")
            return mbit, (os.path.exists(os.path.join(port, "peer")) if os.path.isdir(port) else None)
        path = os.path.dirname(path)
    return None


def words(mbit, usb3_port):
    """One line for the health box when the link holds the drive back (USB 2 or slower); None otherwise."""
    if mbit > 480:
        return None
    if mbit <= 12:
        text = f"Connected at USB 1 speed ({mbit:g} Mbit/s): about 1 MB/s at most."
    else:
        text = "Connected at USB 2 speed (480 Mbit/s): about 40 MB/s at most here."
    if usb3_port is False:
        text += " This port is USB 2 only; a USB 3 drive is much faster in a USB 3 port."
    elif usb3_port:
        text += " The port can do USB 3, so the cable, a hub or the drive itself is USB 2."
    return text
