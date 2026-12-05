# SPDX-License-Identifier: GPL-3.0-or-later
"""SMART history: the wear items of each drive, kept from one reading to the next, so the SMART tab can say what
changed since the drive was first read here ("worn-out spots replaced 0 -> 8"). No Qt.

Kept in one small file in the user's data folder; nothing leaves the computer. A drive is known by a one-way hash
of its model and serial number: the serial itself is never stored. Only internal drives whose SMART record the
system reads itself are kept: for a drive behind USB (a card reader, a USB case) the serial is often the reader's
or the case's, and two drives in the same case would be taken for one.
"""
import datetime
import hashlib
import json
import os
import re

from disky.trim import _MONTHS

TRACKED = ("Worn-out spots replaced", "Spots it could not read", "Spots it could not repair",
           "Read errors it could not fix", "Times spots were replaced", "Cable errors", "Life left", "Life used",
           "Spare space left", "Data errors it could not fix", "Times power was cut")
MOST = 400                      # readings kept per drive, one per day at most


def path():
    root = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(root, "disky-business", "smart-history.json")


def key(drive):
    """The drive's name in the file, or None when it gets no history (no serial, or behind USB)."""
    if not drive.serial or drive.usb or not drive.smart or len(set(drive.serial)) == 1:
        return None                                 # one character over and over: a placeholder, not this drive's own
    return hashlib.sha256(f"{drive.model}\0{drive.serial}".encode()).hexdigest()[:24]


def numbers(rows):
    """{item: number} for the tracked items whose value starts with a number ("1 304", "94 %", "0 sectors")."""
    out = {}
    for r in rows:
        m = re.match(r"\s*(\d[\d ]*)", r.value or "") if r.name in TRACKED else None
        if m:
            out[r.name] = int(m.group(1).replace(" ", ""))
    return out


def _load(file):
    try:
        with open(file, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}                                   # none yet, or unreadable: start again rather than fail


def _readings(entries):
    """The drive's readings as kept, with anything a damaged file holds left out: [[ISO date, {item: int}], ...]."""
    out = []
    for r in entries if isinstance(entries, list) else []:
        try:
            datetime.date.fromisoformat(r[0])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if len(r) == 2 and isinstance(r[1], dict):
            out.append([r[0], {k: v for k, v in r[1].items() if type(v) is int}])
    return out


def remember(drive, rows, today=None, file=None):
    """Keep today's reading and return the first one kept ([date, {item: number}]), or None when there is no
    history for this drive or nothing to keep. Never raises: history is a help, not a condition."""
    name, now = key(drive), numbers(rows)
    if name is None or not now:
        return None
    file = file or path()
    today = (today or datetime.date.today()).isoformat()
    data = _load(file)
    readings = _readings(data.get(name))
    if readings and readings[-1][0] == today:
        readings[-1] = [today, now]                 # one per day: the latest of the day
    else:
        readings.append([today, now])
    data[name] = readings[-MOST:] if len(readings) > MOST else readings
    try:
        os.makedirs(os.path.dirname(file), exist_ok=True)
        part = file + ".part"
        with open(part, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(part, file)                      # all or nothing: a crash never leaves half a file
    except OSError:
        pass
    return data[name][0]


def note(first, rows, today=None):
    """The line for the SMART tab: what changed since the first reading kept, or "" on its first day."""
    today = (today or datetime.date.today()).isoformat()
    if not first or first[0] == today:
        return ""
    day = datetime.date.fromisoformat(first[0])
    when = f"{day.day} {_MONTHS[day.month - 1]} {day.year}"     # English, whatever the system's language
    now = numbers(rows)
    changed = [f"{name.lower()} {first[1][name]} → {now[name]}" for name in TRACKED
               if name in now and name in first[1] and first[1][name] != now[name]]
    if not changed:
        return f"No change since it was first read here ({when})."
    return f"Since it was first read here ({when}): " + ", ".join(changed) + "."
