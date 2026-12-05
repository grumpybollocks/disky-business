# Using Disky Business

Pick a drive in the list on the left; every tab then works on that drive. Under the list are **Refresh**,
**Mount**, **Unmount** and **Safely remove**, and a box with the drive's health. The **Look** button at the top
right changes the colours.

## Test: can this drive be trusted?

1. Pick the drive. If it says "Not mounted", press **Mount**.
2. Read the line under the map: it says how much will be written and what happens to your files. Press
   **Start test**. The test fills the drive's free space with test files, then reads all of it back.
   Each square of the map is a part of the drive; hold the mouse over one to see where it lies and what its
   blocks are ("At 2 048 MiB – 2 112 MiB: bad 3, good 61"). A bar shows how far it is, the speed and the time left.
   **Stop test** says "Stopping..." at once; it ends after the block in hand.
3. Read the verdict.

| Verdict | What it means |
|---|---|
| **Drive is good.** | Everything written came back from the drive, unchanged. It also says how fast it wrote and read, and how long it took: a drive far slower than its kind (a USB 3 stick at a few MB/s) is worth a second look |
| **Drive is bad** | Some blocks came back wrong or could not be read at all. Do not trust the drive. A stick that claims more space than it has ends here. Before giving up on it, try another port and another cable or card reader, format the drive and test again: a faulty port or reader can look like a faulty drive |
| **Not verified.** | The data matched, but the computer answered from its own memory, so nothing is proven. Unplug the drive, plug it back in and press **Check test files again** |
| **Stopped.** | You stopped it. The test files are still there |

| Map colour | Meaning |
|---|---|
| Not touched | Nothing written there yet |
| Written | Test data written, not yet read back |
| Working now | Where it is working |
| Good | Read back and correct |
| Few bits changed | Came back slightly wrong |
| Bad | Came back wrong |
| Wrong place | Holds test data that belongs somewhere else: the sign of a drive with fake capacity |

Beside the test files lies a small note, `disky-test.json`, saying how much was written. With it, **Check test
files again** also notices when the end of the test data is gone (a drive that dropped what it had not yet stored),
even after restarting the app or on another computer. f3 ignores it; **Delete test files** removes it.

**Save report...** saves the result as a text file: the drive, the verdict, the numbers and every damaged
place (the first 200, then how many more). The Surface tab has the same button. The serial number is never in it.

**Delete test files** deletes the test files, after asking. It deletes only files that really hold test data.
Your own files are never overwritten or deleted. On the drive your system runs from, the test leaves
5 % of the drive (at least 2 GiB) free. Expect about 40 minutes for a 120 GB SSD and hours for a large hard disk.

## Speed

Press **Start speed test**. One 1 GiB file is written, measured four ways (reading and writing in one go, and many small
reads and writes in random places) and removed again. The four results are shown big, each with a bar; the
graph below shows the speed along the file. Bars grow on a ten-fold scale, so a slow and a fast result both
stay visible. On the drive your system runs from, other programs read and write at the same time, so the
figures can differ from run to run (the app says so); run it twice to compare. On a quiet drive the reading and
writing in one go of two runs agree within a few percent. Small writes in random places can differ several-fold
from run to run on some SSDs, which tidy up inside between runs (measured on a USB SSD: 1.1 to 3.7 MiB/s, and
3.4 to 5.1 MiB/s with fio): run those a few times. A drive on a USB 2 link is held to about 40 MB/s; the box
under the drive list says so.

## SMART: the drive's own health record

The top line says what to do: no warnings, keep a backup, or copy your files off now. The items that matter are
listed first, problems in red; **Show all items** lists the rest.

For internal drives the app keeps the wear items of each reading (one a day) and says what changed since the drive
was first read here: "Since it was first read here (3 December 2026): worn-out spots replaced 0 → 8". A growing
number is the sign to act on. The record stays on this computer (`~/.local/share/disky-business/smart-history.json`)
and holds no serial number, only a one-way hash of it. Drives behind USB get no history: the serial a USB case or
card reader gives is often its own, so two drives could be taken for one.

- **Score, Worst, Fails at**: the drive's own mark for an item. It fails when the score drops to "Fails at".
- **Short self-test** (a few minutes) and **Long self-test** (can take hours): the drive tests itself. Both
  only read. The system asks for the admin password.
- **While a self-test runs** the rest of the window stays usable: the other tabs work as usual on your other
  drives. On the drive under test nothing else can be started (it would slow the test down, or the drive
  could give it up), and Mount, Unmount and Safely remove warn first. **Stop self-test** ends it early.
  Closing the window does not end it: the drive finishes by itself and keeps the result in its own record
  (Deep scan, self-test history).
- A drive in a USB case often shows nothing. **Read with admin password** reads it another way (with `smartctl`).
  USB sticks and memory cards keep no health record at all: the **Test** tab is the way to check them.
- "Cable errors" usually means the cable or connector, not the drive.
- **Head parkings** and **Motor starts**: hard disks are rated for a set number. When the drive's own score comes
  within reach of its limit, the item turns into a warning ("Near its rated limit").
- Some makers pack several counts into one number or count every operation in their "error rate" items
  (Seagate). Those are shown decoded or explained, not as alarming raw numbers.
