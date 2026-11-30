# Plan: format and partitioning (Phase 8)

Status: plan only. Nothing in this file is built yet. Written 2026-11-29, audited 2026-11-29 (verdict
GO-WITH-FIXES), revised 2026-11-30 with every audit fix applied. Tests that still need a re-run with a log
are marked **re-run** below; no step is built before its tests are logged.

## The request

Add formatting and partitioning that works like the "Disks" app (GNOME Disks), planned carefully, and make
Trim work at format time on drives where formatting alone leaves old data allocated.

## In one look

| Step | What the user gets | Size |
|---|---|---|
| 8.0 | **Trim at format time**: the space of a partition is trimmed before NTFS / exFAT / FAT is written (their format tools do not trim; ext4 and btrfs do it themselves). Only where the drive accepts trim. | small |
| 8.1 | **Format a partition**: NTFS, exFAT, FAT32, ext4, btrfs; a name; quick or "overwrite with zeros" | main |
| 8.2 | **Rename** a partition (file-system label) | small |
| 8.3 | **New partition table** on a whole disk: GPT or MBR, or "no table" (wipes the disk) | medium |
| 8.4 | **Create and delete partitions** in free space, like the "+" and "−" buttons in Disks | medium |
| 8.5 | Later, only if asked: resize, disk images, encryption, edit partition type/name/flags | — |

Every step: built, tested on fake disks only, audited, shown to the owner, then published. One step at a time.

## First question for the owner (before anything is built)

Disky's standing rule is "only Disky's own files are ever written or removed" (`docs/BRICKS.md`). Formatting
erases user data by design. **May Disky erase user data at all, and with which rule text?** If yes,
`docs/BRICKS.md` and the README rules are updated in the same step as 8.1, with the new rule: "Disky erases a
partition or disk only after the checks in 'Safety rules' and the user's typed confirmation."

Further questions (one at a time, after the first):
1. Formatting a partition that holds NTFS erases it without reading it. Allowed, with the warnings below?
2. File systems offered: NTFS, exFAT, FAT32, ext4, btrfs (proposed); add XFS / F2FS?
3. Where: a new **Partitions** tab (proposed), or inside Maintenance?

## How Disks does it (and how we copy it)

GNOME Disks does no disk writing itself. It asks the system's drive service **UDisks2** over D-Bus, and UDisks
runs the official tools (`mkntfs`, `mkfs.exfat`, `mkfs.ext4`, ...) as root. Disky already talks to UDisks the
same way for check / repair (`disky/fscare.py`) and SMART.

What we take from the GNOME Disks source (version 46, `src/disks/`):

| Disks file | What it does | What we copy |
|---|---|---|
| `gducreateformatdialog.c` | Makes the volume unused first (`ensure_unused`: unmount, lock LUKS, swap off). Formats with `Block.Format(type, options)`: `label`; `take-ownership` except for vfat/ntfs/exfat; `erase` ("zero") when the "Erase" switch is on; `update-partition-type`. New partition: `PartitionTable.CreatePartition` at the **start of the chosen gap**, then settle, ensure unused, then `Format` (Disks does not use `CreatePartitionAndFormat`). On MBR it adds `partition-type` primary / logical / extended. Maximum size = size 0 (UDisks fits it after alignment) | all of it |
| `gducreatepartitionpage.c` | MBR: warns at the 3rd primary, refuses a 5th; "extended" only on MBR and only if there is none yet | all of it |
| `gduformatdiskdialog.c` | Whole disk: `Block.Format` with `dos`, `gpt` or `empty`, optional `erase` | all of it (not ATA Secure Erase) |
| `gducreatefilesystempage.c` | Offers ext4, NTFS, FAT; asks `CanFormat` and shows the **program** that is missing (e.g. `mkntfs`) | the check; our list is longer |
| `gduutils.c` | Label length limits per file system (`gdu_utils_get_max_label_length`); default for removable disks: FAT if flash or under 20 GB, otherwise NTFS | both |

