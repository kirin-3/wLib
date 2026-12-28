# SPDX-License-Identifier: GPL-3.0-or-later
"""Memory for unpacking archives: what an archive needs, what this machine
(or its container) can give, and the 7-Zip switches that keep the two apart.

An LZMA or LZMA2 decoder allocates the archive's whole dictionary, and PPMd
its whole model, before it writes a byte; RAR does the same with its window.
That much is the least an archive needs. 7-Zip 18 and later also decode a
7z archive on several threads at once, and each thread holds about two
blocks of 4x the dictionary (at most 256 MiB each). It picks the number of
threads from 53% of the machine's total RAM, without looking at the memory
that is free or at a container's limit, so on a small NAS or in a container
with a memory limit it can ask for more than there is and be killed.

`budget()` measures the memory that is free and returns the budget to
hand 7-Zip as `-mmemuse` (7-Zip 21.06 and later; older builds run as they
always did). 7-Zip then uses fewer threads, or one, which needs little more
than the dictionary. On Linux, where a process that runs out of memory is
killed, an archive that cannot fit even on one thread is refused before
anything is unpacked. Extractions in this process take turns, so each one
measures the memory with the one before it finished.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import threading
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass, replace
from typing import cast

from core.messages import msg, size_text

MiB = 1024**2
GiB = 1024**3

# Buffers, the program and its libraries on top of the dictionary: 7-Zip
# 25.01 peaked at 199 MiB on one thread for a 192 MiB dictionary.
OVERHEAD = 16 * MiB
# What 7-Zip's threads leave free for the rest: whatever else grows while it
# runs (a download, files written but not yet on disk, a tmpfs) and the
# buffers 7-Zip does not count. An eighth of the free memory, at least
# 128 MiB.
_RESERVE_MIN = 128 * MiB
_RESERVE_SHARE = 8
# -mmemuse arrived in 7-Zip 21.06.
_MEMUSE_VERSION = (21, 6)
_POLL_SECONDS = 0.5


class NotEnoughMemory(Exception):
    """The archive cannot be unpacked in the memory this machine has."""


# --- What an archive needs ------------------------------------------------

_UNITS = {"": 1, "b": 1, "k": 1024, "m": MiB, "g": GiB, "t": 1024 * GiB}
_SIZE_RE = re.compile(r"^(\d+)([bkmgt]?)$", re.I)
# unrar's `lt`: "Compression: RAR 5.0(v50) -m3 -md=128M".
_UNRAR_DICT_RE = re.compile(r"-md=(\d+)([kmgt])\b", re.I)
_TYPE_RE = re.compile(r"^Type = (.+)$", re.M)
# "7-Zip 25.01 (x64)", "7-Zip (a) 23.01 (x64)", "7-Zip [64] 16.02" (p7zip).
_VERSION_RE = re.compile(
    r"^\s*7-Zip(?:\s+\([a-z]\)|\s+\[\d+\])?\s+(\d+)\.(\d+)", re.M | re.I
)


def _size(text: str, *, bits: bool) -> int:
    """'384m' or '1536M' in bytes; a bare number is a power of two when
    ``bits`` (7-Zip writes "LZMA:24" for 16 MiB) and else bytes."""
    match = _SIZE_RE.match(text)
    if match is None:
        return 0
    number, unit = int(match[1]), match[2].lower()
    if not unit and bits:
        return 1 << number if number <= 40 else number
    return number * _UNITS[unit]


def _method_memory(method: str) -> tuple[int, int]:
    """(window, model) one 7-Zip method string allocates in full, such as
    "BCJ2 LZMA2:384m LZMA:20", "PPMD:o32:mem192m" or RAR's "v6:m3:128M".

    A window (LZMA's dictionary, RAR's window) is never larger than the
    data it unpacks; PPMd's model is allocated whole."""
    window = model = 0
    for coder in method.split():
        name, *props = coder.split(":")
        upper = name.upper()
        if upper in ("LZMA", "LZMA2") and props:
            window = max(window, _size(props[0], bits=True))
        elif upper == "PPMD":
            for prop in props:
                if prop.lower().startswith("mem"):
                    model = max(model, _size(prop[3:], bits=True))
        elif re.fullmatch(r"v\d+c?|m\d", name, re.I):
            # RAR: the window is the last part; old 7-Zip wrote it in bits.
            for prop in props:
                if not re.fullmatch(r"m\d|c", prop, re.I):
                    window = max(window, _size(prop, bits=True))
    return window, model