- Amounts of data written and read are shown for NVMe drives. For SATA drives the system's figure uses one
  formula for every maker and is often wrong, so it is left out; the **Deep scan** reads the real one.

**Deep scan** reads everything the drive knows about itself (it only reads; admin password). A window opens:

- **Identity**: maker, family, model, firmware, size, interface and its speed, kind (spinning or solid state),
  form factor, TRIM, hours on. The serial number stays hidden until you tick **Show serial number**.
  Production date: SATA and NVMe drives do not report one; only SAS drives do, so it says "not reported".
- **Errors the drive logged**: when, and what went wrong. Old errors that do not grow are less worrying than
  new ones: scan again later and compare.
- **Self-test history**: passed, stopped or failed.
- **Lifetime statistics**: data written and read, times switched on, spots replaced, hottest ever, wear used.
- **Link errors**: damaged data on the cable points to the cable or port, not the drive.
- **Temperature record**: the lowest and highest of recent days, and now.

**Save report...** writes it all to a text file, the serial number left out unless ticked.

## Surface: is every part of the drive readable?

The surface scan reads the whole drive once, from the first block to the last, and times every block. It
writes nothing, so it is safe on a drive with files on it, mounted or not. It needs the admin password and
can take hours on a large or slow drive; **Stop scan** ends it at once and keeps what was found so far.

- **Fast**: read in good time.
- **Slow**: took over four times this drive's usual time. A few are normal (the drive was busy or waking up).
- **Very slow**: over half a second for one block. The drive had to try hard: keep a backup and scan again.
- **Unreadable**: the drive reported an error. This is damage: copy your files off the drive.

One square stands for many blocks, and the worst block in it gives the colour, so damage is never hidden.
Drives with a Windows (NTFS) partition are not scanned. The Test tab answers a different question: it writes
to the free space and proves the drive stores data; the surface scan only reads, but reads everything.

## Defrag

**Start scan** shows how fragmented the files are, lists the worst, and draws where they lie: files in one piece and
files in pieces, the rest free. A square shows a file if any part of one lies in it. On btrfs the map is in
btrfs's own address space, not the order on the disk (the caption says so). Scanning a folder draws only its
files. On the drive your system runs from, the scan covers your home folder. Files and folders that could not
be read are counted and the first is named. On btrfs, ext4 and XFS, **Defragment all**
then works through every fragmented file with the system's own tool; after each file its content is checked to
be unchanged. **Stop defragmenting** ends it after the file in hand. exFAT is scanned only (this needs admin rights). Windows
(NTFS) drives are not scanned or defragmented: Linux has no tool for that which can be trusted, and Windows
does it by itself.

On btrfs:

- **Compressed files** (`compress=` mount option) are stored in pieces of at most 128 KiB. Pieces that lie one
  after another count as one, so a compressed file is not called fragmented for nothing. When they do not, the
  file is listed with "compressed" but not defragmented: btrfs's own tool leaves compressed pieces as they are
  (the kernel skips them), so it could not help.
- **Files shared with a snapshot or a copy** (Timeshift, Snapper, `cp --reflink`) are listed but never
  defragmented: defragmenting unshares them, and their data would be stored a second time. The scan says how many
  there are, and "Defragment all" offers only the others.
- If a file's content changes while it is being defragmented, the run stops at once and nothing more is
  touched. The message says whether another program was most likely writing to it (close it and run again) or
  the system's tool changed it (stop using it on that drive).

## Maintenance: check, repair, trim

Pick a partition. It must be unmounted first (**Unmount**, on the left).

- **Check** only reads and says whether the file system is sound.
- **Repair** lets the system's own tool fix it. This changes the drive. Copy off what matters first, if you
  still can; a repair can remove damaged files, and it cannot be stopped once started.
- Windows (NTFS) partitions are not repaired here; use Windows' own disk check.
- **TRIM**: the tab first says whether it is needed, and why: does the drive accept TRIM, is Linux's weekly
  TRIM on (and when it last ran and runs next), and is the drive mounted with continuous TRIM (the `discard`
  option, btrfs `discard=async` for example). Linux's weekly TRIM reaches a USB drive only if it is plugged in
  at that moment. Most USB cases do not pass TRIM on at all.
- **Trim now** tells an SSD which space is free, for every mounted file system on it. Files are not touched.

## When a drive cannot be used

| Message | What to do |
|---|---|
| Not mounted | Press **Mount** |
| Mounted read-only | The message says why. A Mac-formatted drive is read-only on Linux while its journaling is on |
| NTFS (Windows) drive: not touched automatically | Linux may change a damaged NTFS drive just by reading it. Use **Other folder...** only if Windows' disk check passed |

## The password

Most things need no password. TRIM, the exFAT scan, SMART through a USB case, the deep scan and self-tests need admin rights.
The app asks you first, and the password is asked **once per session**: after that an "Admin session open: End"
button shows at the bottom, and no further password is asked until you press it or close the app. That session
runs only Disky's own jobs. Mounting or checking a drive that is built into the computer may bring up the
system's own password window directly.

## Looks

The **Look** button switches between Neon night, Modern light, Modern dark, Windows 98 style, Dark and Deep violet. A first
start takes Neon night. The window remembers its look and its size.
