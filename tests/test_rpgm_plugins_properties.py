# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of editing an RPG Maker plugin list, checked with generated lists."""

from hypothesis import given
from hypothesis import strategies as st

from core.rpgm_plugins import (
    format_entry,
    inserted_text,
    parse_text,
    removed_text,
    switched_text,
)

entries = st.builds(
    format_entry,
    st.text(max_size=8),
    st.booleans(),
    st.text(max_size=8),
    st.dictionaries(st.text(max_size=4), st.text(max_size=6), max_size=2),
)


def _list_text(found: list[str], newline: str) -> str:
    lines = ["// Generated", "var $plugins =", "["]
    if found:
        lines.append(f",{newline}".join(found))
    return newline.join([*lines, "];", ""])


texts = st.builds(
    _list_text, st.lists(entries, max_size=4), st.sampled_from(("\n", "\r\n"))
)


@given(texts, entries)
def test_adding_and_removing_a_plugin_leaves_the_others(text, entry):
    before = parse_text(text)
    added = parse_text(inserted_text(before, entry))
    assert len(added.entries) == len(before.entries) + 1
    removed = parse_text(removed_text(added, len(before.entries)))
    assert removed.entries == before.entries


@given(texts)
def test_switching_a_plugin_twice_changes_nothing(text):
    before = parse_text(text)
    for index, entry in enumerate(before.entries):
        switched = parse_text(switched_text(before, index, not entry.enabled))
        assert [plugin.enabled for plugin in switched.entries] == [
            plugin.enabled != (at == index) for at, plugin in enumerate(before.entries)
        ]
        assert switched_text(switched, index, entry.enabled) == text
