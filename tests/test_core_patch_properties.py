# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the catalog patches, checked with generated files."""

from random import Random

from hypothesis import given, settings
from hypothesis import strategies as st

from catalog_server.core_patch import plan_ops

# Long enough for several chunks: shorter blocks are never copied.
blocks = st.builds(
    lambda seed, size: Random(seed).randbytes(size),
    st.integers(0, 9),
    st.integers(1, 20_000),
)


@settings(deadline=None)
@given(
    st.lists(blocks, min_size=1, max_size=4),
    st.lists(st.integers(0, 3) | st.binary(max_size=30), max_size=6),
)
def test_a_plan_rebuilds_the_target(old, recipe):
    # The target holds old blocks in another order, with new bytes between them.
    base = b"".join(old)
    target = b"".join(
        old[part % len(old)] if isinstance(part, int) else part for part in recipe
    )
    rebuilt = b""
    for start, end, at in plan_ops(base, target):
        assert start == len(rebuilt) and end > start
        rebuilt += target[start:end] if at < 0 else base[at : at + end - start]
    assert rebuilt == target
