# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the version comparison, checked with generated versions."""

import re

from hypothesis import given
from hypothesis import strategies as st

from core.versions import compare_versions, has_update, same_version

# What can stand between two numbers of a version; the dot has its own meaning.
MARKS = ("-", "_", "/", ":", " ", " - ", " (", ") [")


@st.composite
def nearly_equal_versions(draw: st.DrawFn) -> tuple[str, str]:
    """The same digits but maybe the last, split into numbers in two ways.

    Two random versions almost never look alike, so they would miss a mix-up
    such as "1-12" and "11-2", or "0.5 2" and "0.51".
    """
    digits = draw(st.text("012", min_size=2, max_size=5))
    gaps = len(digits) - 1
    # Only a few kinds of marks, so that each pair of kinds comes up.
    marks = st.lists(st.sampled_from(("", ".", " ", "-")), min_size=gaps, max_size=gaps)

    def cut(digits: str) -> str:
        pairs = zip(draw(marks), digits[1:], strict=True)
        return digits[0] + "".join(mark + digit for mark, digit in pairs)

    return cut(digits), cut(digits[:-1] + draw(st.sampled_from("012")))


@given(nearly_equal_versions())
def test_an_update_is_hidden_only_when_its_numbers_are_lower(versions):
    first, second = versions
    texts = [re.findall(r"\d+", version) for version in versions]
    if texts[0] == texts[1]:
        return
    assert not same_version(first, second)
    installed, latest = [[int(number) for number in numbers] for numbers in texts]
    assert has_update(first, second) or latest < installed
    assert has_update(second, first) or installed < latest


# Easy to confuse, and longer than Python turns into an int.
NUMBERS = ("0", "1", "01", "5", "05", "50", "9", "10", "9" * 5000, "1" + "0" * 5000)
orderable_versions = st.builds(
    lambda start, numbers, end: start + ".".join(numbers) + end,
    st.sampled_from(("", "v")),
    st.lists(st.sampled_from(NUMBERS), min_size=1, max_size=3),
    st.sampled_from(("", "a", " Final")),
)


@given(
    st.lists(
        st.tuples(st.integers(0, 99), st.sampled_from(MARKS), st.sampled_from(MARKS)),
        min_size=1,
        max_size=2,
    ),
    st.integers(0, 99),
    orderable_versions,
)
def test_other_marks_change_nothing(parts, last, other):
    first = "".join(f"{number}{mark}" for number, mark, _ in parts) + str(last)
    second = "".join(f"{number}{mark}" for number, _, mark in parts) + str(last)
    assert same_version(first, second)
    assert not has_update(first, second)
    assert compare_versions(first, other) == compare_versions(second, other)


@given(orderable_versions, orderable_versions)
def test_swapping_two_versions_flips_the_order(first, second):
    order, swapped = compare_versions(first, second), compare_versions(second, first)
    assert swapped == (None if order is None else -order)
