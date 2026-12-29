# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared size and file type checks for local and remote artwork."""

import io
import os
from typing import BinaryIO

from core.messages import msg

MAX_COVER_SIZE = 20 * 1024 * 1024
MAX_TYPE_BOX_SIZE = 64 * 1024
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
