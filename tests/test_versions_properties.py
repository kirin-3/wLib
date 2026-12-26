# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the version comparison, checked with generated versions."""

import re

from hypothesis import given
from hypothesis import strategies as st

from core.versions import compare_versions, has_update, same_version

# What can stand between two numbers of a version; the dot has its own meaning.
MARKS = ("-", "_", "/", ":", " ", " - ", " (", ") [")


@st.composite
def digits_cut_twice(draw: st.DrawFn) -> tuple[str, str]:
    """The same digits, split into numbers in two ways.

    Two random versions almost never look alike, so they would miss a mix-up
    such as "1-12" and "11-2".
    """
    digits = draw(st.text("012", min_size=2, max_size=5))
    gaps = len(digits) - 1
    marks = st.lists(st.sampled_from(("", ".", *MARKS)), min_size=gaps, max_size=gaps)

    def cut(chosen: list[str]) -> str:
        pairs = zip(chosen, digits[1:], strict=True)
        return digits[0] + "".join(mark + digit for mark, digit in pairs)

    return cut(draw(marks)), cut(draw(marks))


@given(digits_cut_twice())
def test_other_numbers_are_an_update(versions):
    first, second = versions
    if re.findall(r"\d+", first) != re.findall(r"\d+", second):
        assert not same_version(first, second)
        assert has_update(first, second) or has_update(second, first)


@given(
    st.lists(st.tuples(st.integers(0, 99), *[st.sampled_from(MARKS)] * 2), min_size=1),
    st.integers(0, 99),
)
def test_other_marks_are_the_same_version(parts, last):
    first = "".join(f"{number}{mark}" for number, mark, _ in parts) + str(last)
    second = "".join(f"{number}{mark}" for number, _, mark in parts) + str(last)
    assert same_version(first, second)
    assert not has_update(first, second)


# Easy to confuse, and longer than Python turns into an int.
NUMBERS = ("0", "1", "01", "5", "05", "50", "9", "10", "9" * 5000, "1" + "0" * 5000)
orderable_versions = st.builds(
    lambda start, numbers, end: start + ".".join(numbers) + end,
    st.sampled_from(("", "v")),
    st.lists(st.sampled_from(NUMBERS), min_size=1, max_size=3),
    st.sampled_from(("", "a", " Final")),
)


@given(orderable_versions, orderable_versions)
def test_swapping_two_versions_flips_the_order(first, second):
    order, swapped = compare_versions(first, second), compare_versions(second, first)
    assert swapped == (None if order is None else -order)
