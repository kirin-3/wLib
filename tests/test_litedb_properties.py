# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the BSON reader, checked with generated documents."""

import struct

from hypothesis import given
from hypothesis import strategies as st

from core.backup_format import BackupValidationError
from core.litedb import decode_bson


def _bytes(size: int) -> st.SearchStrategy[bytes]:
    return st.binary(min_size=size, max_size=size)


def _text(raw: bytes) -> bytes:
    return struct.pack("<i", len(raw) + 1) + raw + b"\0"


def _binary(subtype: int, raw: bytes) -> bytes:
    return struct.pack("<iB", len(raw), subtype) + raw


def _document(fields: list[tuple[int, str, bytes]]) -> bytes:
    body = b"".join(
        bytes([kind]) + name.encode() + b"\0" + value for kind, name, value in fields
    )
    return struct.pack("<i", len(body) + 5) + body + b"\0"


names = st.text("012ab", max_size=2)
values = st.one_of(
    st.tuples(st.sampled_from((1, 9, 18)), names, _bytes(8)),
    st.tuples(st.just(2), names, st.binary(max_size=6).map(_text)),
    st.tuples(
        st.just(5), names, st.builds(_binary, st.integers(0, 5), st.binary(max_size=16))
    ),
    st.tuples(st.just(7), names, _bytes(12)),
    st.tuples(st.just(8), names, st.sampled_from((b"\0", b"\1", b"\2"))),
    st.tuples(st.sampled_from((10, 127, 255, 6)), names, st.just(b"")),
    st.tuples(st.just(16), names, _bytes(4)),
    st.tuples(st.just(19), names, _bytes(16)),
)
documents = st.recursive(
    st.lists(values, max_size=3).map(_document),
    lambda nested: st.lists(
        values | st.tuples(st.sampled_from((3, 4)), names, nested), max_size=3
    ).map(_document),
    max_leaves=4,
)


@given(documents, st.integers(0, 80), st.none() | _bytes(1))
def test_damaged_data_raises_only_the_known_error(document, at, byte):
    # One other byte, or the end cut off.
    damaged = document[:at] + (b"" if byte is None else byte + document[at + 1 :])
    for data in (document, damaged):
        try:
            decode_bson(data)
        except BackupValidationError:
            pass