def _records(listing: str) -> tuple[dict[str, str], list[dict[str, str]]]:
    """The archive's own fields and one dict per member, from `7z l -slt`
    ("Key = value") or `unrar lt` ("Key: value") output."""
    header: dict[str, str] = {}
    members: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    in_members = "----------" not in listing
    for raw in listing.splitlines():
        line = raw.strip()
        if line == "----------":
            in_members = True
            current = None
            continue
        # 7-Zip writes "Key = value", and "Key =" for an empty value.
        key, sep, value = f"{line} ".partition(" = ")
        if not sep:
            key, sep, value = line.partition(": ")
        if not sep:
            current = None
            continue
        if key in ("Path", "Name"):
            current = {}
            if in_members:
                members.append(current)
            else:
                header = current
        if current is not None:
            current[key] = value.strip()
        elif not in_members or not members:
            # unrar names the archive ("Details: RAR 5, solid") before
            # its first member.
            header[key] = value.strip()
    return header, members


def _record_memory(record: dict[str, str]) -> tuple[int, int]:
    window, model = _method_memory(record.get("Method", ""))
    for match in _UNRAR_DICT_RE.finditer(record.get("Compression", "")):
        window = max(window, int(match[1]) * _UNITS[match[2].lower()])
    return window, model


def dictionary_size(listing: str) -> int:
    """The most memory one block of the archive allocates up front, from a
    `7z l -slt` or `unrar lt` listing: its dictionary (at most the size of
    the data it unpacks) or its PPMd model. 0 when the listing names none."""
    header, members = _records(listing)
    if not members:
        window, model = _record_memory(header)
        return max(window, model)
    solid = header.get("Solid") == "+" or "solid" in header.get("Details", "").lower()
    blocks: dict[str, list[dict[str, str]]] = {}
    for index, member in enumerate(members):
        block = member.get("Block", "")
        if not block:
            solid_member = member.get("Solid") == "+" or "solid" in member.get(
                "Flags", ""
            )
            block = "solid" if solid or solid_member else f"#{index}"
        blocks.setdefault(block, []).append(member)
    largest = 0
    for records in blocks.values():
        window = model = size = 0
        sized = True
        for record in records:
            found = _record_memory(record)
            window, model = max(window, found[0]), max(model, found[1])
            text = record.get("Size", "")
            if text.isdigit():
                size += int(text)
            elif record.get("Method") or record.get("Compression"):
                sized = False
        if sized:
            window = min(window, max(size, MiB))
        largest = max(largest, window, model)
    return largest


def seven_zip_version(listing: str) -> tuple[int, int] | None:
    match = _VERSION_RE.search(listing)
    return (int(match[1]), int(match[2])) if match else None


def is_7z_archive(listing: str) -> bool:
    """Only 7z (and xz) archives are decoded on several threads."""
    kinds: list[str] = _TYPE_RE.findall(listing)
    return any(kind.strip().lower() in ("7z", "xz") for kind in kinds)


def seven_zip_switches(version: tuple[int, int] | None, budget: int) -> list[str]:
    """`-mmemuse` where 7-Zip has it (21.06 and later); nothing otherwise."""
    if version is None or version < _MEMUSE_VERSION:
        return []
    return [f"-mmemuse={max(1, budget // MiB)}m"]


# --- What this machine can give --------------------------------------------


