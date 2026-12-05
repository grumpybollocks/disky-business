# SPDX-License-Identifier: GPL-3.0-or-later
"""SMART self-tests: the drive tests itself; this starts one, follows it, and can abort it.

All through the system's drive service (udisks2), which asks for the admin password itself to start a test.
A self-test only reads; the drive stays usable while it runs.
"""
import json
import os
import re
import time

from . import proc

_BUS = "org.freedesktop.UDisks2"
_BLOCK = "/org/freedesktop/UDisks2/block_devices/"
IFACES = (_BUS + ".Drive.Ata", _BUS + ".NVMe.Controller")
KINDS = {"short": "short", "long": "extended"}
_NAME = re.compile(r"(sd[a-z]+|nvme[0-9]+n[0-9]+)")

RESULT = {
    "success": (True, "Passed: the drive found no problem."),
    "aborted": (None, "The self-test was stopped before it finished."),
    "interrupted": (None, "The self-test was interrupted (the drive was reset or lost power)."),
    "fatal": (False, "FAILED: the drive could not finish its self-test. Back up this drive now."),
    "error_unknown": (False, "FAILED (unknown part). Back up this drive now."),
    "error_electrical": (False, "FAILED (electrical part). Back up this drive now."),
    "error_servo": (False, "FAILED (head positioning). Back up this drive now."),
    "error_read": (False, "FAILED (reading). Back up this drive now."),
    "error_handling": (False, "FAILED (the drive may have been damaged in handling). Back up this drive now."),
    # NVMe drives use these words (the drive service's documentation, NVMe.Controller.SmartSelftestStatus).
    "fatal_error": (False, "FAILED: the drive could not finish its self-test. Back up this drive now."),
    "known_seg_fail": (False, "FAILED: a part of the drive failed its test. Back up this drive now."),
    "unknown_seg_fail": (False, "FAILED: a part of the drive failed its test. Back up this drive now."),
    "ctrl_reset": (None, "The self-test was interrupted (the drive was reset)."),
    "ns_removed": (None, "The self-test was interrupted (the drive's storage area was removed)."),
    "aborted_format": (None, "The self-test was interrupted (the drive was being formatted)."),
    "aborted_sanitize": (None, "The self-test was interrupted (the drive was being wiped)."),
    "aborted_unknown": (None, "The self-test was stopped, the drive does not say why."),
}
STALE_LIMIT = 12                # this many rounds without a fresh answer (about a minute) and we stop waiting
STALE_FOLLOWING = 72            # the same for a follower without admin rights, which may have to wait for the
#                                 drive service's own reading (about six minutes)


class Refused(Exception):
    """Not done, for a reason the user should read."""


