# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared size and file type checks for local and remote artwork."""

import io
import os
from typing import BinaryIO, Literal
from collections.abc import Iterator

from core.messages import msg

MAX_COVER_SIZE = 20 * 1024 * 1024
MAX_TYPE_BOX_SIZE = 64 * 1024
# The part of an AVIF that describes its pictures, or the text parts of a PNG.
MAX_HEADER_SIZE = 1024 * 1024
UNSUPPORTED_IMAGE = msg("game.message.file_not_supported_image_jpeg_png")

COVER_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
    "avif": "image/avif",
}


def image_looks_complete(data: bytes) -> bool:
    """False for an image whose end is missing (a download cut off midway).

    Checks the end marker of the formats that have one; others pass."""
    try:
        kind = _image_type(data[:64])
    except ValueError:
        return True
    if kind == "jpg":
        # Some encoders append padding or metadata after the end marker.
        return b"\xff\xd9" in data[-1024:]
    if kind == "png":
        return b"IEND" in data[-16:]
    if kind == "gif":
        return data.rstrip(b"\x00").endswith(b"\x3b")
    if kind == "webp":
        return len(data) >= int.from_bytes(data[4:8], "little") + 8
    return True


def _image_type(header: bytes) -> str:
    if header.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "webp"
    if header[4:8] == b"ftyp":
        box_size = int.from_bytes(header[:4], "big")
        payload = 8
        if box_size == 1:
            box_size = int.from_bytes(header[8:16], "big")
            payload = 16
        if (
            box_size == len(header)
            and payload + 8 <= box_size <= MAX_TYPE_BOX_SIZE
            and (box_size - payload) % 4 == 0
        ):
            # The minor version between major and compatible brands is not a brand.
            brands = [header[payload : payload + 4]] + [
                header[i : i + 4] for i in range(payload + 8, box_size, 4)
            ]
            if any(brand in (b"avif", b"avis") for brand in brands):
                return "avif"
    raise ValueError(UNSUPPORTED_IMAGE)


def inspect_image(stream: BinaryIO) -> tuple[str, bytes]:
    """Read a bounded prefix once, shared by validation and byte-preserving copy."""
    source_size = (
        len(stream.getbuffer())
        if isinstance(stream, io.BytesIO)
        else os.fstat(stream.fileno()).st_size
    )
    if source_size > MAX_COVER_SIZE:
        raise ValueError(msg("game.screenshots.image_is_larger_than_20"))
    header = stream.read(12)
    if header[4:8] == b"ftyp":
        size = int.from_bytes(header[:4], "big")
        if size == 1:
            header += stream.read(4)
            if len(header) != 16:
                raise ValueError(UNSUPPORTED_IMAGE)
            size = int.from_bytes(header[8:16], "big")
        if not len(header) <= size <= min(source_size, MAX_TYPE_BOX_SIZE):
            raise ValueError(UNSUPPORTED_IMAGE)
        header += stream.read(size - len(header))
    return _image_type(header), header


def validate_image_bytes(data: bytes) -> str:
    """The extension of a supported image in ``data``; ValueError otherwise."""
    with io.BytesIO(data) as stream:
        extension, _ = inspect_image(stream)
    return extension


def _boxes(data: bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """(type, content start, content end) of each box in a part of an AVIF."""
    while start + 8 <= end:
        size = int.from_bytes(data[start : start + 4], "big")
        kind = data[start + 4 : start + 8]
        content = start + 8
        if size == 1:
            size = int.from_bytes(data[content : content + 8], "big")
            content += 8
        elif size == 0:
            size = end - start
        if size < content - start or start + size > end:
            return
        yield kind, content, start + size
        start += size


def _find_box(data: bytes, start: int, end: int, name: bytes) -> tuple[int, int] | None:
    for kind, content, stop in _boxes(data, start, end):
        if kind == name:
            return content, stop
    return None


def _read_avif_meta(stream: BinaryIO) -> bytes | None:
    """The content of the top-level ``meta`` box; None when missing or too large."""
    for _ in range(16):
        header = stream.read(8)
        if len(header) != 8:
            return None
        size = int.from_bytes(header[:4], "big")
        read = 8
        if size == 1:
            size = int.from_bytes(stream.read(8), "big")
            read = 16
        if header[4:8] == b"meta":
            length = size - read
            if size != 0 and not 4 <= length <= MAX_HEADER_SIZE:
                return None
            data = stream.read(MAX_HEADER_SIZE if size == 0 else length)
            return data if size == 0 or len(data) == length else None
        if size < read:
            return None
        _ = stream.seek(size - read, os.SEEK_CUR)
    return None


def avif_size(stream: BinaryIO) -> tuple[int, int] | None:
    """The width and height of an AVIF as it is shown, from its header only.

    The largest picture counts: tiles of a grid and thumbnails are smaller, and
    transparency has the same size. None when the header does not tell."""
    meta = _read_avif_meta(stream)
    if meta is None:
        return None
    properties = _find_box(meta, 4, len(meta), b"iprp")  # 4: version and flags
    entries = properties and _find_box(meta, *properties, b"ipco")
    if not entries:
        return None
    best = (0, 0)
    turned = False
    for kind, content, end in _boxes(meta, *entries):
        if kind == b"ispe" and end - content >= 12:
            width = int.from_bytes(meta[content + 4 : content + 8], "big")
            height = int.from_bytes(meta[content + 8 : content + 12], "big")
            best = max(best, (width, height), key=lambda size: size[0] * size[1])
        elif kind == b"irot" and end > content:
            # Quarter turns; an odd number swaps width and height.
            turned = bool(meta[content] & 1)
    width, height = best
    if not width or not height:
        return None
    return (height, width) if turned else (width, height)


def _exif_orientation(data: bytes) -> int:
    """The orientation (1 to 8) in EXIF data that starts at its TIFF header."""
    order: Literal["little", "big"]
    if data[:2] == b"II":
        order = "little"
    elif data[:2] == b"MM":
        order = "big"
    else:
        return 1
    start = int.from_bytes(data[4:8], order)
    count = int.from_bytes(data[start : start + 2], order)
    for at in range(start + 2, min(start + 2 + count * 12, len(data) - 11), 12):
        if int.from_bytes(data[at : at + 2], order) == 0x0112:
            value = int.from_bytes(data[at + 8 : at + 10], order)
            return value if 1 <= value <= 8 else 1
    return 1


def png_orientation(stream: BinaryIO) -> int:
    """The EXIF orientation (1 to 8) of a PNG. Browsers apply it, Qt does not."""
    if stream.read(8) != b"\x89PNG\r\n\x1a\n":
        return 1
    for _ in range(64):
        header = stream.read(8)
        length = int.from_bytes(header[:4], "big")
        if len(header) != 8 or header[4:] in (b"IDAT", b"IEND"):
            return 1
        if header[4:] == b"eXIf":
            return _exif_orientation(stream.read(min(length, MAX_HEADER_SIZE)))
        _ = stream.seek(length + 4, os.SEEK_CUR)  # the content and its checksum
    return 1
