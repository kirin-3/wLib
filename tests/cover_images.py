# SPDX-License-Identifier: GPL-3.0-or-later
"""Small cover files for the tests of cover copies."""

import base64
import struct
import zlib

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QColor, QImage, QImageWriter

# The parts before the picture data of 1280x720 files from avifenc.
AVIF_HEADER = base64.b64decode(
    "AAAAIGZ0eXBhdmlmAAAAAGF2aWZtaWYxbWlhZk1BMUEAAADrbWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAcGljdAAAAAAAAAAAAAAAAAAAAAAOcGl0bQAAAAAAAQAAAB5pbG9jAAAAAEQAAAEAAQAAAAEAAAETAAABCwAAAChpaW5mAAAAAAABAAAAGmluZmUCAAAAAAEAAGF2MDFDb2xvcgAAAABqaXBycAAAAEtpcGNvAAAAFGlzcGUAAAAAAAAFAAAAAtAAAAAQcGl4aQAAAAADCAgIAAAADGF2MUOBJQAAAAAAE2NvbHJuY2x4AAEAAgAGgAAAABdpcG1hAAAAAAAAAAEAAQQBAoME"
)
AVIF_ALPHA_HEADER = base64.b64decode(
    "AAAAIGZ0eXBhdmlmAAAAAGF2aWZtaWYxbWlhZk1BMUEAAAGGbWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAcGljdAAAAAAAAAAAAAAAAAAAAAAOcGl0bQAAAAAAAQAAACxpbG9jAAAAAEQAAAIAAQAAAAEAAAJGAAABCwACAAAAAQAAAa4AAACYAAAAQmlpbmYAAAAAAAIAAAAaaW5mZQIAAAAAAQAAYXYwMUNvbG9yAAAAABppbmZlAgAAAAACAABhdjAxQWxwaGEAAAAAGmlyZWYAAAAAAAAADmF1eGwAAgABAAEAAADDaXBycAAAAJ1pcGNvAAAAFGlzcGUAAAAAAAAFAAAAAtAAAAAQcGl4aQAAAAADCAgIAAAADGF2MUOBJQAAAAAAE2NvbHJuY2x4AAEAAgAGgAAAAA5waXhpAAAAAAEIAAAADGF2MUOBBRwAAAAAOGF1eEMAAAAAdXJuOm1wZWc6bXBlZ0I6Y2ljcDpzeXN0ZW1zOmF1eGlsaWFyeTphbHBoYQAAAAAeaXBtYQAAAAAAAAACAAEEAQKDBAACBAEFhgc="
)
AVIF_ROTATED_HEADER = base64.b64decode(
    "AAAAIGZ0eXBhdmlmAAAAAGF2aWZtaWYxbWlhZk1BMUEAAAD1bWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAcGljdAAAAAAAAAAAAAAAAAAAAAAOcGl0bQAAAAAAAQAAAB5pbG9jAAAAAEQAAAEAAQAAAAEAAAEdAAABCwAAAChpaW5mAAAAAAABAAAAGmluZmUCAAAAAAEAAGF2MDFDb2xvcgAAAAB0aXBycAAAAFRpcGNvAAAAFGlzcGUAAAAAAAAFAAAAAtAAAAAQcGl4aQAAAAADCAgIAAAADGF2MUOBJQAAAAAAE2NvbHJuY2x4AAEAAgAGgAAAAAlpcm90AQAAABhpcG1hAAAAAAAAAAEAAQUBAoMEhQ=="
)


def avif(width: int = 1280, height: int = 720, header: bytes = AVIF_HEADER) -> bytes:
    """An AVIF without picture data that says it has this size."""
    size = header.index(b"ispe") + 8
    return (
        header[:size]
        + struct.pack(">II", width, height)
        + header[size + 8 :]
        + struct.pack(">I", 12)
        + b"mdat\x00\x00\x00\x00"
    )


def picture(width: int, height: int, kind: str = "png", alpha: bool = False) -> bytes:
    """A blue picture whose top left corner is red (see-through with ``alpha``)."""
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 255, 0 if alpha else 255))
    corner = QColor(255, 0, 0)
    for y in range(height // 4):
        for x in range(width // 4):
            image.setPixelColor(x, y, corner)
    if not alpha:
        image = image.convertToFormat(QImage.Format.Format_RGB32)
    return encode(image, kind)


def encode(image: QImage, kind: str) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    _ = buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QImageWriter(buffer, kind.encode())
    writer.setQuality(90)
    assert writer.write(image), writer.errorString()
    buffer.close()
    return data.data()


def _exif(orientation: int) -> bytes:
    return b"MM\x00\x2a\x00\x00\x00\x08" + struct.pack(
        ">HHHIHHI", 1, 0x0112, 3, 1, orientation, 0, 0
    )


def turned_jpeg(data: bytes, orientation: int) -> bytes:
    exif = b"Exif\x00\x00" + _exif(orientation)
    return data[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + data[2:]


def turned_png(data: bytes, orientation: int) -> bytes:
    body = b"eXIf" + _exif(orientation)
    chunk = struct.pack(">I", len(body) - 4) + body
    return data[:33] + chunk + struct.pack(">I", zlib.crc32(body)) + data[33:]
