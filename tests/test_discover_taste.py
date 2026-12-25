# SPDX-License-Identifier: GPL-3.0-or-later
"""The format, limits and merge rule of the taste choices."""

import json

import pytest

from core import discover_taste
from core.discover_taste import (
    TasteChoices,
    empty,
    encode,
    merge,
    normalize,
    parse,
    restore,
    set_choice,
    stored,
)


def _taste(
    boost: list[str] | None = None, ignore: list[str] | None = None
) -> TasteChoices:
    return {"boost": boost or [], "ignore": ignore or []}


@pytest.mark.parametrize("bad", [None, 1, "x", [], {"boost": "x", "ignore": {}}])
def test_bad_shapes_give_no_choices(bad: object) -> None:
    assert normalize(bad) == empty()
    assert parse(bad) is None
    assert stored(bad) == empty()


def test_normalize_drops_bad_names_and_other_spellings() -> None:
    assert normalize(
        {
            "boost": [" big tits ", "Big-Tits", 3, None, "", "!!", "x" * 301, "rpg"],
            "ignore": ["RPG", "sandbox", "sand box", ["a"]],
        }
    ) == _taste(["big tits", "rpg"], ["sandbox"])


def test_a_tag_in_both_lists_stays_boosted() -> None:
    assert normalize(_taste(["strategy"], ["Strategy", "ntr"])) == _taste(
        ["strategy"], ["ntr"]
    )


@pytest.mark.parametrize(
    "raw",
    ["", "  ", "{", "null", "[]", "{}", '{"other": []}', '{"boost": [1, ""]}'],
)
def test_values_that_say_nothing(raw: str) -> None:
    assert parse(raw) is None


def test_emptied_lists_are_a_value() -> None:
    assert parse('{"boost": [], "ignore": []}') == empty()
    assert parse('{"boost": []}') == empty()


def test_encode_and_parse_keep_the_choices() -> None:
    taste = _taste(["café"], ["sandbox"])
    assert parse(encode(taste)) == taste
    assert json.loads(encode(taste)) == taste


def test_a_lone_surrogate_is_never_stored() -> None:
    assert set_choice(empty(), "rpg\ud800", "boost").taste == _taste(["rpg"])


def test_a_tag_moves_between_the_choices() -> None:
    taste = set_choice(empty(), "strategy", "boost").taste
    taste = set_choice(taste, "sandbox", "boost").taste
    assert taste == _taste(["strategy", "sandbox"])
    # Another spelling is the same tag, and the first spelling stays.
    assert set_choice(taste, "Strategy", "boost").taste == taste
    taste = set_choice(taste, "Sand-Box", "ignore").taste
    assert taste == _taste(["strategy"], ["Sand-Box"])
    assert set_choice(taste, "sandbox", "normal").taste == _taste(["strategy"])
    assert set_choice(taste, "never changed", "normal").taste == taste


@pytest.mark.parametrize("tag", [None, 5, "", " ", "!!", "x" * 301, ["rpg"]])
def test_an_unusable_tag_is_refused(tag: object) -> None:
    taste = _taste(["strategy"])
    change = set_choice(taste, tag, "boost")
    assert (change.taste, change.error_code) == (taste, "invalid_tag")


@pytest.mark.parametrize("choice", [None, "", "Boost", 1, ["boost"]])
def test_an_unknown_choice_is_refused(choice: object) -> None:
    change = set_choice(empty(), "strategy", choice)
    assert (change.taste, change.error_code) == (empty(), "invalid_choice")


def test_the_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover_taste, "TAGS_MAX", 2)
    assert normalize(_taste(["a", "b", "c"], ["d", "e", "f"])) == _taste(
        ["a", "b"], ["d", "e"]
    )
    full = _taste(["a", "b"], ["c"])
    refused = set_choice(full, "d", "boost")
    assert (refused.taste, refused.error_code) == (full, "list_full")
    # A tag that is refused also keeps its other choice.
    assert set_choice(full, "c", "boost").taste == full
    assert set_choice(full, "a", "boost").error == ""
    assert set_choice(full, "a", "ignore").taste == _taste(["b"], ["c", "a"])
    assert merge(full, _taste(["d"], ["e", "f"])) == _taste(["a", "b"], ["c", "e"])


def test_a_tag_that_no_catalog_knows_stays() -> None:
    taste = set_choice(empty(), "a tag from the future", "boost").taste
    assert stored(encode(taste)) == _taste(["a tag from the future"])


def test_merge_keeps_the_local_choice() -> None:
    merged = merge(
        _taste(["strategy"], ["sandbox"]),
        _taste(["Sandbox", "rpg"], ["Strategy", "ntr"]),
    )
    assert merged == _taste(["strategy", "rpg"], ["sandbox", "ntr"])


def test_restore_after_a_reset() -> None:
    before = _taste(["strategy", "rpg"], ["sandbox"])
    assert restore(empty(), before).taste == before
    # A choice made since the reset wins.
    assert restore(_taste([], ["rpg"]), before).taste == _taste(
        ["strategy"], ["rpg", "sandbox"]
    )
    assert restore(before, "nonsense") == (
        before,
        "These choices cannot be restored",
        "invalid_tag",
    )
