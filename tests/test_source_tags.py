# SPDX-License-Identifier: GPL-3.0-or-later
from core.source_tags import (
    encode_source_tags,
    last_lists,
    merge_source_tags,
    normalize_source_tags,
    parse_source_tags,
    setting_enabled,
    split_tags,
    tag_key,
)


def _tags(value: str | None) -> list[str] | None:
    return split_tags(value)


def _merge(
    current: str,
    last: dict[str, str | None],
    new: dict[str, str],
    user_edited: bool = False,
    kept: str = "",
) -> tuple[str, dict[str, str | None], str]:
    result = merge_source_tags(
        _tags(current) or [],
        {site: _tags(value) for site, value in last.items()},
        {site: _tags(value) or [] for site, value in new.items()},
        user_edited,
        _tags(kept) or [],
    )
    lists = {
        site: None if items is None else ", ".join(items)
        for site, items in result.last.items()
    }
    return ", ".join(result.tags), lists, ", ".join(result.kept)


def test_union_of_f95_and_dlsite():
    tags, lists, kept = _merge(
        "3dcg, male protagonist",
        {"f95": "3dcg, male protagonist"},
        {"dlsite": "netorare, pure love"},
    )
    assert tags == "3dcg, male protagonist, netorare, pure love"
    assert lists["dlsite"] == "netorare, pure love"
    assert lists["f95"] == "3dcg, male protagonist"
    assert kept == ""


def test_user_removed_a_dlsite_tag():
    tags, lists, _ = _merge(
        "3dcg, pure love",
        {"f95": "3dcg", "dlsite": "pure love, moe"},
        {"dlsite": "pure love, moe, outdoor"},
        True,
    )
    assert tags == "3dcg, pure love, outdoor"
    assert lists["dlsite"] == "pure love, moe, outdoor"


def test_removed_tag_that_two_sources_give_stays_removed():
    last = {"f95": "3dcg, netorare", "dlsite": "netorare"}
    for new in ({"dlsite": "netorare"}, {"f95": "3dcg, netorare"}):
        tags, _, _ = _merge("3dcg", last, new, True)
        assert tags == "3dcg"


def test_a_source_drops_a_tag():
    tags, lists, _ = _merge(
        "male protagonist, netori",
        {"f95": "male protagonist", "vndb": "male protagonist, netori"},
        {"vndb": "male protagonist"},
    )
    assert tags == "male protagonist"
    assert lists["vndb"] == "male protagonist"


def test_another_source_still_lists_a_tag():
    tags, _, _ = _merge(
        "3dcg, netorare",
        {"f95": "3dcg, netorare", "dlsite": "netorare"},
        {"dlsite": ""},
    )
    assert tags == "3dcg, netorare"


def test_user_added_tag_that_a_source_lists_and_later_drops():
    tags, lists, kept = _merge(
        "3dcg, pure love", {"f95": "3dcg"}, {"dlsite": "pure love"}, True
    )
    assert (tags, kept) == ("3dcg, pure love", "pure love")
    tags, lists, kept = _merge(
        tags,
        {"f95": lists["f95"], "dlsite": lists["dlsite"]},
        {"dlsite": ""},
        True,
        kept,
    )
    assert (tags, kept) == ("3dcg, pure love", "")
    assert lists["dlsite"] == ""
    # The tag stays a user tag on the next pass too.
    tags, _, kept = _merge(tags, {"f95": "3dcg", "dlsite": ""}, {"dlsite": "moe"}, True)
    assert (tags, kept) == ("3dcg, moe, pure love", "")


def test_first_list_on_an_edited_game_without_f95_list_adds_nothing():
    tags, lists, _ = _merge("favorite", {}, {"dlsite": "moe, outdoor"}, True)
    assert tags == "favorite"
    assert lists["dlsite"] == "moe, outdoor"
    assert lists["f95"] is None
    # Later lists merge as usual.
    tags, lists, _ = _merge(
        tags, {"dlsite": lists["dlsite"]}, {"dlsite": "moe, outdoor, maid"}, True
    )
    assert tags == "maid, favorite"


