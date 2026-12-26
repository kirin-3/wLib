# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the Ruby Marshal reader and writer, checked with generated data."""

from hypothesis import given
from hypothesis import strategies as st

from core import ruby_marshal as rm

names = st.binary(min_size=1, max_size=5)
symbols = st.builds(rm.SymbolNode, names)
strings = st.builds(rm.StringNode, st.binary(max_size=8))
# Ruby writes small, 32-bit and larger numbers in different forms.
integers = st.integers(-300, 300) | st.integers(-(2**33), 2**33) | st.integers()
leaves = st.one_of(
    st.builds(rm.NilNode),
    st.builds(rm.BoolNode, st.booleans()),
    st.builds(rm.IntNode, integers),
    st.builds(rm.FloatNode, st.floats()),
    strings,
    symbols,
    st.builds(rm.RegexpNode, st.binary(max_size=4), st.integers(0, 255)),
    st.builds(rm.ClassRefNode, st.sampled_from("cmM"), names),
    st.builds(rm.UserDefNode, symbols, st.binary(max_size=6)),
)


def _with_ivars(node, ivars):
    node.ivars = ivars
    return node


def _containers(nodes):
    fields = st.lists(st.tuples(symbols, nodes), max_size=3)
    return st.one_of(
        st.builds(rm.ArrayNode, st.lists(nodes, max_size=4)),
        st.builds(
            rm.HashNode,
            st.lists(st.tuples(nodes, nodes), max_size=3),
            st.none() | nodes,
        ),
        st.builds(rm.ObjectNode, symbols, fields),
        st.builds(rm.StructNode, symbols, fields),
        st.builds(rm.UserMarshalNode, symbols, nodes),
        st.builds(_with_ivars, strings, fields),
    )


trees = st.recursive(leaves, _containers, max_leaves=12)


@given(st.lists(trees, min_size=1, max_size=2))
def test_a_written_save_reads_back_the_same(dumps):
    raw = rm.dump_all(dumps)
    back = rm.load_all(raw)
    assert rm.trees_equal(dumps, back)
    assert rm.dump_all(back) == raw


@given(st.binary(max_size=60))
def test_damaged_data_raises_only_the_known_error(data):
    try:
        rm.load_all(b"\x04\x08" + data)
    except rm.MarshalUnsupported:
        pass
