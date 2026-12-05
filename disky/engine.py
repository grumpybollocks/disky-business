# SPDX-License-Identifier: GPL-3.0-or-later
"""Fill a folder with test files and read them back. Events: docs/CONTRACT.md."""
import errno
import json
import os
import queue
import re
import stat
import threading
import time

import numpy as np

from . import pattern

CONTRACT_VERSION = 1
GIB = 1 << 30
BLOCK = 1 << 20          # one map block = 1 MiB
CHUNK = 8 * BLOCK        # bytes made, written or read in one go
SYNC_EVERY = 64 * BLOCK  # flush this often so the speed shown is the drive's
READ_PROOF_PCT = 99.0    # below this the read-back did not come from the drive
NAMED_READ_ERRORS = 5    # unreadable blocks named one by one in warnings; the rest in one total at the end
SKIP_FIRST_PART = 32768  # first skip after an unreadable block: this part of the data (GNU ddrescue's default)
SKIP_MOST_PART = 100     # largest skip: this part of the data, 1 % (ddrescue's default)
_NAME = re.compile(r"^([1-9]\d*)\.h2w$")   # 1.h2w, 2.h2w ... never 0001.h2w


class ExistingFiles(Exception):
    """Test files are already in the folder; we never delete or overwrite them."""


def test_files(folder):
    """Return [(number, path)] for N.h2w files, in order. Number 0 is 1.h2w. Plain files only: never a link,
    a folder or anything else that only has the name."""
    found = []
    for name in os.listdir(folder):
        m = _NAME.match(name)
        if not m:
            continue
        path = os.path.join(folder, name)
        try:
            if stat.S_ISREG(os.lstat(path).st_mode):
                found.append((int(m.group(1)) - 1, path))
        except OSError:
            continue
    return sorted(found)


def is_test_data(path):
    """True when the file is empty or its first sectors hold test data (for any place on the drive).

    Used before removing a file, so a file that only has a test file's name is kept."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        head = os.pread(fd, 8 * pattern.SECTOR, 0)
    except OSError:
        return False
    finally:
        os.close(fd)
    if not head:
        return True
    whole = len(head) - len(head) % pattern.SECTOR
    if not whole:
        return False
    return bool((pattern.classify(head[:whole], 0) != pattern.BAD).any())


# The test's own record of how much it wrote, so a later check (after re-plugging, after restarting the app, from the
# command line) can tell a lost end of the test data. f3 ignores it (f3 10.0, src/libfile.c: is_my_file() accepts
# only digits + ".h2w"), and Delete test files removes it.
RECORD = "disky-test.json"
RECORD_BYTES = 512              # fixed size: made before writing and overwritten in place, so a full drive takes it
MTIME_SLACK_NS = 2 * 10 ** 9    # FAT keeps file times in 2-second steps


def _record_bytes(written, started):
    return json.dumps({"disky_test_record": 1, "written_bytes": written, "started_ns": started}).ljust(
        RECORD_BYTES).encode()


def _read_record(path):
    """The record as a dict, or None when there is none or the file of that name is not ours."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            rec = json.loads(os.read(fd, RECORD_BYTES + 1))
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and rec.get("disky_test_record") == 1 else None


def _start_record(folder):
    """Make the record before writing, while there is space; it says "not known" until the end. (path, when the
    test started), or None when it cannot be made or a file of that name that is not ours is there (never touched)."""
    path = os.path.join(folder, RECORD)
    if os.path.lexists(path) and _read_record(path) is None:
        return None
    started = time.time_ns()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        try:
            os.write(fd, _record_bytes(None, started))
            os.fdatasync(fd)
        finally:
            os.close(fd)
    except OSError:
        return None
    return path, started


