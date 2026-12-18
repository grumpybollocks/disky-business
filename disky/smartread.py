# SPDX-License-Identifier: GPL-3.0-or-later
"""Read a drive's SMART record with smartctl, for drives the system's drive service cannot read (USB cases).

Only reads. smartctl needs admin rights to talk to the drive, so the window starts this through the system's
password prompt. Because it runs with admin rights, the device name is checked strictly before it is used.
"""
import json
import os
import re
import shutil
import stat

from . import proc

_NAME = re.compile(r"(sd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)")
KEEP = ("model_name", "firmware_version", "rotation_rate", "smart_status", "ata_smart_attributes",
        "nvme_smart_health_information_log", "temperature", "power_on_time", "power_cycle_count")


def device_path(device):
    """/dev/<name> for a whole drive named like sdb or nvme0n1; ValueError for anything else."""
    name = os.path.basename(device)
    if not _NAME.fullmatch(name):
        raise ValueError(f"Not a drive name: {name[:40]}")
    return "/dev/" + name


def smartctl(device, options, timeout, why, run=proc.run, is_root=None, is_block=None):
    """Run `smartctl -j <options> /dev/<drive>` with every check a command with admin rights needs, and return
    its JSON answer (a dict). Raises PermissionError (`why` says what needs admin rights), ValueError."""
    path = device_path(device)
    block = is_block or (lambda p: os.path.exists(p) and stat.S_ISBLK(os.stat(p).st_mode))
    if not block(path):                     # first: a missing drive is not a question of rights
        raise ValueError(f"There is no drive {path} (was it unplugged?).")
    if not (os.geteuid() == 0 if is_root is None else is_root):
        raise PermissionError(why)
    if shutil.which("smartctl") is None and run is proc.run:
        raise ValueError("smartctl is not installed (package smartmontools).")
    done = run(["smartctl", "-j", *options, path], capture_output=True, text=True, timeout=timeout)
    ended = getattr(done, "ended", "")
    if ended == "timeout":
        raise ValueError(f"The drive did not answer within {timeout // 60} minutes.")
    if ended == "stopped":
        raise ValueError("Stopped before the drive answered.")
    try:
        js = json.loads(done.stdout)
    except ValueError:
        raise ValueError("smartctl gave no readable answer.") from None
    if not isinstance(js, dict):
        raise ValueError("smartctl gave no readable answer.")
    return js


def errors_of(js):
    """smartctl's own error messages, for telling the user why nothing came back."""
    msgs = js.get("smartctl", {}).get("messages", []) if isinstance(js.get("smartctl"), dict) else []
    return [m.get("string", "") for m in msgs if isinstance(m, dict) and m.get("severity") == "error"]


def on_usb(device, sys_block="/sys/class/block"):
    """True when the drive is connected through USB (its place in the system's device tree passes a USB port).
    Takes a drive or a partition, by name or by any /dev path (links such as /dev/disk/by-path are followed)."""
    try:
        name = os.path.basename(os.path.realpath(device) if device.startswith("/") else device)
        node = os.path.join(sys_block, name)
        return os.path.exists(node) and "/usb" in os.path.realpath(node)
    except (OSError, ValueError):
        return False


def needs_admin_words(device, usb=None):
    usb = on_usb(device) if usb is None else usb
    if usb:
        return "Reading SMART through a USB case needs admin rights (smartctl). Run it with sudo, or use the window."
    return ("Reading SMART with smartctl needs admin rights. This is an internal drive: the window's SMART tab "
            "reads it without a password.")


def read(device, run=proc.run, is_root=None, is_block=None, usb=None):
    """The parts of `smartctl -j` the window shows. Raises PermissionError, ValueError (nothing to show)."""
    js = smartctl(device, ["-H", "-A", "-i"], 120, needs_admin_words(device, usb), run, is_root, is_block)
    if "ata_smart_attributes" not in js and "nvme_smart_health_information_log" not in js:
        # Some USB chips (Seagate Expansion, 0bc2:2030) block the ATA questions but answer plain SCSI ones:
        # that gives at least the drive's own verdict.
        basic = smartctl(device, ["-d", "scsi", "-H", "-A", "-i"], 120, needs_admin_words(device, usb), run,
                         is_root, is_block)
        if isinstance(basic.get("smart_status"), dict):
            return dict({k: basic[k] for k in KEEP if k in basic}, limited=True)
        errors = errors_of(js)
        where = "through its USB case" if (on_usb(device) if usb is None else usb) else "to smartctl"
        raise ValueError(f"This drive gives no SMART data {where}."
                         + (f" (smartctl: {errors[0][:160]})" if errors else ""))
    return {k: js[k] for k in KEEP if k in js}
