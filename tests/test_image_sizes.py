# SPDX-License-Identifier: GPL-3.0-or-later
"""Sizes and rotations that wLib reads from the header of a cover file."""

import io
import os
import struct

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from core import image_validation
from core.image_validation import avif_size, png_orientation
from tests import cover_images as images


def size_of(data: bytes):
    return avif_size(io.BytesIO(data))


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (images.AVIF_HEADER, (1280, 720)),
        (images.AVIF_ALPHA_HEADER, (1280, 720)),
        (images.AVIF_ROTATED_HEADER, (720, 1280)),
    ],
    ids=["normal", "alpha", "rotated"],
)
def test_avif_size_as_shown(header, expected):
    assert size_of(header) == expected
    assert size_of(images.avif(header=header)) == expected


def test_half_turn_keeps_width_and_height():
    data = bytearray(images.AVIF_ROTATED_HEADER)
    data[data.index(b"irot") + 4] = 2
    assert size_of(bytes(data)) == (1280, 720)


def box(kind: bytes, content: bytes) -> bytes:
    return struct.pack(">I", 8 + len(content)) + kind + content


def ispe(width: int, height: int) -> bytes:
    return box(b"ispe", struct.pack(">III", 0, width, height))


def meta(properties: bytes) -> bytes:
    return box(b"meta", b"\0" * 4 + box(b"iprp", box(b"ipco", properties)))


def test_the_largest_picture_counts_and_boxes_before_it_are_skipped():
    tiles = ispe(512, 512) + ispe(1920, 1080) + ispe(160, 90)
    data = box(b"ftyp", b"avif") + box(b"mdat", b"x" * 5000) + meta(tiles)
    assert size_of(data) == (1920, 1080)
    # A box that runs to the end of the file.
    open_end = bytearray(data)
    open_end[-len(meta(tiles)) : -len(meta(tiles)) + 4] = b"\0" * 4
    assert size_of(bytes(open_end)) == (1920, 1080)


def test_files_without_a_size():
    full = images.AVIF_HEADER
    for end in range(0, len(full), 7):
        assert size_of(full[:end]) is None
    assert size_of(full.replace(b"ispe", b"free")) is None
    assert size_of(images.avif(0, 0)) is None
    assert size_of(b"\0" * 400) is None
    assert size_of(b"\0\0\0\x01meta" + b"\xff" * 8) is None


def test_a_huge_header_is_not_read(monkeypatch):
    monkeypatch.setattr(image_validation, "MAX_HEADER_SIZE", 100)
    assert size_of(images.AVIF_HEADER) is None


def test_png_orientation():
    plain = images.picture(8, 8)
    assert png_orientation(io.BytesIO(plain)) == 1
    for value in range(1, 9):
        assert png_orientation(io.BytesIO(images.turned_png(plain, value))) == value
    assert png_orientation(io.BytesIO(images.turned_png(plain, 99))) == 1
    assert png_orientation(io.BytesIO(images.turned_png(plain, 6)[:50])) == 1
    assert png_orientation(io.BytesIO(b"GIF89a")) == 1
