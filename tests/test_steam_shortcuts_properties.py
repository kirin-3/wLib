# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of Steam's shortcut file, checked with generated files."""

from hypothesis import given
from hypothesis import strategies as st

from core.steam_shortcuts import read_vdf, write_vdf

# Any bytes without NUL: Steam keeps names that are not valid UTF-8.
texts = st.binary(max_size=12).map(
    lambda raw: raw.replace(b"\0", b"").decode("utf-8", "surrogateescape")
)
values = st.recursive(
    texts | st.integers(0, 2**32 - 1),
    lambda children: st.dictionaries(texts, children, max_size=4),
    max_leaves=10,
)


@given(st.dictionaries(texts, values, max_size=4))
def test_written_shortcuts_read_back_the_same(shortcuts):
    assert read_vdf(write_vdf(shortcuts)) == shortcuts


@given(st.binary(max_size=60))
def test_a_file_is_refused_or_written_back_unchanged(data):
    try:
        shortcuts = read_vdf(data)
    except ValueError:
        return
    assert write_vdf(shortcuts) == data
