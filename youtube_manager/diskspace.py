# -------------------------------------------------------
# Free disk space
#
# How much space is free where downloads run (DOWNLOAD_PATH) and in the library (MEDIA_PATH), and
# the words the start page says it with. Only the web app asks. Nothing here names a path or a disk,
# since the words go onto a page.
# -------------------------------------------------------

import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import NamedTuple, Optional

from youtube_manager.media import DOWNLOAD_PATH, MEDIA_PATH

GB = 1000 ** 3

# Below this many free bytes on either disk the page warns.
LOW_SPACE_BYTES = 20 * GB

# How old a measurement may be when a page shows it, and from what age on a new one is started. The
# time between lets a slow disk answer while its last number still shows.
KEEP_SECONDS = 30
RENEW_SECONDS = 20

# How long a page waits for a disk. Asking takes microseconds, unless a network drive hangs.
WAIT_SECONDS = 1.0


# What a disk answered: the bytes the app's user can still write, and its size and device number, to
# tell whether two folders share it.
class Space(NamedTuple):
    free: int
    total: int
    device: int

    # Two btrfs subvolumes of one disk have different device numbers but report the same size and, but
    # for what was written between the two questions, the same free space. Two disks alike in both are
    # taken for one, whose single number is then right for either.
    def shares_disk(self, other: 'Space') -> bool:
        return self.device == other.device or (
            self.total == other.total and abs(self.free - other.free) < GB
        )


# Ask the disk that holds `path`. Raises OSError when the folder is not there. None for a file system
# that does not know its size, as some mounted cloud drives: its 0 free bytes mean nothing.
def ask_disk(path: Path) -> Optional[Space]:
    usage = shutil.disk_usage(path)
    if not usage.total:
        return None
    return Space(usage.free, usage.total, os.stat(path).st_dev)


# The free space at one folder, measured at most every RENEW_SECONDS and never waited for longer than
# WAIT_SECONDS. A request to a hanging disk cannot be interrupted, so it runs on a daemon thread, and
# while that one hangs no second one is started.
class DiskWatch:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.space: Optional[Space] = None
        self.measured_at: Optional[float] = None
        self.asked_at = 0.0
        self.answered: Optional[threading.Event] = None

    # The age of the last measurement, endless before the first. Called with the lock held.
    def _age(self) -> float:
        return float('inf') if self.measured_at is None else time.monotonic() - self.measured_at

    # Start a measurement unless the last one is recent or one is under way. Without a thread to run
    # it, the disk counts as one that did not answer.
    def refresh(self) -> None:
        with self.lock:
            if self.answered is not None or self._age() < RENEW_SECONDS:
                return
            self.asked_at = time.monotonic()
            self.answered = threading.Event()
            try:
                threading.Thread(target=self._measure, daemon=True, name='disk-space').start()
            except RuntimeError as exc:
                logging.warning('Could not start measuring the free disk space: %s', exc)
                self.space, self.measured_at, self.answered = None, self.asked_at, None

    def _measure(self) -> None:
        space = None
        try:
            space = ask_disk(self.path)
        except OSError as exc:
            logging.debug('Could not measure the free space at %s: %s', self.path, exc)
        finally:
            with self.lock:
                self.space, self.measured_at = space, time.monotonic()
                answered, self.answered = self.answered, None
            answered.set()

    # The space measured last, or None when the disk did not answer. Waits only when there is no number
    # fresh enough to show, and not for a disk that has hung for longer than WAIT_SECONDS already.
    def read(self) -> Optional[Space]:
        self.refresh()
        with self.lock:
            if self.answered is None or (self.space and self._age() < KEEP_SECONDS):
                return self.space
            answered, asked_at = self.answered, self.asked_at
        if not answered.wait(max(asked_at + WAIT_SECONDS - time.monotonic(), 0)):
            return None
        with self.lock:
            return self.space


DOWNLOADS = DiskWatch(DOWNLOAD_PATH)
LIBRARY = DiskWatch(MEDIA_PATH)


# `size` in bytes as "350 MB", "4.2 GB", "412 GB" or "1.8 TB", in the units disks are sold in. Always
# rounded down, so a disk never seems to hold more than it does.
def size_text(size: int) -> str:
    if size < GB:
        return f'{size // 1000 ** 2} MB'
    if 10 * GB <= size < 1000 * GB:
        return f'{size // GB} GB'
    unit, name = (GB, 'GB') if size < GB * 1000 else (GB * 1000, 'TB')
    tenths = size * 10 // unit
    return f'{tenths // 10}.{tenths % 10} {name}' if tenths % 10 else f'{tenths // 10} {name}'


# What the start page says about free space. `low` is the warning's first sentence, None while there
# is enough.
class FreeSpace(NamedTuple):
    words: str
    low: Optional[str]

    # All of it as one text, by which app.js notices that an open page shows an old one.
    @property
    def text(self) -> str:
        return f'{self.low} {self.words}' if self.low else self.words


# The words for the two disks, or None when neither answered. One that did not is left out.
def describe(downloads: Optional[Space], library: Optional[Space]) -> Optional[FreeSpace]:
    if downloads and library and downloads.shares_disk(library):
        free = min(downloads.free, library.free)
        low = 'Little space is left.' if free < LOW_SPACE_BYTES else None
        return FreeSpace(f'{size_text(free)} free', low)

    known = [
        (space, place) for space, place in ((downloads, 'for downloads'), (library, 'in the library'))
        if space
    ]
    if not known:
        return None
    short = [place for space, place in known if space.free < LOW_SPACE_BYTES]
    return FreeSpace(
        'Free: ' + ', '.join(f'{size_text(space.free)} {place}' for space, place in known),
        f'Little space is left {" and ".join(short)}.' if short else None,
    )


# The free space as the start page shows it now, or None when no disk answered.
def free_space() -> Optional[FreeSpace]:
    # Both are asked before either is waited for, so two hanging disks cost one wait.
    for disk in (DOWNLOADS, LIBRARY):
        disk.refresh()
    return describe(DOWNLOADS.read(), LIBRARY.read())
