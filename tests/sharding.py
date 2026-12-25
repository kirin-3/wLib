# SPDX-License-Identifier: GPL-3.0-or-later
"""Split the test suite into parts that run on separate machines.

`pytest --shard 2/4` runs the second of four parts. The Windows CI jobs use it.
"""

import re
from collections.abc import Sequence


def parse_shard(value: str) -> tuple[int, int]:
    """Return (part, parts) of a value such as "2/4"; the first part is 1."""
    match = re.fullmatch(r"([1-9][0-9]*)/([1-9][0-9]*)", value)
    if match is None or int(match[1]) > int(match[2]):
        raise ValueError(f"{value!r} is not PART/PARTS, such as 2/4")
    return int(match[1]), int(match[2])


def shard_numbers(files: Sequence[str], parts: int) -> list[int]:
    """Return the part of each test, given the file of each collected test.

    A part is one run of neighbouring files with about the same number of
    tests. Files stay whole and in order, because a test can depend on what
    an earlier file left behind (threads, caches).
    """
    numbers: list[int] = []
    start = 0
    while start < len(files):
        end = start
        while end < len(files) and files[end] == files[start]:
            end += 1
        # The part that holds the middle test of this file.
        number = (start + end) * parts // (2 * len(files)) + 1
        numbers += [number] * (end - start)
        start = end
    return numbers