def _finish_record(record, written):
    """Put the real amount in the record, in place. On a full copy-on-write drive (btrfs) even that can fail: the
    record then keeps saying "not known", which costs the check nothing but the end-of-data comparison."""
    if record is None:
        return
    path, started = record
    if not written:                         # nothing was written: nothing is left behind either
        try:
            os.unlink(path)
        except OSError:
            pass
        return
    try:
        fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW)
        try:
            os.pwrite(fd, _record_bytes(written, started), 0)
            os.fdatasync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def recorded_bytes(folder):
    """How much the test wrote, from its record; None when there is no usable record or it does not belong to the
    test files there now.

    Every file of the record's test was written while that test ran: after it started (the time in the record)
    and before the record was finished (the record's own time). A test file outside that window belongs to
    another test: made later by another program, or an older test copied in with its times kept. Then the record
    is not used. Lost data does not move a file's time, so a lost end is still noticed. FAT keeps times in 2-second
    steps: hence the slack. FAT keeps local time, so on a computer set to another time zone the record is not used
    (never a wrong answer, only "not known"). Inode numbers are not used: FAT and exFAT make them up at every mount."""
    path = os.path.join(folder, RECORD)
    rec = _read_record(path)
    if rec is None or type(rec.get("written_bytes")) is not int or type(rec.get("started_ns")) is not int:
        return None
    try:
        made = os.lstat(path).st_mtime_ns
        times = [os.lstat(p).st_mtime_ns for _, p in test_files(folder)]
    except OSError:
        return None
    if not times or max(times) > made + MTIME_SLACK_NS or min(times) < rec["started_ns"] - MTIME_SLACK_NS:
        return None
    return rec["written_bytes"]


def _free(folder):
    vfs = os.statvfs(folder)
    return vfs.f_bavail * vfs.f_frsize


def _read_bytes_counter():
    """Bytes this process made the kernel fetch from storage, or None."""
    try:
        with open("/proc/self/io") as f:
            for line in f:
                if line.startswith("read_bytes:"):
                    return int(line.split()[1])
    except OSError:
        pass
    return None


class _Progress:
    def __init__(self, emit, phase, total):
        self.emit, self.phase, self.total = emit, phase, total
        self.start = self.last_t = time.monotonic()
        self.done = self.last_done = 0

    def add(self, n, force=False):
        self.done += n
        now = time.monotonic()
        if not force and now - self.last_t < 0.5:
            return
        span = max(now - self.last_t, 1e-9)
        avg = self.done / max(now - self.start, 1e-9)
        left = None if self.total is None or avg <= 0 else round((self.total - self.done) / avg)
        self.emit({
            "event": "progress", "phase": self.phase, "done_bytes": self.done,
            "total_bytes": self.total,
            "mib_per_s": round((self.done - self.last_done) / span / BLOCK, 1),
            "avg_mib_per_s": round(avg / BLOCK, 1), "eta_s": left,
        })
        self.last_t, self.last_done = now, self.done


def _blocks(emit, phase, first, count, state, sectors=None, first_bad_offset=None):
    ev = {"event": "blocks", "phase": phase, "first": first, "count": count, "state": state}
    if sectors is not None:
        ev["sectors"] = sectors
        ev["first_bad_offset"] = first_bad_offset
    emit(ev)


def _maker(jobs, out, stop):
    """Second thread: make the data while the first thread writes it."""
    try:
        for offset, size in jobs:
            if stop.is_set():
                break
            out.put(pattern.make_view(offset, size))
    finally:
        out.put(None)


