# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a core patch: the new decompressed snapshot as copies from the one
published before it plus literal bytes, xz-compressed.

The builder keeps the decompressed core of the live manifest (the "base")
in its work folder. A patch goes out only when that base is the live core,
both cores have a supported schema, replaying the patch with the app's own
decoder gives the new core byte for byte, and the patch is clearly smaller
than the full snapshot. Otherwise the manifest carries the full snapshot only.
"""

import hashlib
import json
import logging
import lzma
import mmap
import os
import re
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, cast

from core.catalog_format import (
    CORE_PATCH_MAX_OP,
    META_SCHEMA_VERSION,
    PATCH_OP_END,
    SCHEMA_VERSION,
    CorePatchError,
    apply_core_patch,
    core_patch_copy,
    core_patch_header,
    core_patch_literal,
    core_patch_name,
)

from .config import XZ_PRESET

log = logging.getLogger("catalog_server.core_patch")

# Publish a patch only when it saves at least this share of the full download.
MIN_PATCH_SAVING = 0.2
# Give up on a patch that takes longer than this to build (the full
# snapshot still publishes).
PATCH_BUILD_SECONDS = 600.0
# Content-defined chunks: a boundary follows each match of `_BOUNDARY`
# (two bytes from fixed pseudo-random byte sets), so an insertion moves the
# boundaries after it with the bytes and unchanged runs still match.
MIN_CHUNK = 256
MAX_CHUNK = 4096
# Tuned on the 249 MB core of 2026-12-18: about 500-byte chunks.
_SET_A = bytes(range(1, 256, 7))
_SET_B = bytes(range(7, 256, 9))
_BOUNDARY = re.compile(
    b"[" + re.escape(_SET_A) + b"][" + re.escape(_SET_B) + b"]", re.DOTALL
)
BASE_DIR = "core-base"
BASE_FILE = "core.sqlite"
BASE_RECORD = "core.json"
_CHUNK_READ = 1024 * 1024


@dataclass(frozen=True)
class BaseCore:
    """The decompressed core of a published snapshot, kept by the builder."""

    path: str
    snapshot_key: str
    core_sha256: str
    sha256: str
    size: int


@dataclass(frozen=True)
class CorePatch:
    path: str
    name: str
    size: int
    sha256: str
    uncompressed_size: int
    base_snapshot_key: str
    base_core_sha256: str
    base_sha256: str
    base_size: int
    target_core_sha256: str
    target_sha256: str
    target_size: int


class _TooSlow(Exception):
    pass


def file_sha256(path: str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK_READ):
            hasher.update(chunk)
    return hasher.hexdigest()


def chunk_bounds(data: mmap.mmap | bytes) -> Iterator[tuple[int, int]]:
    """Content-defined chunks of MIN_CHUNK..MAX_CHUNK bytes (the last may be
    shorter) that cover `data` in order."""
    start = 0
    size = len(data)
    for match in _BOUNDARY.finditer(data):
        end = match.end()
        while end - start > MAX_CHUNK:
            yield start, start + MAX_CHUNK
            start += MAX_CHUNK
        if end - start >= MIN_CHUNK:
            yield start, end
            start = end
    while size - start > MAX_CHUNK:
        yield start, start + MAX_CHUNK
        start += MAX_CHUNK
    if start < size:
        yield start, size


def _common_prefix(
    a: mmap.mmap | bytes, a_at: int, b: mmap.mmap | bytes, b_at: int, limit: int
) -> int:
    """Length of the common run of a[a_at:] and b[b_at:], at most `limit`
    (binary search over slice comparisons, which run in C)."""
    low, high = 0, limit
    while low < high:
        mid = (low + high + 1) // 2
        if a[a_at : a_at + mid] == b[b_at : b_at + mid]:
            low = mid
        else:
            high = mid - 1
    return low


def _common_suffix(
    a: mmap.mmap | bytes, a_end: int, b: mmap.mmap | bytes, b_end: int, limit: int
) -> int:
    low, high = 0, limit
    while low < high:
        mid = (low + high + 1) // 2
        if a[a_end - mid : a_end] == b[b_end - mid : b_end]:
            low = mid
        else:
            high = mid - 1
    return low


def plan_ops(
    base: mmap.mmap | bytes,
    target: mmap.mmap | bytes,
    *,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> list[tuple[int, int, int]]:
    """Target-ordered ranges `(target_start, target_end, base_start)`;
    `base_start` is -1 for literal bytes. Together they cover the target."""
    index: dict[int, int] = {}
    for count, (start, end) in enumerate(chunk_bounds(base)):
        _ = index.setdefault(hash(base[start:end]), start)
        if deadline is not None and count % 4096 == 0 and clock() > deadline:
            raise _TooSlow
    ops: list[tuple[int, int, int]] = []

    def add_literal(start: int, end: int) -> None:
        if start >= end:
            return
        if ops and ops[-1][2] < 0 and ops[-1][1] == start:
            ops[-1] = (ops[-1][0], end, -1)
        else:
            ops.append((start, end, -1))

    def add_copy(start: int, end: int, at: int) -> None:
        if ops and ops[-1][2] >= 0 and ops[-1][1] == start:
            last = ops[-1]
            if last[2] + (last[1] - last[0]) == at:
                ops[-1] = (last[0], end, last[2])
                return
        ops.append((start, end, at))

    base_size = len(base)
    for count, (start, end) in enumerate(chunk_bounds(target)):
        if deadline is not None and count % 4096 == 0 and clock() > deadline:
            raise _TooSlow
        piece = target[start:end]
        at = index.get(hash(piece))
        if at is not None and base[at : at + (end - start)] == piece:
            # Grow the copy back into the literal bytes just before it.
            if ops and ops[-1][2] < 0:
                lit_start = ops[-1][0]
                back = _common_suffix(
                    base, at, target, start, min(at, start - lit_start)
                )
                if back:
                    if lit_start == start - back:
                        _ = ops.pop()
                    else:
                        ops[-1] = (lit_start, start - back, -1)
                    start -= back
                    at -= back
            add_copy(start, end, at)
            continue
        # Grow the copy before it forward into these bytes.
        if ops and ops[-1][2] >= 0 and ops[-1][1] == start:
            last = ops[-1]
            base_end = last[2] + (last[1] - last[0])
            ahead = _common_prefix(
                base, base_end, target, start, min(end - start, base_size - base_end)
            )
            if ahead:
                ops[-1] = (last[0], start + ahead, last[2])
                start += ahead
        add_literal(start, end)
    return ops


def write_patch(
    base: mmap.mmap | bytes,
    target: mmap.mmap | bytes,
    ops: list[tuple[int, int, int]],
    out_path: str,
    *,
    base_sha256: str,
    target_sha256: str,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[int, str, int]:
    """Write the compressed patch; return its size, SHA-256 and decoded length."""
    compressor = lzma.LZMACompressor(format=lzma.FORMAT_XZ, preset=XZ_PRESET)
    hasher = hashlib.sha256()
    size = 0
    decoded = 0
    with open(out_path, "wb") as handle:

        def emit(data: bytes | mmap.mmap) -> None:
            nonlocal size, decoded
            if deadline is not None and clock() > deadline:
                raise _TooSlow
            decoded += len(data)
            out = compressor.compress(data)
            if out:
                hasher.update(out)
                size += len(out)
                _ = handle.write(out)

        emit(core_patch_header(len(base), len(target), base_sha256, target_sha256))
        for start, end, at in ops:
            while start < end:
                length = min(end - start, CORE_PATCH_MAX_OP)
                if at >= 0:
                    emit(core_patch_copy(at, length))
                    at += length
                else:
                    emit(core_patch_literal(length))
                    emit(target[start : start + length])
                start += length
        emit(PATCH_OP_END)
        out = compressor.flush()
        hasher.update(out)
        size += len(out)
        _ = handle.write(out)
    return size, hasher.hexdigest(), decoded


class _CompareSink:
    """Compare replayed bytes with the target file as they arrive."""

    def __init__(self, path: str) -> None:
        self._handle: BinaryIO = open(path, "rb")  # noqa: SIM115 - closed by close()
        self.same: bool = True

    def write(self, data: bytes) -> int:
        if self.same and self._handle.read(len(data)) != data:
            self.same = False
        return len(data)

    def close(self) -> None:
        if self.same and self._handle.read(1):
            self.same = False
        self._handle.close()


def replay_matches(
    patch_path: str,
    base_path: str,
    target_path: str,
    *,
    base_sha256: str,
    target_sha256: str,
    decoded_size: int,
) -> bool:
    """Apply the patch with the app's decoder; True when the result equals
    the target byte for byte."""
    sink = _CompareSink(target_path)
    try:
        with open(base_path, "rb") as base, open(patch_path, "rb") as patch:
            _ = apply_core_patch(
                base,
                patch,
                sink,
                base_size=os.path.getsize(base_path),
                base_sha256=base_sha256,
                target_size=os.path.getsize(target_path),
                target_sha256=target_sha256,
                decoded_size=decoded_size,
            )
    except (CorePatchError, OSError):
        sink.close()
        return False
    sink.close()
    return sink.same


def schema_version(path: str) -> int | None:
    try:
        conn = sqlite3.connect(
            f"{Path(os.path.abspath(path)).as_uri()}?mode=ro", uri=True
        )
        try:
            row = cast(
                tuple[object] | None,
                conn.execute(
                    "SELECT value FROM meta WHERE key = ?", (META_SCHEMA_VERSION,)
                ).fetchone(),
            )
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if row is None or not str(row[0]).isdigit():
        return None
    return int(str(row[0]))


def load_base(work_dir: str) -> BaseCore | None:
    """The kept base core, when its record is complete and its file matches."""
    folder = os.path.join(work_dir, BASE_DIR)
    try:
        with open(os.path.join(folder, BASE_RECORD), encoding="utf-8") as handle:
            record = cast(object, json.load(handle))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    data = cast(dict[str, object], record)
    key, core, digest, size = (
        data.get("snapshot_key"),
        data.get("core_sha256"),
        data.get("sha256"),
        data.get("size"),
    )
    path = os.path.join(folder, BASE_FILE)
    if not (
        isinstance(key, str)
        and isinstance(core, str)
        and isinstance(digest, str)
        and isinstance(size, int)
    ):
        return None
    try:
        if os.path.getsize(path) != size:
            return None
    except OSError:
        return None
    return BaseCore(path, key, core, digest, size)


def keep_base(
    work_dir: str, raw_path: str, snapshot_key: str, core_sha256: str, sha256: str
) -> None:
    """Make `raw_path` (moved, not copied) the base for the next patch."""
    folder = os.path.join(work_dir, BASE_DIR)
    os.makedirs(folder, exist_ok=True)
    record_path = os.path.join(folder, BASE_RECORD)
    # The record goes first: a base file without a valid record is never used.
    try:
        os.remove(record_path)
    except FileNotFoundError:
        pass
    os.replace(raw_path, os.path.join(folder, BASE_FILE))
    record = {
        "snapshot_key": snapshot_key,
        "core_sha256": core_sha256,
        "sha256": sha256,
        "size": os.path.getsize(os.path.join(folder, BASE_FILE)),
    }
    tmp = record_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(record, handle)
    os.replace(tmp, record_path)


def drop_base(work_dir: str) -> None:
    shutil.rmtree(os.path.join(work_dir, BASE_DIR), ignore_errors=True)


def build_core_patch(
    base: BaseCore | None,
    live_core: tuple[str, str] | None,
    *,
    target_path: str,
    target_core_sha256: str,
    target_sha256: str,
    full_size: int,
    out_dir: str,
    budget: float = PATCH_BUILD_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> CorePatch | None:
    """A verified patch from the base to the target, or None with the
    reason logged. Never raises for a patch problem: the full snapshot
    always publishes."""
    reason = _patch_refusal(base, live_core, target_path)
    if reason or base is None:
        log.info("no core patch: %s", reason)
        return None
    os.makedirs(out_dir, exist_ok=True)
    tmp = os.path.join(out_dir, "core.tmp.patch.xz")
    began = clock()
    try:
        with (
            open(base.path, "rb") as base_file,
            open(target_path, "rb") as target_file,
            mmap.mmap(base_file.fileno(), 0, access=mmap.ACCESS_READ) as base_map,
            mmap.mmap(target_file.fileno(), 0, access=mmap.ACCESS_READ) as target_map,
        ):
            ops = plan_ops(base_map, target_map, deadline=began + budget, clock=clock)
            size, digest, decoded = write_patch(
                base_map,
                target_map,
                ops,
                tmp,
                base_sha256=base.sha256,
                target_sha256=target_sha256,
                deadline=began + budget,
                clock=clock,
            )
            if clock() > began + budget:
                raise _TooSlow
    except _TooSlow:
        log.warning("no core patch: building it took over %.0f s", budget)
        _remove(tmp)
        return None
    except (OSError, ValueError) as exc:
        log.warning("no core patch: %s", exc)
        _remove(tmp)
        return None
    if size >= full_size * (1 - MIN_PATCH_SAVING):
        log.info("no core patch: %d bytes saves too little against %d", size, full_size)
        _remove(tmp)
        return None
    if not replay_matches(
        tmp,
        base.path,
        target_path,
        base_sha256=base.sha256,
        target_sha256=target_sha256,
        decoded_size=decoded,
    ):
        log.error("no core patch: its replay does not give the new core")
        _remove(tmp)
        return None
    if clock() > began + budget:
        log.warning("no core patch: replay exceeded the build budget")
        _remove(tmp)
        return None
    name = core_patch_name(digest)
    path = os.path.join(out_dir, name)
    os.replace(tmp, path)
    log.info(
        "core patch %s: %d bytes for a %d byte snapshot (%.1f s)",
        name,
        size,
        full_size,
        clock() - began,
    )
    return CorePatch(
        path=path,
        name=name,
        size=size,
        sha256=digest,
        uncompressed_size=decoded,
        base_snapshot_key=base.snapshot_key,
        base_core_sha256=base.core_sha256,
        base_sha256=base.sha256,
        base_size=base.size,
        target_core_sha256=target_core_sha256,
        target_sha256=target_sha256,
        target_size=os.path.getsize(target_path),
    )


def _patch_refusal(
    base: BaseCore | None, live_core: tuple[str, str] | None, target_path: str
) -> str:
    """`live_core` is the live manifest's (snapshot key, snapshot SHA-256)."""
    if base is None:
        return "no base core is kept"
    if live_core is None or (base.snapshot_key, base.core_sha256) != live_core:
        return "the kept base is not the live core"
    try:
        if file_sha256(base.path) != base.sha256:
            return "the kept base core changed on disk"
    except OSError:
        return "the kept base core cannot be read"
    if schema_version(base.path) != SCHEMA_VERSION:
        return "the base core has an unsupported schema"
    if schema_version(target_path) != SCHEMA_VERSION:
        return "the new core has an unsupported schema"
    return ""


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