@dataclass(frozen=True)
class Room:
    """Memory an extraction can use now."""

    free: int  # RAM, counting cache the kernel can drop
    possible: int  # free plus free swap and ZFS's cache
    container: bool  # a cgroup limit is the tighter bound
    # Linux kills a process that runs out of memory. Windows refuses the
    # allocation instead (7-Zip then says so), and can grow its page file,
    # so `possible` there is no ceiling to refuse an archive by.
    kills: bool = True

    def tighter(self, other: Room | None) -> Room:
        """Both bounds hold at once: the least of each figure. One can have
        less RAM free and the other less with swap counted."""
        if other is None:
            return self
        tightest = other if other.possible < self.possible else self
        return replace(tightest, free=min(self.free, other.free))


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="ascii", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return None


def _number(text: str | None) -> int | None:
    """A cgroup value; None when missing or unlimited ("max", or v1's
    page-aligned 2**63)."""
    if text is None or not text.isdigit():
        return None
    value = int(text)
    return None if value >= 1 << 62 else value


def _stats(path: str) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in (_read(path) or "").splitlines():
        name, _, value = line.partition(" ")
        if value.isdigit():
            values[name] = int(value)
    return values


def _droppable_cache(stats: dict[str, int], prefix: str) -> int:
    """File cache the kernel can drop when the cgroup needs memory: active
    and inactive alike (a file read twice is active, and still dropped),
    less what is not yet written to disk. tmpfs is not file cache here."""
    cache = stats.get(f"{prefix}active_file", 0) + stats.get(
        f"{prefix}inactive_file", 0
    )
    waiting = stats.get(f"{prefix}file_dirty", stats.get(f"{prefix}dirty", 0))
    waiting += stats.get(f"{prefix}file_writeback", stats.get(f"{prefix}writeback", 0))
    return max(0, cache - waiting)


def _zfs_cache(path: str) -> int:
    """What ZFS's cache (the ARC) can give back. Linux counts it as used, not
    in MemAvailable, though it shrinks when memory runs short."""
    values: dict[str, int] = {}
    for line in (_read(path) or "").splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2].isdigit():
            values[parts[0]] = int(parts[2])
    return max(0, values.get("size", 0) - values.get("c_min", 0))


def _meminfo(
    path: str = "/proc/meminfo", arcstats: str = "/proc/spl/kstat/zfs/arcstats"
) -> tuple[Room | None, int]:
    """The machine's free memory, and its free swap. MemAvailable already
    counts the page cache the kernel can drop. ZFS's cache shrinks more
    slowly, so it only keeps an archive from being refused: 7-Zip's threads
    are not planned on it."""
    values: dict[str, int] = {}
    for line in (_read(path) or "").splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[name] = int(parts[0]) * 1024
    if "MemAvailable" not in values:
        return None, 0
    swap = values.get("SwapFree", 0)
    free = values["MemAvailable"]
    possible = free + swap + _zfs_cache(arcstats)
    return Room(free, possible, container=False), swap


def _cgroup_dirs(proc_cgroup: str, root: str) -> Iterator[tuple[int, str]]:
    """(version, folder) for this process's memory cgroup and each parent
    that is visible, innermost first."""
    for line in (_read(proc_cgroup) or "").splitlines():
        number, _, rest = line.partition(":")
        controllers, _, path = rest.partition(":")
        if number == "0" and not controllers:
            version, base = 2, root
        elif "memory" in controllers.split(","):
            version, base = 1, os.path.join(root, "memory")
        else:
            continue
        # In a container the path names the cgroup as the host sees it, and
        # the container's own cgroup is mounted at the root.
        here = os.path.normpath(os.path.join(base, path.lstrip("/")))
        if not os.path.isdir(here) or not here.startswith(base):
            here = base
        while True:
            yield version, here
            if here == base:
                break
            here = os.path.dirname(here)