def test_first_list_on_an_unedited_game_without_f95_list_adds_tags():
    tags, lists, _ = _merge("3dcg", {}, {"dlsite": "moe"})
    assert tags == "3dcg, moe"
    assert lists["f95"] is None
    # Without an F95 list the current tags keep counting as the F95 tags,
    # except the tags of the other sources.
    tags, _, _ = _merge(tags, {"dlsite": "moe"}, {"dlsite": ""})
    assert tags == "3dcg"


def test_order_after_a_merge():
    tags, _, _ = _merge(
        "sandbox, 3dcg, my-pick",
        {"f95": "sandbox, 3dcg"},
        {"dlsite": "moe"},
        True,
    )
    assert tags == "sandbox, 3dcg, moe, my-pick"


def test_order_of_all_sources():
    tags, _, _ = _merge(
        "a",
        {"f95": "a"},
        {"vndb": "v", "lc": "l", "dlsite": "d"},
    )
    assert tags == "a, l, d, v"


def test_one_tag_from_two_spellings():
    tags, _, _ = _merge("big tits", {"f95": "big tits"}, {"lc": "big-tits"})
    assert tags == "big tits"
    assert tag_key("Big-Tits") == tag_key("big tits")


def test_no_answer_changes_nothing():
    result = merge_source_tags(["3dcg", "moe"], {"f95": ["3dcg"]}, {}, False, [])
    assert result.tags == ["3dcg", "moe"]
    assert result.last["dlsite"] is None


def test_empty_f95_answer_changes_nothing():
    tags, lists, _ = _merge("3dcg, mine", {"f95": "3dcg"}, {"f95": ""}, True)
    assert tags == "3dcg, mine"
    assert lists["f95"] == "3dcg"


def test_tags_without_latin_letters_keep_their_own_key():
    tags, _, _ = _merge("3dcg, 純愛", {"f95": "3dcg"}, {"dlsite": "moe"}, True)
    assert tags == "3dcg, moe, 純愛"
    assert tag_key("純愛") == "純愛"


def test_own_tags_that_mix_scripts_stay_apart():
    # The Latin letters and digits in them are not the whole name.
    own = "другое 2, любимое 2, 国产RPG, 日式RPG, altı, alt, ★★"
    tags, _, _ = _merge(
        f"3dcg, rpg, {own}", {"f95": "3dcg, rpg"}, {"f95": "3dcg, rpg, 2d game"}
    )
    assert tags == f"3dcg, rpg, 2d game, {own}"


def test_a_removed_tag_is_seen_beside_an_own_tag_in_another_script():
    tags, _, _ = _merge(
        "3dcg, 日式RPG", {"f95": "3dcg, rpg"}, {"f95": "3dcg, rpg, 2d game"}, True
    )
    assert tags == "3dcg, 2d game, 日式RPG"


def test_source_tags_column_round_trip():
    assert parse_source_tags(None) == {}
    assert parse_source_tags("not json") == {}
    assert parse_source_tags('{"dlsite": ["moe", "Moe", " "], "other": ["x"]}') == {
        "dlsite": ["moe"]
    }
    assert encode_source_tags({"lc": None, "dlsite": [], "vndb": ["a"]}) == (
        '{"dlsite": [], "vndb": ["a"]}'
    )
    assert encode_source_tags({"lc": None}) is None
    assert normalize_source_tags(None) is None
    assert normalize_source_tags({"lc": ["big tits"]}) == '{"lc": ["big tits"]}'
    assert last_lists("3dcg", '{"vndb": ["x"], "steam": ["y"]}') == {
        "f95": ["3dcg"],
        "lc": None,
        "dlsite": None,
        "vndb": ["x"],
        "steam": ["y"],
        "itch": None,
    }


def test_setting_is_on_unless_turned_off():
    assert setting_enabled(None)
    assert setting_enabled("")
    assert setting_enabled("1")
    assert setting_enabled("true")
    assert not setting_enabled("0")
    assert not setting_enabled("false")
