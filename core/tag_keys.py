# SPDX-License-Identifier: GPL-3.0-or-later
"""Text, developer and tag keys shared by Discover, its Hidden list and the tag merge.

A key compares two spellings of the same text: no case, Latin accents,
apostrophes or punctuation. `tag_key` also removes spaces, so the F95 tag
"big tits" and the LC slug "big-tits" have one key.
"""

import re
import unicodedata
from functools import lru_cache

from core import f95zone

_APOSTROPHES_RE = re.compile(r"['’`]")
_NON_WORD_RE = re.compile(r"[^\w]+|_+")
_COMBINING_RE = re.compile(r"[̀-ͯ]")


def normalize_text(value: object) -> str:
    """Search form of a text: no case, Latin accents, apostrophes or punctuation.

    Kana voicing marks stay, so Japanese text keeps its meaning. Words are
    separated by one space.
    """
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = unicodedata.normalize(
        "NFC", _COMBINING_RE.sub("", unicodedata.normalize("NFD", text))
    )
    text = _APOSTROPHES_RE.sub("", text)
    return " ".join(_NON_WORD_RE.sub(" ", text).split())


def developer_key(name: object) -> str:
    """One key for the spellings of a developer name.

    A name of symbols only has no normalized text, so its casefolded form is
    the key. "" only for a blank name.
    """
    return normalize_text(name) or " ".join(str(name or "").casefold().split())


def tag_key(name: object) -> str:
    """One key for an F95 tag name and an LC tag slug ("big tits", "big-tits")."""
    text = str(name or "")
    # A small vocabulary repeats across listings and resolution passes. Avoid
    # retaining arbitrarily large imported strings in the process cache.
    if len(text) <= 128:
        return _short_tag_key(text)
    return f95zone.normalize_prefix_label(normalize_text(text))


@lru_cache(maxsize=4096)
def _short_tag_key(text: str) -> str:
    return f95zone.normalize_prefix_label(normalize_text(text))