def _bus(args, run, timeout=60, ask=True):
    """`ask` False: never let the system put up a password prompt for this call; it is refused instead."""
    done = run(["busctl", "--system", "--json=short", "--allow-interactive-authorization=" + ("yes" if ask else "no")]
               + args,
               capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise Refused(_plain(done.stderr or done.stdout or ""))
    try:
        return json.loads(done.stdout).get("data") if done.stdout.strip() else None
    except (ValueError, AttributeError):
        raise Refused("The system's drive service gave an answer that cannot be read.") from None


def _plain(error):
    if "NotAuthorizedDismissed" in error:
        return "The password was not given, so no self-test was started."
    if "NotAuthorized" in error:
        return "The system did not allow it."
    if "already device self-test running" in error or "self-test in progress" in error.lower():
        # Measured 2026-11-29 on an NVMe: it refuses a new test for ~17 s after reporting the last one done.
        return "The drive is still finishing its last self-test. Try again in half a minute."
    if "NotSupported" in error or "not supported" in error.lower() or "No such interface" in error:
        return "This drive, or the case it sits in, offers no self-test to the system."
    last = error.strip().splitlines()[-1] if error.strip() else "no answer"
    return "It did not work: " + last[:200]


def find(device, run=proc.run, ask=True):
    """(drive object path, interface) for a whole drive named like sdb. Refused if it offers no self-test."""
    name = os.path.basename(device)
    if not _NAME.fullmatch(name):
        raise Refused(f"Not a drive name: {name[:40]}")
    path = _bus(["get-property", _BUS, _BLOCK + name, _BUS + ".Block", "Drive"], run, ask=ask)
    for iface in IFACES:
        try:
            _bus(["get-property", _BUS, path, iface, "SmartSelftestStatus"], run, ask=ask)
            return path, iface
        except Refused:
            continue
    raise Refused("This drive, or the case it sits in, offers no self-test to the system.")


def state(path, iface, run=proc.run, ask=True):
    """(status word, percent done or None, fresh). `fresh` is False when the drive could not be asked just now:
    the values are then old ones, possibly from an earlier test, and must not be judged."""
    fresh = True
    try:
        _bus(["call", _BUS, path, iface, "SmartUpdate", "a{sv}", "0"], run, ask=ask)
    except Refused:
        fresh = False
    status = _bus(["get-property", _BUS, path, iface, "SmartSelftestStatus"], run, ask=ask) or ""
    left = _bus(["get-property", _BUS, path, iface, "SmartSelftestPercentRemaining"], run, ask=ask)
    done = 100 - left if isinstance(left, int) and 0 <= left <= 100 else None
    return status, done, fresh


def start(device, kind, run=proc.run):
    """Start a self-test and return at once: the drive goes on with it by itself."""
    path, iface = find(device, run)
    _bus(["call", _BUS, path, iface, "SmartSelftestStart", "sa{sv}", KINDS[kind], "0"], run, timeout=120)
    return path, iface


def abort(device, run=proc.run):
    """End the self-test that is running inside the drive."""
    path, iface = find(device, run)
    try:
        _bus(["call", _BUS, path, iface, "SmartSelftestAbort", "a{sv}", "0"], run)
    except Refused as e:
        raise Refused(f"The self-test could not be stopped; it goes on inside the drive. ({e})") from None


def _stamp(path, iface, run):
    """When the drive service last read the drive (it reads by itself while a self-test runs)."""
    try:
        return _bus(["get-property", _BUS, path, iface, "SmartUpdated"], run, ask=False)
    except Refused:
        return None


def follow(device, emit, stop=None, run=proc.run, sleep=time.sleep, every=5.0):
    """Follow a self-test that is already running, without admin rights and without ever asking for a password.
    Returns (ok, status word) like run_test; (None, "left") when told to stop: the test itself is left running."""
    path, iface = find(device, run, ask=False)
    return _follow(path, iface, emit, stop, run, sleep, every, own=False)


def run_test(device, kind, emit, stop=None, run=proc.run, sleep=time.sleep, every=5.0):
    """Start a self-test and follow it to its end. Returns (ok, status word): ok is True, False, or None when
    it did not run to the end. Stop aborts the test on the drive."""
    path, iface = start(device, kind, run)
    return _follow(path, iface, emit, stop, run, sleep, every, own=True)


def _follow(path, iface, emit, stop, run, sleep, every, own):
    """`own`: we started the test and have the rights to end it (stop aborts it, a prompt may be shown)."""
    emit({"event": "selftest_progress", "status": "inprogress", "percent": 0})
    status, last, stale = "inprogress", 0, 0
    stamp = None if own else _stamp(path, iface, run)
    first = not own                             # a follower asks at once: the test may be over already
    while status == "inprogress":
        waited = 0.0
        while waited < every and not first and not (stop is not None and stop.is_set()):
            sleep(0.25)
            waited += 0.25
        first = False
        if stop is not None and stop.is_set():
            if not own:
                return None, "left"
            try:
                _bus(["call", _BUS, path, iface, "SmartSelftestAbort", "a{sv}", "0"], run)
            except Refused as e:
                raise Refused(f"The self-test could not be stopped; it goes on inside the drive. ({e})") from None
            return None, "aborted"
        # A follower that may not ask the drive trusts only a reading the drive service made since the last look.
        # The time of that reading is taken before the status, so the status is never older than it.
        now = None if own else _stamp(path, iface, run)
        status, done, fresh = state(path, iface, run, ask=own)
        if not own:
            fresh = fresh or (now is not None and stamp is not None and now != stamp)
            stamp = now if now is not None else stamp
        if not fresh:                           # an old answer says nothing about the test just started
            stale += 1
            if stale >= (STALE_LIMIT if own else STALE_FOLLOWING):
                raise Refused("The drive stopped answering about its self-test. The test may still be running "
                              "inside the drive; read its SMART record again later.")
            status = "inprogress"
            continue
        stale = 0
        if status == "inprogress" and done is not None and done != last:
            last = done
            emit({"event": "selftest_progress", "status": status, "percent": done})
    return RESULT.get(status, (None, ""))[0], status
