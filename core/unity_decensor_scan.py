# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only pre-scan of a Windows Unity game for mosaic names.

The scan looks for names that the community decensor plugins match (shader,
material, object and type names) in three places:

- Unity serialized asset files (``level0``, ``sharedassets0.assets`` ...).
  Unity stores a string as a 4-byte little-endian length and the text, so a
  keyword hit counts only when its surrounding text carries that prefix.
- UnityFS bundles (``data.unity3d``, Addressables bundles). Only the blocks
  that hold serialized files are decompressed; texture, audio and video nodes
  (``.resS``, ``.resource``) are skipped.
- Game code (``Managed/Assembly-CSharp*.dll``, IL2CPP ``global-metadata.dat``),
  where identifiers are null-terminated.

Nothing is written. A bundle that cannot be read (an encrypted Addressables
bundle, an unknown compression) is counted, not raised.
"""

from __future__ import annotations

import lzma
import mmap
import os
import re
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from core.messages import msg

# The UniversalUnityDemosaics keyword list ("Mozaic search strings").
UUD_KEYWORDS: tuple[bytes, ...] = (
    b"mozaic",
    b"mosaic",
    b"mozaik",
    b"mosaik",
    b"pixelate",
    b"censor",
    b"cenzor",
    b"masaco",
)
# Extra SW_Decensor keywords (romaji and katakana "mosaic").
SW_ONLY_KEYWORDS: tuple[bytes, ...] = (
    b"moza",
    b"mosa",
    b"mozi",
    b"mosi",
    b"masa",
    "モザイク".encode(),
)
KEYWORDS: tuple[bytes, ...] = UUD_KEYWORDS + SW_ONLY_KEYWORDS

# Generic effects whose names hold a keyword but are no mosaic (lowercase).
IGNORED_PARTS: tuple[str, ...] = (
    "pixelsnap",
    "pixel_snap",
    "pixelperfect",
    "pixel perfect",  # i18n-ignore: words in names of files
    "pixel-perfect",
    "subpixelmorphological",
    "naninovel_transition_pixelate",
    "hidden/postprocessing/",
    "unityengine.rendering.postprocessing",
    "licensor",
    # Plain words that hold a short SW_Decensor keyword.
    "mosave",
    "mosize",
    "mozilla",
    "mozart",
    "osmosis",
)

NAME_CAP = 50
# Longer strings are texts (dialogue, licenses), not object names.
_MAX_NAME = 256
_TAIL = 2 * _MAX_NAME
_CHUNK = 32 * 1024 * 1024
# A single compressed block bigger than this is not decompressed in memory.
_MAX_BLOCK = 512 * 1024 * 1024

_MEDIA_NODE_SUFFIXES = (".ress", ".resource")
# Files that are never Unity serialized files or bundles.
_SKIP_SUFFIXES = frozenset(
    {
        ".ress",
        ".resource",
        ".dll",
        ".so",
        ".exe",
        ".pdb",
        ".mdb",
        ".json",
        ".info",
        ".config",
        ".txt",
        ".xml",
        ".csv",
        ".ini",
        ".log",
        ".png",
        ".jpg",
        ".jpeg",
        ".bmp",
        ".gif",
        ".tga",
        ".webp",
        ".ogg",
        ".wav",
        ".mp3",
        ".m4a",
        ".flac",
        ".mp4",
        ".webm",
        ".mov",
        ".avi",
        ".mkv",
        ".usm",
        ".acb",
        ".awb",
        ".bank",
        ".ttf",
        ".otf",
        ".hash",
        ".manifest",
    }
)
# Names a bundle in StreamingAssets usually has ("" = no suffix).
_BUNDLE_SUFFIXES = frozenset(
    {"", ".bundle", ".unity3d", ".ab", ".assets", ".assetbundle", ".unity"}
)
_SKIP_DIRS = frozenset({"managed", "il2cpp_data", "plugins", "monobleedingedge"})

_NAME = re.compile(rb"[\x20-\x7e\x80-\xff]+")
# Type, field and method names, also compiler-made ones like "<Name>k__BackingField".
_CODE_NAME = re.compile(rb"[A-Za-z_<\x80-\xff][A-Za-z0-9_<>`.$\x80-\xff-]*")


def _name_byte(value: int) -> bool:
    return 0x20 <= value <= 0x7E or value >= 0x80


def is_ignored(name: str) -> bool:
    lowered = name.lower()
    return any(part in lowered for part in IGNORED_PARTS)


def uud_matches(name: str) -> bool:
    """True when UniversalUnityDemosaics would match this name."""
    lowered = name.lower().encode("utf-8", errors="ignore")
    return any(key in lowered for key in UUD_KEYWORDS)


@dataclass
class ScanResult:
    asset_names: list[str] = field(default_factory=list[str])
    code_names: list[str] = field(default_factory=list[str])
    # Any found name (asset or code) that UniversalUnityDemosaics would match;
    # counted over every name, not only the capped lists.
    uud_keyword: bool = False
    live2d: bool = False
    unreadable_bundles: int = 0
    files_read: int = 0
    bytes_read: int = 0
    cancelled: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "asset_names": list(self.asset_names),
            "code_names": list(self.code_names),
            "uud_keyword": self.uud_keyword,
            "live2d": self.live2d,
            "unreadable_bundles": self.unreadable_bundles,
            "files_read": self.files_read,
            "bytes_read": self.bytes_read,
            "cancelled": self.cancelled,
        }


class _Names:
    """Deduplicated names with a cap; tracks UUD keyword hits over all names."""

    def __init__(self) -> None:
        self.found: set[str] = set()
        self.uud: bool = False
        self._seen: set[str] = set()

    def add(self, name: str) -> None:
        if name in self._seen:
            return
        if len(self._seen) < 10000:
            self._seen.add(name)
        if is_ignored(name):
            return
        if not self.uud and uud_matches(name):
            self.uud = True
        if len(self.found) < NAME_CAP:
            self.found.add(name)


class _Search:
    """Keyword search over a stream of chunks, with a tail carried across them."""

    def __init__(self, names: _Names, code: bool = False) -> None:
        self.names: _Names = names
        self.code: bool = code
        self.tail: bytes = b""
        self.bytes: int = 0

    def reset(self) -> None:
        self.tail = b""

    def feed(self, data: bytes) -> None:
        self.bytes += len(data)
        buffer = self.tail + data if self.tail else data
        low = buffer.lower()
        for key in KEYWORDS:
            at = low.find(key)
            while at != -1:
                if self.code:
                    self._code_hit(buffer, at, len(key))
                else:
                    self._unity_hit(buffer, at, len(key))
                at = low.find(key, at + 1)
        self.tail = buffer[-_TAIL:]

    def _unity_hit(self, buffer: bytes, at: int, size: int) -> None:
        start = at
        while start > 0 and at - start < _MAX_NAME and _name_byte(buffer[start - 1]):
            start -= 1
        if start < 4 or (start > 0 and _name_byte(buffer[start - 1])):
            return
        length = int.from_bytes(buffer[start - 4 : start], "little")
        end = start + length
        if length > _MAX_NAME or end < at + size or end > len(buffer):
            return
        text = buffer[start:end]
        if not _NAME.fullmatch(text):
            return
        try:
            self.names.add(text.decode("utf-8"))
        except UnicodeDecodeError:
            return

    def _code_hit(self, buffer: bytes, at: int, size: int) -> None:
        start = at
        while start > 0 and at - start < _MAX_NAME and _name_byte(buffer[start - 1]):
            start -= 1
        end = at + size
        while end < len(buffer) and end - at < _MAX_NAME and _name_byte(buffer[end]):
            end += 1
        # Identifiers in a .NET string heap or IL2CPP metadata end with NUL.
        if start == 0 or buffer[start - 1] != 0:
            return
        if end >= len(buffer) or buffer[end] != 0:
            return
        text = buffer[start:end]
        if not _CODE_NAME.fullmatch(text):
            return
        try:
            self.names.add(text.decode("utf-8"))
        except UnicodeDecodeError:
            return


class _Cancelled(Exception):
    pass


class BundleError(Exception):
    """The bundle cannot be read (encrypted, damaged or unknown compression)."""


def _cstr(data: bytes, at: int) -> tuple[bytes, int]:
    end = data.index(b"\x00", at)
    return data[at:end], end + 1


def _lzma_raw(data: bytes, size: int) -> bytes:
    if len(data) < 5:
        raise BundleError(msg("internal.unity_decensor_scan.lzma_block_too_short"))
    props = data[0]
    dict_size = struct.unpack_from("<I", data, 1)[0]
    lc, rest = props % 9, props // 9
    lp, pb = rest % 5, rest // 5
    decoder = lzma.LZMADecompressor(
        lzma.FORMAT_RAW,
        filters=[
            {
                "id": lzma.FILTER_LZMA1,
                "dict_size": dict_size,
                "lc": lc,
                "lp": lp,
                "pb": pb,
            }
        ],
    )
    return decoder.decompress(data[5:], size)


def _decompress(kind: int, data: bytes, size: int) -> bytes:
    import lz4.block

    if kind == 0:
        return data
    if size > _MAX_BLOCK:
        raise BundleError(msg("internal.unity_decensor_scan.block_too_large"))
    try:
        if kind == 1:
            out = _lzma_raw(data, size)
        elif kind in (2, 3):
            out = lz4.block.decompress(data, uncompressed_size=size)
        else:
            raise BundleError(
                msg("internal.unity_decensor_scan.unsupported_compression", kind=kind)
            )
    except (lzma.LZMAError, lz4.block.LZ4BlockError, ValueError) as exc:
        raise BundleError(str(exc)) from exc
    if len(out) != size:
        raise BundleError(msg("internal.unity_decensor_scan.block_size_mismatch"))
    return out


@dataclass(frozen=True)
class _Bundle:
    blocks: list[tuple[int, int, int]]  # (uncompressed, compressed, flags)
    wanted: list[tuple[int, int]]  # non-media node ranges in the data stream
    data_start: int


def _read_bundle_index(stream: _Reader) -> _Bundle:
    head = stream.read_at(0, 512)
    if not head.startswith(b"UnityFS\x00"):
        raise BundleError(msg("internal.unity_decensor_scan.not_unityfs_bundle"))
    try:
        version = struct.unpack_from(">I", head, 8)[0]
        _, at = _cstr(head, 12)
        _, at = _cstr(head, at)
        _size, packed, unpacked, flags = struct.unpack_from(">qIII", head, at)
    except (ValueError, struct.error) as exc:
        raise BundleError(
            msg("internal.unity_decensor_scan.damaged_bundle_header")
        ) from exc
    at += 20
    if version >= 7:
        at = (at + 15) & ~15
    if packed > 64 * 1024 * 1024 or unpacked > 256 * 1024 * 1024:
        raise BundleError(msg("internal.unity_decensor_scan.blocks_info_too_large"))
    info_at = stream.size - packed if flags & 0x80 else at
    raw = stream.read_at(info_at, packed)
    if len(raw) != packed:
        raise BundleError(msg("internal.unity_decensor_scan.truncated_blocks_info"))
    info = _decompress(flags & 0x3F, raw, unpacked)
    data_start = at if flags & 0x80 else at + packed
    if flags & 0x200:
        data_start = (data_start + 15) & ~15
    try:
        q = 16
        (count,) = struct.unpack_from(">i", info, q)
        q += 4
        if count < 0 or count > 10_000_000:
            raise BundleError(msg("internal.unity_decensor_scan.invalid_block_count"))
        blocks: list[tuple[int, int, int]] = []
        for _ in range(count):
            usize, csize, bflags = struct.unpack_from(">IIH", info, q)
            blocks.append((usize, csize, bflags))
            q += 10
        (nodes,) = struct.unpack_from(">i", info, q)
        q += 4
        if nodes < 0 or nodes > 10_000_000:
            raise BundleError(msg("internal.unity_decensor_scan.invalid_node_count"))
        wanted: list[tuple[int, int]] = []
        for _ in range(nodes):
            offset, size, _node_flags = struct.unpack_from(">qqI", info, q)
            path, q = _cstr(info, q + 20)
            if (
                not path.decode("utf-8", "replace")
                .lower()
                .endswith(_MEDIA_NODE_SUFFIXES)
            ):
                wanted.append((offset, offset + size))
    except (ValueError, struct.error) as exc:
        raise BundleError(
            msg("internal.unity_decensor_scan.damaged_blocks_info")
        ) from exc
    return _Bundle(blocks, wanted, data_start)


class _Reader:
    """Positioned reads from an open file."""

    def __init__(self, path: Path) -> None:
        self._file: BinaryIO = path.open("rb")
        self.size: int = os.fstat(self._file.fileno()).st_size

    def read_at(self, offset: int, size: int) -> bytes:
        _ = self._file.seek(offset)
        return self._file.read(size)

    def close(self) -> None:
        self._file.close()


def _overlaps(lo: int, hi: int, ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    return [(max(a, lo), min(b, hi)) for a, b in ranges if a < hi and b > lo]


def scan_bundle(path: Path, search: _Search, cancelled: Callable[[], bool]) -> None:
    """Search the serialized-file nodes of a UnityFS bundle; raise BundleError."""
    reader = _Reader(path)
    try:
        bundle = _read_bundle_index(reader)
        offset = bundle.data_start
        position = 0
        search.reset()
        for usize, csize, bflags in bundle.blocks:
            if cancelled():
                raise _Cancelled
            lo, hi = position, position + usize
            position = hi
            block_at = offset
            offset += csize
            parts = _overlaps(lo, hi, bundle.wanted)
            if not parts:
                search.reset()
                continue
            kind = bflags & 0x3F
            if kind == 0:
                # Stored blocks can be huge: read only the wanted ranges.
                for a, b in parts:
                    search.reset()
                    at = a
                    while at < b:
                        if cancelled():
                            raise _Cancelled
                        size = min(_CHUNK, b - at)
                        chunk = reader.read_at(block_at + (at - lo), size)
                        if len(chunk) != size:
                            raise BundleError(
                                msg(
                                    "internal.unity_decensor_scan.truncated_bundle_data"
                                )
                            )
                        search.feed(chunk)
                        at += size
                continue
            raw = reader.read_at(block_at, csize)
            if len(raw) != csize:
                raise BundleError(
                    msg("internal.unity_decensor_scan.truncated_bundle_data")
                )
            search.feed(_decompress(kind, raw, usize))
        if offset > reader.size:
            raise BundleError(msg("internal.unity_decensor_scan.truncated_bundle_data"))
    finally:
        reader.close()


def is_serialized_file(head: bytes, size: int) -> bool:
    """A Unity serialized file (asset file) header that matches the file size."""
    if len(head) < 48:
        return False
    version = struct.unpack_from(">I", head, 8)[0]
    if not 5 <= version <= 60:
        return False
    if version >= 22:
        return struct.unpack_from(">q", head, 24)[0] == size
    return struct.unpack_from(">I", head, 4)[0] == size


def _feed_file(
    path: Path, search: _Search, cancelled: Callable[[], bool], size: int
) -> None:
    search.reset()
    with path.open("rb") as stream:
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as view:
            at = 0
            while at < size:
                if cancelled():
                    raise _Cancelled
                search.feed(view[at : at + _CHUNK])
                at += _CHUNK


def _iter_asset_files(data: Path) -> Iterator[Path]:
    for current, dirs, files in os.walk(data):
        dirs[:] = sorted(
            d
            for d in dirs
            if d.lower() not in _SKIP_DIRS
            and not os.path.islink(os.path.join(current, d))
        )
        for name in sorted(files):
            if os.path.splitext(name)[1].lower() in _SKIP_SUFFIXES:
                continue
            path = Path(current) / name
            if path.is_symlink() or not path.is_file():
                continue
            yield path


def _code_files(data: Path) -> list[Path]:
    managed = data / "Managed"  # i18n-ignore: names of folders
    files = sorted(managed.glob("Assembly-CSharp*.dll")) if managed.is_dir() else []
    metadata = (
        data / "il2cpp_data" / "Metadata" / "global-metadata.dat"
    )  # i18n-ignore: names of folders
    if metadata.is_file():
        files.append(metadata)
    return [path for path in files if path.is_file() and not path.is_symlink()]


def scan(
    data_folder: str,
    progress: Callable[[int, int, str], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> ScanResult:
    """Scan a Unity ``<name>_Data`` folder; never writes."""
    is_cancelled = cancelled or (lambda: False)

    def no_progress(_done: int, _total: int, _current: str) -> None:
        pass

    report = progress or no_progress
    data = Path(data_folder)
    result = ScanResult()
    if not data.is_dir():
        return result
    managed = data / "Managed"  # i18n-ignore: name of a folder
    result.live2d = managed.is_dir() and any(managed.glob("Live2D*.dll"))
    assets = list(_iter_asset_files(data))
    code = _code_files(data)
    total = len(assets) + len(code)
    asset_names, code_names = _Names(), _Names()
    asset_search = _Search(asset_names)
    code_search = _Search(code_names, code=True)
    streaming = data / "StreamingAssets"
    done = 0
    try:
        for path in assets:
            if is_cancelled():
                raise _Cancelled
            relative = path.relative_to(data).as_posix()
            report(done, total, relative)
            done += 1
            try:
                size = path.stat().st_size
                if size < 20:
                    continue
                with path.open("rb") as stream:
                    head = stream.read(64)
                if head.startswith(b"UnityFS\x00"):
                    try:
                        scan_bundle(path, asset_search, is_cancelled)
                        result.files_read += 1
                    except BundleError:
                        result.unreadable_bundles += 1
                elif is_serialized_file(head, size):
                    _feed_file(path, asset_search, is_cancelled, size)
                    result.files_read += 1
                elif (
                    path.is_relative_to(streaming)
                    and path.suffix.lower() in _BUNDLE_SUFFIXES
                ):
                    result.unreadable_bundles += 1
            except OSError:
                continue
        for path in code:
            if is_cancelled():
                raise _Cancelled
            report(done, total, path.relative_to(data).as_posix())
            done += 1
            try:
                size = path.stat().st_size
                if size == 0:
                    continue
                _feed_file(path, code_search, is_cancelled, size)
                result.files_read += 1
                if not result.live2d:
                    result.live2d = _has_identifier(path, b"CubismModel")
            except OSError:
                continue
        report(done, total, "")
    except _Cancelled:
        result.cancelled = True
    result.asset_names = sorted(asset_names.found, key=str.lower)
    result.code_names = sorted(code_names.found, key=str.lower)
    result.uud_keyword = asset_names.uud or code_names.uud
    result.bytes_read = asset_search.bytes + code_search.bytes
    return result


def _has_identifier(path: Path, name: bytes) -> bool:
    needle = b"\x00" + name + b"\x00"
    with path.open("rb") as stream:
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as view:
            return view.find(needle) != -1