def write(folder, emit, size=None, reserve=0, file_bytes=GIB, stop=None):
    """Fill the folder with test files. Returns the number of bytes written.

    size: stop after this many bytes (None = until the drive is full, like f3).
    reserve: bytes of free space to leave alone.
    """
    stop = stop or threading.Event()
    if test_files(folder):
        raise ExistingFiles(folder)
    record = _start_record(folder)          # before the drive fills up
    vfs = os.statvfs(folder)
    free = vfs.f_bavail * vfs.f_frsize
    target = None
    if size is not None or reserve:
        target = max(0, free - reserve)
        if size is not None:
            target = min(target, size)
        target -= target % pattern.SECTOR
    # Filling until full: the free space is the best guess of the total.
    goal = target if target is not None else free
    emit({"event": "phase", "phase": "write", "total_bytes": goal, "free_bytes": free})
    prog = _Progress(emit, "write", goal)
    total = 0
    number = 0
    full = False
    while not full and not stop.is_set() and (target is None or total < target):
        want = file_bytes if target is None else min(file_bytes, target - total)
        path = os.path.join(folder, f"{number + 1}.h2w")
        base = number * file_bytes
        jobs = [(base + o, min(CHUNK, want - o)) for o in range(0, want, CHUNK)]
        made = queue.Queue(maxsize=4)
        halt = threading.Event()
        maker = threading.Thread(target=_maker, args=(jobs, made, halt), daemon=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except OSError as e:
            if e.errno == errno.ENOSPC:
                break
            raise
        emit({"event": "file", "phase": "write", "name": os.path.basename(path)})
        maker.start()
        in_file = unsynced = 0
        try:
            while True:
                data = made.get()
                if data is None:
                    break
                view = data
                sent = 0
                while sent < len(view):
                    if reserve and _free(folder) - (len(view) - sent) < reserve:
                        # Something else used the space meanwhile: stop here, keep what was asked to stay free.
                        emit({"event": "warning", "code": "reserve_reached",
                              "message": "Stopped writing early to keep the free space this drive must keep."})
                        full = True
                        break
                    try:
                        n = os.write(fd, view[sent:])
                    except OSError as e:
                        if e.errno != errno.ENOSPC:
                            raise
                        n = 0
                    if n == 0:
                        full = True
                        break
                    sent += n
                if sent:
                    first = (base + in_file) // BLOCK
                    last = (base + in_file + sent - 1) // BLOCK
                    _blocks(emit, "write", first, last - first + 1, "written")
                in_file += sent
                unsynced += sent
                prog.add(sent)
                if unsynced >= SYNC_EVERY:
                    try:
                        os.fdatasync(fd)
                    except OSError as e:
                        if e.errno != errno.ENOSPC:
                            raise
                        full = True             # the drive found it was full while flushing
                    unsynced = 0
                if full or stop.is_set():
                    break
        finally:
            halt.set()
            while maker.is_alive():      # unblock the maker if it waits on a full queue
                try:
                    made.get(timeout=0.05)
                except queue.Empty:
                    pass
            keep = in_file - in_file % pattern.SECTOR
            if keep != in_file:
                os.ftruncate(fd, keep)   # our own file: keep whole sectors only
                in_file = keep
            try:
                try:
                    os.fdatasync(fd)
                except OSError as e:
                    if e.errno != errno.ENOSPC:
                        raise
                    full = True
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(fd)
        total += in_file
        number += 1
    prog.add(0, force=True)
    _finish_record(record, total)           # after the last data was flushed; also after Stop
    return total


def verify(folder, emit, expect_bytes=None, drop_cache=True, file_bytes=GIB, stop=None):
    """Read every test file back and check it. Returns the summary event. Without `expect_bytes`, the test's own
    record (disky-test.json) says how much was written, when it has one that fits the files."""
    stop = stop or threading.Event()
    if expect_bytes is None:
        expect_bytes = recorded_bytes(folder)
    files = test_files(folder)
    total = sum(os.path.getsize(p) for _, p in files)
    emit({"event": "phase", "phase": "verify", "total_bytes": total, "free_bytes": None})
    prog = _Progress(emit, "verify", total)
    counts = [0, 0, 0, 0]
    missing = 0
    read_total = unreadable = unread_blocks = 0
    first_bad = None
    have = {n for n, _ in files}
    for gone in (n for n in range(max(have, default=-1)) if n not in have):
        # A file in the middle of the numbering is gone: its whole size was lost.
        missing += file_bytes
        first_bad = gone * file_bytes if first_bad is None else min(first_bad, gone * file_bytes)
        emit({"event": "warning", "code": "missing_file", "message": f"{gone + 1}.h2w is missing"})
    counter_start = _read_bytes_counter()
    # Skipping past unreadable stretches, as GNU ddrescue does (manual 1.30, option --skip-size): the first skip is
    # 1/32768 of the data (at least 64 KiB; here at least one block), doubled after every unreadable block, back to
    # the first size after good data, at most 1 % of the data; it starts at the end of the block that failed. Every
    # skipped stretch is read in a second pass, block by block, so no byte goes unchecked: the first pass maps the
    # whole drive quickly, the second fills in what was skipped.
    first_skip = -(-max(64 << 10, total // SKIP_FIRST_PART) // BLOCK) * BLOCK
    most_skip = max(first_skip, (total // SKIP_MOST_PART) // BLOCK * BLOCK)
    skip = {"size": first_skip}
    skipped = []                                    # (path, base, from, to) to read in the second pass

    def low(at):
        """Note damage at `at`: the summary names the lowest place, whatever order it was found in."""
        nonlocal first_bad
        first_bad = at if first_bad is None else min(first_bad, at)

    def check(fd, path, base, pos, end, skipping):
        """Read and judge the file from pos to end (None: to its end). With `skipping`, jump past unreadable
        stretches and note them for the second pass. Returns where it stopped."""
        nonlocal missing, read_total, unreadable, unread_blocks
        slow_until = 0
        while not stop.is_set() and (end is None or pos < end):
            # re-reading after an error: up to the next block edge, so a mark never spills into a neighbour
            want = BLOCK - pos % BLOCK if pos < slow_until else CHUNK
            if end is not None:
                want = min(want, end - pos)
            try:
                buf = os.read(fd, want)
                while len(buf) % pattern.SECTOR:     # short read: finish the sector
                    more = os.read(fd, pattern.SECTOR - len(buf) % pattern.SECTOR)
                    if not more:
                        break
                    buf += more
            except OSError as e:
                if e.errno != errno.EIO:
                    raise
                if pos >= slow_until:           # read this stretch again block by block: only blocks that fail count
                    slow_until = pos + CHUNK
                    os.lseek(fd, pos, os.SEEK_SET)
                    continue
                size = os.fstat(fd).st_size
                n = min(BLOCK - pos % BLOCK, size - pos)
                if n <= 0:
                    break
                sectors = -(-n // pattern.SECTOR)
                counts[2] += sectors
                low(base + pos)
                _blocks(emit, "verify", (base + pos) // BLOCK, 1, "bad",
                        {"good": 0, "changed": 0, "bad": sectors, "overwritten": 0}, base + pos)
                unread_blocks += 1
                if unread_blocks <= NAMED_READ_ERRORS:     # a dying drive can have thousands: the map shows all
                    emit({"event": "warning", "code": "read_error",
                          "message": f"The drive could not read the block at {(base + pos) // BLOCK} MiB "
                                     "(input/output error). It counts as bad; the check goes on."})
                pos += n
                unreadable += n
                prog.add(n)
                if skipping:                    # jump on from the end of the failed block; come back later
                    jump = min(skip["size"], size - pos)
                    if jump > 0:
                        skipped.append((path, base, pos, pos + jump))
                        pos += jump
                    skip["size"] = min(2 * skip["size"], most_skip)
                os.lseek(fd, pos, os.SEEK_SET)
                continue
            if not buf:
                break
            skip["size"] = first_skip           # good data: the next skip starts small again
            whole = len(buf) - len(buf) % pattern.SECTOR
            states = pattern.classify(buf[:whole], base + pos)
            run_first, run_len = None, 0
            per_block = BLOCK // pattern.SECTOR
            for b in range(0, len(states), per_block):
                part = states[b:b + per_block]
                index = (base + pos + b * pattern.SECTOR) // BLOCK
                if not part.any():
                    counts[0] += len(part)
                    if run_first is None:
                        run_first = index
                    run_len += 1
                    continue
                if run_first is not None:
                    _blocks(emit, "verify", run_first, run_len, "good")
                    run_first, run_len = None, 0
                tally = np.bincount(part, minlength=4)
                for s in range(4):
                    counts[s] += int(tally[s])
                bad_at = base + pos + (b + int(np.nonzero(part)[0][0])) * pattern.SECTOR
                low(bad_at)
                worst = "bad" if tally[2] else ("overwritten" if tally[3] else "changed")
                _blocks(emit, "verify", index, 1, worst,
                        {n: int(tally[i]) for i, n in enumerate(pattern.STATE_NAMES)}, bad_at)
            if run_first is not None:
                _blocks(emit, "verify", run_first, run_len, "good")
            if len(buf) != whole:                # a torn sector at the end of a file
                missing += len(buf) - whole
                low(base + pos + whole)
            pos += len(buf)
            read_total += len(buf)
            prog.add(len(buf))
        return pos

    for idx, (number, path) in enumerate(files):
        if stop.is_set():
            break
        base = number * file_bytes
        emit({"event": "file", "phase": "verify", "name": os.path.basename(path)})
        fd = os.open(path, os.O_RDONLY)
        try:
            if drop_cache:
                os.fdatasync(fd)
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_SEQUENTIAL)
            pos = check(fd, path, base, 0, None, skipping=True)
            if not stop.is_set() and idx < len(files) - 1 and pos < file_bytes:
                # Every file but the last must be full; a short one lost data.
                gap = file_bytes - pos
                missing += gap
                low(base + pos)
                emit({"event": "warning", "code": "short_file",
                      "message": f"{os.path.basename(path)} is {gap} bytes short"})
        finally:
            os.close(fd)
    if skipped and not stop.is_set():
        emit({"event": "warning", "code": "skipped_back",
              "message": f"Going back over the {len(skipped)} stretch{'es' if len(skipped) != 1 else ''} skipped "
                         f"after unreadable blocks ({sum(b - a for _, _, a, b in skipped) // BLOCK} MiB)."})
    for path, base, start, stop_at in skipped:   # the second pass: block by block, no skipping
        if stop.is_set():
            break
        fd = os.open(path, os.O_RDONLY)
        try:
            os.lseek(fd, start, os.SEEK_SET)
            check(fd, path, base, start, stop_at, skipping=False)
        finally:
            os.close(fd)
    prog.add(0, force=True)
    if unread_blocks > NAMED_READ_ERRORS:
        emit({"event": "warning", "code": "read_error",
              "message": f"In all, the drive could not read {unread_blocks} blocks ({unreadable // BLOCK} MiB). "
                         "They are marked bad on the map."})
    if expect_bytes is not None and read_total + unreadable < expect_bytes and not stop.is_set():
        missing = max(missing, expect_bytes - read_total - unreadable)     # unreadable bytes count as bad, not missing
        if first_bad is None:                       # the data ends early: the loss starts where it ends
            first_bad = (files[-1][0] * file_bytes + os.path.getsize(files[-1][1])) if files else 0
    counter_end = _read_bytes_counter()
    pct = None
    if counter_start is not None and counter_end is not None and read_total:
        pct = round((counter_end - counter_start) * 100 / read_total, 1)
    from_drive = pct is not None and pct >= READ_PROOF_PCT
    damaged = counts[1] + counts[2] + counts[3] or missing
    if stop.is_set():
        verdict = "stopped"
    elif damaged:
        verdict = "bad"
    elif not files or read_total == 0:
        verdict = "nothing_to_check"
    elif not from_drive:
        verdict = "not_verified"
    else:
        verdict = "good"
    summary = {
        "event": "summary", "verdict": verdict, "bytes_read": read_total,
        "sectors": {n: counts[i] for i, n in enumerate(pattern.STATE_NAMES)},
        "missing_bytes": missing, "first_bad_offset": first_bad,
        "read_from_drive_pct": pct, "read_from_drive": from_drive,
    }
    emit(summary)
    return summary
