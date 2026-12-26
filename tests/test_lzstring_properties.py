# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the save text compression, checked with generated texts."""

from hypothesis import given
from hypothesis import strategies as st

from core.lzstring import compress_to_base64, decompress_from_base64

# The ends of the 8-bit and 16-bit ranges get a strategy of their own: in one
# alphabet with every other character they would almost never come up.
edges = st.text("a \xff\u0100\ud800😀")
# JavaScript strings can hold half of a surrogate pair. Two halves next to each
# other are the same string as the whole character.
texts = (edges | st.text(st.characters(exclude_categories=()))).map(
    lambda text: text.encode("utf-16-le", "surrogatepass").decode(
        "utf-16-le", "surrogatepass"
    )
)


@given(texts)
def test_text_survives_the_round_trip(text):
    assert decompress_from_base64(compress_to_base64(text)) == text


@given(texts)
def test_a_plus_that_became_a_space_still_reads(text):
    assert decompress_from_base64(compress_to_base64(text).replace("+", " ")) == text
