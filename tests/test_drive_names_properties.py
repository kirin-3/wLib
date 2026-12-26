# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the file names on Windows and FAT drives, checked with generated names."""

import re

from hypothesis import given
from hypothesis import strategies as st

from core.drive_names import NameMapper, windows_safe_part

# Few characters, so that names often collide: letters that differ only in
# case, characters Windows refuses, and the parts of reserved and numbered names.
names = st.text('aAß.  <:"|?*()12CONnul\0', min_size=1, max_size=8)
paths = st.lists(names, min_size=1, max_size=3).map("/".join)


@given(names)
def test_a_name_becomes_safe_once(name):
    safe = windows_safe_part(name)
    assert safe not in ("", ".", "..")
    assert not re.search(r'[<>:"/\\|?*\x00-\x1f]', safe)
    assert not safe.endswith((".", " "))
    assert windows_safe_part(safe) == safe


@given(st.lists(paths, max_size=8))
def test_two_files_never_get_one_name(files):
    mapper = NameMapper()
    mapped: dict[tuple[str, ...], str] = {}
    for path in files:
        parts = tuple(part for part in path.split("/") if part != ".")
        if parts and parts not in mapped:
            mapped[parts] = mapper.map(path)
    results = [path.casefold() for path in mapped.values()]
    assert len(set(results)) == len(results)
    folders = {
        "/".join(parts[:end])
        for path in results
        if (parts := path.split("/"))
        for end in range(1, len(parts))
    }
    assert not folders & set(results)
    for path in mapped.values():
        assert all(windows_safe_part(part) == part for part in path.split("/"))