def _cgroup_room(
    swap_free: int, proc_cgroup: str = "/proc/self/cgroup", root: str = "/sys/fs/cgroup"
) -> Room | None:
    tightest: Room | None = None
    for version, folder in _cgroup_dirs(proc_cgroup, root):
        if version == 2:
            limit = _number(_read(os.path.join(folder, "memory.max")))
            used = _number(_read(os.path.join(folder, "memory.current")))
            cache = _droppable_cache(_stats(os.path.join(folder, "memory.stat")), "")
            swap_limit = _number(_read(os.path.join(folder, "memory.swap.max")))
            swap_used = _number(_read(os.path.join(folder, "memory.swap.current")))
            swap_room = (
                swap_free
                if swap_limit is None
                else max(0, swap_limit - (swap_used or 0))
            )
        else:
            limit = _number(_read(os.path.join(folder, "memory.limit_in_bytes")))
            used = _number(_read(os.path.join(folder, "memory.usage_in_bytes")))
            cache = _droppable_cache(
                _stats(os.path.join(folder, "memory.stat")), "total_"
            )
            swap_room = swap_free
        if limit is None or used is None:
            continue
        free = max(0, limit - used + cache)
        room = Room(free, free + min(swap_room, swap_free), container=True)
        tightest = room.tighter(tightest) if tightest else room
    return tightest


def _windows_room() -> Room | None:
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [  # pyright: ignore[reportUnannotatedClassAttribute]
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    load_dll = cast(type[ctypes.CDLL], getattr(ctypes, "WinDLL"))
    kernel32 = load_dll("kernel32", use_last_error=True)
    global_memory_status = kernel32.GlobalMemoryStatusEx
    global_memory_status.argtypes = [ctypes.c_void_p]
    global_memory_status.restype = ctypes.c_int
    if not global_memory_status(ctypes.byref(status)):
        return None
    free = cast(int, status.ullAvailPhys)
    # Windows does not overcommit: the commit charge left is the ceiling.
    return Room(
        free,
        max(free, cast(int, status.ullAvailPageFile)),
        container=False,
        kills=False,
    )


def measure(platform: str | None = None) -> Room | None:
    """The memory free for an extraction now; None where it is unknown."""
    platform = sys.platform if platform is None else platform
    try:
        if platform == "win32":
            return _windows_room()
        if not platform.startswith("linux"):
            return None
        host, swap_free = _meminfo()
        if host is None:
            return None
        return host.tighter(_cgroup_room(swap_free))
    except (OSError, ValueError):
        return None


# --- One extraction at a time -----------------------------------------------


def describe(size: int) -> str:
    if size >= GiB:
        return size_text(size / GiB, "gib")
    return size_text(max(1, size // MiB), "mib", 0)


def budget_for(dictionary: int, found: Room | None) -> int | None:
    """The memory 7-Zip may take for an archive with this dictionary; None
    when the memory is unknown. Raises NotEnoughMemory when it cannot fit
    on one thread and running out would get it killed."""
    if found is None:
        return None
    need = dictionary + OVERHEAD
    if need > found.possible:
        if found.kills:
            needed, available = describe(need), describe(found.possible)
            raise NotEnoughMemory(
                msg(
                    "add.archive.memory_of_container",
                    needed=needed,
                    available=available,
                )
                if found.container
                else msg(
                    "add.archive.memory_of_machine",
                    needed=needed,
                    available=available,
                )
            )
        # Windows: one thread, and 7-Zip reports a failed allocation itself.
        return need
    reserve = max(_RESERVE_MIN, found.free // _RESERVE_SHARE)
    return max(need, found.free - reserve)


_TURN = threading.Lock()


@contextlib.contextmanager
def budget(
    dictionary: int,
    cancel: threading.Event | None,
    cancelled: Callable[[], BaseException],
    *,
    room: Callable[[], Room | None] | None = None,
) -> Generator[int | None]:
    """Wait for the extraction before this one to end, then yield this
    one's budget (see `budget_for`). Two extractions measuring the same free
    memory would each plan to use it."""
    while not _TURN.acquire(timeout=_POLL_SECONDS):
        if cancel is not None and cancel.is_set():
            raise cancelled()
    try:
        yield budget_for(dictionary, room() if room is not None else measure())
    finally:
        _TURN.release()
