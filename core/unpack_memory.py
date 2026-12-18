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

`budget()` measures the memory that is free, refuses an archive that cannot
fit before anything is unpacked, and returns the budget to hand 7-Zip as
`-mmemuse` (7-Zip 21.06 and later) or as a thread count (18.00 to 21.05).
7-Zip then uses fewer threads, or one, which needs little more than the
dictionary. Extractions in this process share the memory through a gate:
one that would not fit next to the others waits for them.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import threading
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass
from typing import cast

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
# 7-Zip's multithreaded LZMA2 decoder: per thread, an output block, an
# input block a 16th larger, and small buffers.
_MIN_BLOCK = MiB
_MAX_BLOCK = 256 * MiB
_THREAD_EXTRA = (1 << 18) + (1 << 16)
# -mmemuse arrived in 7-Zip 21.06; multithreaded 7z decoding in 18.00.
_MEMUSE_VERSION = (21, 6)
_MT_DECODE_VERSION = (18, 0)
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


def window_size(listing: str) -> int:
    """The largest dictionary as written, without the cap of the data it
    unpacks: what 7-Zip sizes each decoding thread's blocks from."""
    header, members = _records(listing)
    return max(_record_memory(record)[0] for record in [header, *members])


def seven_zip_version(listing: str) -> tuple[int, int] | None:
    match = _VERSION_RE.search(listing)
    return (int(match[1]), int(match[2])) if match else None


def is_7z_archive(listing: str) -> bool:
    """Only 7z (and xz) archives are decoded on several threads."""
    kinds: list[str] = _TYPE_RE.findall(listing)
    return any(kind.strip().lower() in ("7z", "xz") for kind in kinds)


def _thread_cost(dictionary: int) -> int:
    """What 7-Zip's multithreaded LZMA2 decoder holds for each thread."""
    block = min(max(dictionary * 4, _MIN_BLOCK), _MAX_BLOCK)
    block = max(block, dictionary)
    block = (block + _MIN_BLOCK - 1) // _MIN_BLOCK * _MIN_BLOCK
    return block + block + block // 16 + _THREAD_EXTRA


def estimated_use(dictionary: int, window: int, budget: int, cpus: int) -> int:
    """About what 7-Zip will take with this budget: the threads that fit,
    or one thread on the dictionary alone."""
    single = dictionary + OVERHEAD
    cost = _thread_cost(max(window, dictionary))
    threads = min(cpus, budget // cost)
    if threads <= 1:
        return single
    return max(single, threads * cost + OVERHEAD)


def seven_zip_switches(
    version: tuple[int, int] | None, window: int, budget: int, cpus: int
) -> list[str]:
    """`-mmemuse` where 7-Zip has it; a thread count for 18.00 to 21.05;
    nothing for older builds, which decode on one thread."""
    if version is None or version < _MT_DECODE_VERSION:
        return []
    if version >= _MEMUSE_VERSION:
        return [f"-mmemuse={max(1, budget // MiB)}m"]
    threads = max(1, min(cpus, budget // _thread_cost(window)))
    return [] if threads >= cpus else [f"-mmt={threads}"]


# --- What this machine can give --------------------------------------------


@dataclass(frozen=True)
class Room:
    """Memory an extraction can use now."""

    free: int  # RAM, counting cache the kernel can drop
    possible: int  # free plus free swap
    container: bool  # a cgroup limit is the tighter bound

    def tighter(self, other: Room | None) -> Room:
        if other is None or other.possible >= self.possible:
            return self
        return other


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


def _zfs_arc(path: str = "/proc/spl/kstat/zfs/arcstats") -> int:
    """What ZFS's cache would give back: the kernel counts it as used, not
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
    counts the page cache the kernel can drop."""
    values: dict[str, int] = {}
    for line in (_read(path) or "").splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[name] = int(parts[0]) * 1024
    if "MemAvailable" not in values:
        return None, 0
    swap = values.get("SwapFree", 0)
    free = values["MemAvailable"] + _zfs_arc(arcstats)
    return Room(free, free + swap, container=False), swap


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
            both = _number(_read(os.path.join(folder, "memory.memsw.limit_in_bytes")))
            both_used = _number(
                _read(os.path.join(folder, "memory.memsw.usage_in_bytes"))
            )
            swap_room = swap_free
            if limit is not None and both is not None and both_used is not None:
                # memsw counts memory and swap together.
                swap_room = max(0, (both - both_used) - (limit - (used or 0)))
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
    return Room(free, max(free, cast(int, status.ullAvailPageFile)), container=False)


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


# --- Sharing it between extractions ----------------------------------------


def describe(size: int) -> str:
    if size >= GiB:
        return f"{size / GiB:.1f} GiB"
    return f"{max(1, size // MiB)} MiB"


class _Gate:
    def __init__(self) -> None:
        self._changed: threading.Condition = threading.Condition()
        self._held: dict[int, int] = {}
        self._next: int = 0

    @contextlib.contextmanager
    def budget(
        self,
        dictionary: int,
        cancel: threading.Event | None,
        cancelled: Callable[[], BaseException],
        *,
        window: int = 0,
        threads: int = 1,
        room: Callable[[], Room | None] | None = None,
    ) -> Generator[int | None]:
        """Yield the memory budget for one extraction, waiting while other
        extractions hold what it needs; None when no limit is known.

        ``threads`` is how many the tool may decode on (7-Zip on a 7z
        archive), ``window`` the dictionary that sizes their blocks."""
        need = dictionary + OVERHEAD
        with self._changed:
            while True:
                found = room() if room is not None else measure()
                others = sum(self._held.values())
                if found is None:
                    budget, use = None, need
                    break
                # Other extractions may not have taken all of theirs yet.
                spare = found.possible - others
                if need <= spare:
                    if others:
                        # Next to others, one thread: the least it needs.
                        budget = need
                    else:
                        reserve = max(_RESERVE_MIN, found.free // _RESERVE_SHARE)
                        budget = max(need, found.free - reserve)
                    use = estimated_use(dictionary, window, budget, threads)
                    break
                if not others:
                    where = (
                        "this container can give"
                        if found.container
                        else "this machine has free"
                    )
                    raise NotEnoughMemory(
                        f"it needs about {describe(need)} of memory, and {where} "
                        + f"about {describe(found.possible)}, swap included"
                    )
                if cancel is not None and cancel.is_set():
                    raise cancelled()
                _ = self._changed.wait(_POLL_SECONDS)
            key = self._next
            self._next += 1
            self._held[key] = use
        try:
            yield budget
        finally:
            with self._changed:
                del self._held[key]
                self._changed.notify_all()


GATE = _Gate()