Left out on purpose in 8.1–8.4: LUKS / "password protect volume", swap, XFS/F2FS (question 2), ATA Secure
Erase, Edit Partition (`SetType`, `SetName`, `SetFlags`), resize, disk images. Each can be a later step.

Sources: UDisks API reference <https://storaged.org/doc/udisks2-api/latest/>; UDisks 2.12.0 source
(`src/udiskslinuxblock.c`, `udiskslinuxpartition.c`, `udisksdaemonutil.c`); libblockdev 3.6.0
(`src/plugins/fs/`); GNOME Disks source <https://github.com/GNOME/gnome-disk-utility/tree/gnome-46/src/disks>;
Linux `fs/ntfs3/file.c`, `fs/exfat/file.c`, `fs/fat/file.c` (FITRIM).

## Facts (measured, or read from source; nothing assumed)

UDisks 2.12.0, libblockdev 3.6.0, Linux 7.3. `Manager.CanFormat` answers yes for ntfs, exfat, vfat, ext4,
btrfs, xfs, f2fs (and names the program when one is missing). `Manager.CanResize`: ntfs and vfat
shrink+grow offline; ext4 grow online, shrink offline; btrfs online only; exfat not supported.

**What protects the user (read from the system's polkit policy and the UDisks source):**
- `modify-device` (format, create, delete, set label) is **allowed without a password** for the logged-in user on
  removable / non-system disks. Disky's own checks and typed confirmation are the **only** barrier there.
- `modify-device-system` (disks UDisks marks `HintSystem`, which is every internal disk, not only the boot disk)
  asks for the admin password, kept per calling process; a job's calls therefore go through one long-lived
  engine process, not one `busctl` per call (**re-run**: confirm the prompt count).
- `open-device` always asks for the admin password.
- Loop devices set up by the caller skip polkit for format/create/delete (`udisksdaemonutil.c`); the only prompt
  in fake-disk tests is `loop-setup`. So fake-disk tests do **not** test the password path; that path is
  tested with faked "not authorised" / "dismissed" errors in unit tests.
- `Partition.Delete` has **no** in-use check: it deleted a mounted partition and answered "done" (T4).
  `Block.OpenDevice` adds no `O_EXCL`. UDisks gives no protection against acting on a busy device; Disky must.

**Fake-disk tests** (1 GiB file attached with `udisksctl loop-setup`, never a real drive):

| # | Test | Result | What it means |
|---|---|---|---|
| T1 | `Format("gpt")`, then create at the start of the empty table, 300 MiB, NTFS | partition at 1 MiB (UDisks aligns), type "Microsoft basic data" | pass the gap's start; let UDisks align. **re-run** on a table with an existing partition |
| T2 | second partition, size 0, exFAT | fills the rest | size 0 = maximum |
| T3 | right after creating, the desktop mounted the new partition by itself | next call failed "busy" | ensure unused before **every** call, again after creating |
| T4 | `Partition.Delete` on a partition that was **itself mounted** | answered "done"; kernel kept a stale view until rescan | check the target is unused immediately before Delete / Format / SetLabel; rescan and read back after. **re-run** with `sfdisk -d` before/after |
| T5 | a call with an option that does not fit the table (it followed a busy failure) | left a half-made partition | check options against the table type first; read back after every call. **re-run** deliberately, logged |
| T6 | MBR: 3 primary + extended + logical ext4 | works, on disk and in the kernel | Disks' MBR rules are enough |
| T7 | `SetLabel` on an unmounted ext4 | works | rename = this call, only unmounted |
| T8 | format NTFS, exFAT over old data | old data stayed allocated | confirmed by source: `mkntfs -f`, mkfs.exfat, mkfs.vfat do not discard. **re-run** with `du` before/after |
| T9 | format ext4 over old data | trimmed by mkfs | source: ext4 and btrfs discard by default. **re-run** with `du` logged |
| T10 | discard of a partition, then NTFS on top | worked | method changes (see 8.0); **re-run** with the new method |
| T11 | `Format("empty", erase "zero")` on the whole disk | works (first attempt failed "busy", second after unmount ok) | "overwrite with zeros" = this; ensure unused first |
| T12 | `fstrim` on NTFS | earlier note "not supported" was **not logged and is withdrawn** | ntfs3, exfat and fat implement FITRIM; they refuse only when the device has no discard or the caller is not root. ntfs-3g (FUSE) has none. **re-run** as root on a loop NTFS (ntfs3), logged |

Every **re-run** row is redone by one script, logging `sfdisk -d`, `du` of the backing file, and each call's answer,
before step 8.0 starts. Needs the owner's password once (for `loop-setup` and the root trim).

## Design

### Engine (`disky/`)

New brick `disky/layout.py` (one job: describe and change a disk's layout through UDisks), in the style of
`disky/fscare.py` (`busctl --system --json=short` calls, plain-English errors, `Refused`). All D-Bus work stays
in the engine; the window never does drive work (`docs/BRICKS.md`).

Read side (no password): disk size, **logical sector size**, table type, partitions (offset, size, type, file
system, label, mounted), and **free ranges** (gaps of 1 MiB or more; skipping the GPT backup area at the end of
the disk and the EBR gaps inside an MBR extended partition).

Write side: `format_partition`, `set_label`, `new_table`, `create_partition`, `delete_partition`. Each one:
**check, ensure unused, act, rescan, re-read, compare**, and return exactly what is now on the disk. Unmounting
moves from the window (`diskygui/driveactions.py`) into the engine for these jobs, with events.

**8.0 trim at format time** runs `blkdiscard` on the partition through the existing admin helper
(`disky/helper.py`, a new `ALLOWED` entry with no free options; the target goes through the same checks).
`blkdiscard` opens the device with `O_EXCL`, so the kernel itself refuses a mounted or held device. Offered only
when `queue/discard_max_bytes` is above 0 (USB bridges often report 0; `trim.info` already reads this). No new
D-Bus binding and no file-handle passing are needed.

New engine commands in `disky/cli.py` `COMMANDS` (`layout`, `format`, `label`, `table`, `newpart`, `delpart`),
new events in `contract.EVENTS` and `docs/CONTRACT.md`, as `docs/BRICKS.md` says for every command.

### Window (`diskygui/`)

A new tab, **Partitions** (subject to question 3): a bar showing the disk to scale like Disks, a list under it,
and buttons Format..., Rename..., New partition..., Delete..., New table.... Other tabs stay viewable but locked
while it works.

## Safety rules (each one has its own test)

1. **Never the system disk.** Refuse a disk that holds `/`, `/home`, `/boot`, `/boot/efi`, active swap, or a
   partition listed in `/etc/fstab` (UDisks `Block.Configuration` lists fstab entries), or that UDisks marks
   `HintIgnore`. A root on LUKS / LVM / dm is followed through `/sys/class/block/<dev>/slaves` to the real disk.
   `HintSystem` is **not** used to mean "system disk" (it is true for every internal disk). Note for the owner:
   the fstab rule refuses every internal data drive that has an fstab line; that is intended.
2. **A Windows-looking disk needs a second, explicit yes.** EFI partition plus Microsoft reserved / basic-data
   partitions, detected from partition types only; NTFS contents are never read.
3. **Nothing in use.** Immediately before every write call, for the target and (for table changes) every
   partition of the disk: not mounted, no mount from another device nested inside its tree, not active swap,
   not an unlocked LUKS (`Encrypted.CleartextDevice`), no holders in `/sys/class/block/*/holders` (LVM PV,
   md-raid, dm, bcache), not part of a multi-device btrfs. Disky unmounts plain mounts with the user's OK,
   listing them; anything else is **refused, not torn down**.
4. **Say exactly what will be lost**: "Partition 2 (exFAT, 931 GB) will be erased." Used space is shown only
   when the partition is already mounted (`statvfs`); otherwise "contents not read". An unmounted NTFS
   partition is never mounted or read to find out.
5. **Type to confirm** for whole-disk actions (new table, delete all): the user types the disk name shown.
6. **Same disk at the last moment**: the UDisks `Drive` object path, `Block.DeviceNumber`,
   `Drive.TimeDetected` (changes on every re-plug) and size are read again right before the call and compared
   with what the user confirmed; any difference stops it. Serial numbers are not relied on (often empty or shared
   behind USB bridges) and never appear in events or logs.
7. **Options fit the table** (T5): MBR-only options never go to GPT; a 5th primary is refused; MBR is not
   offered above 2 TiB with 512-byte sectors (16 TiB with 4096-byte sectors).
8. **Check what happened** (T4, T5): rescan, read back, compare; anything unexpected is shown as a warning
   with the real state of the disk.
9. **One job at a time.** Stop for a zero-fill uses the UDisks `Job` object for that device (`Job.Cancel`,
   progress from `Job.Progress`); killing the client would leave the daemon writing. A plain format has no Stop.
10. **Missing tools**: `CanFormat` names the missing program; the choice is greyed out with that name.
11. **Labels** are checked against each file system's length limit before the call.

## Testing (no real drives, ever)

- **Unit tests** (CI, no service): fake `busctl` answers, as the existing `fscare` tests do. Every rule above,
  every error text, "not authorised" and "dismissed" answers, the free-range maths (GPT backup area, EBR gaps,
  4096-byte sectors), MBR counting, option checks, label limits, the identity check, Job cancel.
- **Fake-disk tests** (desktop with UDisks, not CI): a script makes a 1 GiB file, attaches it with
  `udisksctl loop-setup`, and **before every write asserts** that the object is its own loop and that
  `Loop.BackingFile` equals its file. It runs T1–T12 through Disky's engine, logs `sfdisk -d` and `du` of the
  file, and detaches it. The desktop may auto-mount new NTFS partitions with ntfs3; the kernel log
  (`journalctl -k | grep -c ntfs3`) is checked before and after.
- **Window tests**: the Partitions tab with fake layouts (empty disk, GPT with gaps, MBR with 4 primaries,
  Windows-looking disk, mounted / nested / swap / LUKS partitions).
- A real external drive only at the very end, chosen and emptied by the owner.

## Risks

| Risk | How it is handled |
|---|---|
| Wrong disk erased | rules 1, 2, 5, 6; no password stands in the way on USB disks, so these are the barrier |
| Busy device (auto-mount, swap, LUKS, LVM, nested mount) | rule 3 immediately before every call; `O_EXCL` for trim |
| Stale kernel view (T4) | rescan + read-back |
| Half-done change after an error (T5) | option checks first; read-back shows the real state |
| Other distributions behave differently | read `CanFormat` / `CanResize` at start; never assume |
| Long zero-fill on a big disk | shown with the expected time; Stop via `Job.Cancel` |

## Audit

2026-11-29 independent audit: **GO-WITH-FIXES**. Blockers: trim must refuse busy devices (now `blkdiscard`
through the helper, `O_EXCL`); the "NTFS cannot be trimmed" claim was unlogged and wrong (withdrawn, T12
re-run). Majors fixed above: T4 reading, password facts, D-Bus stays in the engine, owner question on the
standing write rule, rule 3 beyond mounts, rule 1 without `HintSystem`, rule 6 identity, used space, Stop via
Job, loop-device auth. Minors fixed: unlogged rows marked re-run, gap start, discard by source, CanResize,
program names, Disks gaps listed, MBR limit by sector size, free-range edge cases, unmount in engine, discard
check.
