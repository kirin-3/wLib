# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of splitting a Windows command line, checked with generated arguments."""

import subprocess

from hypothesis import given
from hypothesis import strategies as st

from core.launch_commands import split_windows

programs = st.from_regex(r"[A-Za-z:\\ ]{0,11}[A-Za-z]", fullmatch=True)
# Quotes and backslashes have their own rules, so they come up often.
arguments = st.text('ab "\\\t', max_size=8) | st.text(
    st.characters(exclude_characters="\n\r\0", codec="utf-8"), max_size=8
)


@given(programs, st.lists(arguments, max_size=5))
def test_splitting_undoes_quoting(program, rest):
    line = f'"{program}" {subprocess.list2cmdline(rest)}'
    assert split_windows(line) == [program, *rest]
