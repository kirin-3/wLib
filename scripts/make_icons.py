#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Make every icon file from the two drawings: icon.svg, and packaging/icon-small.svg for 32 pixels and less.

Needs rsvg-convert (librsvg). The sidebar of the Classic style has its own files (ui/public/icon*.svg), which stay.
After a change also raise "version" in extension/manifest.json: browsers get new extension files only with a new version.
"""

import shutil
import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FULL = ROOT / "icon.svg"
SMALL = ROOT / "packaging" / "icon-small.svg"
SMALL_LIMIT = 32
WINDOWS_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def png(size: int, drawing: Path | None = None) -> bytes:
    source = drawing or (SMALL if size <= SMALL_LIMIT else FULL)
    return subprocess.run(
        ["rsvg-convert", "-w", str(size), "-h", str(size), str(source)],
        check=True,
        capture_output=True,
    ).stdout


def ico(sizes: tuple[int, ...]) -> bytes:
    """A Windows icon that holds one PNG for each size."""
    images = [png(size) for size in sizes]
    entries = b""
    offset = 6 + 16 * len(images)
    for size, image in zip(sizes, images, strict=True):
        side = size % 256  # 0 means 256
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    return struct.pack("<HHH", 0, 1, len(images)) + entries + b"".join(images)


def main() -> None:
    extension = ROOT / "extension"
    files = {
        # The window, the desktop entry and Steam.
        ROOT / "wlib.png": png(256),
        # The tray scales this one down (core/tray.py).
        ROOT / "wlib-tray.png": png(128, SMALL),
        ROOT / "packaging" / "windows" / "wlib.ico": ico(WINDOWS_SIZES),
        # The toolbar shows 16 or 32 pixels, on some screens more.
        extension / "icon-16.png": png(16),
        extension / "icon-32.png": png(32),
        extension / "icon-48.png": png(48, SMALL),
        extension / "icon-128.png": png(128),
    }
    for path, content in files.items():
        _ = path.write_bytes(content)
    # The box on the forums shows it at 18 to 28 pixels.
    _ = shutil.copyfile(SMALL, extension / "icon.svg")


if __name__ == "__main__":
    main()
