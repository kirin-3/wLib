# SPDX-License-Identifier: GPL-3.0-or-later
"""The Hidden list's format, comparison keys and merge rule."""

import json

import pytest

from core import discover_hidden
from core.discover_hidden import HiddenList, add, merge, normalize, parse, remove
from core.tag_keys import developer_key


def _list(
    games: list[tuple[str, list[str]]] | None = None,
    developers: list[str] | None = None,
    tags: list[str] | None = None,
) -> HiddenList:
    return {
        "games": [{"title": title, "ids": ids} for title, ids in games or []],
        "developers": developers or [],
        "tags": tags or [],
    }


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Studio X", "studio x"),
        ("  STUDIO-x! ", "studio x"),
        ("Café", "cafe"),
        ("☆★☆", "☆★☆"),
        (" ", ""),
        (None, ""),
    ],
)
def test_developer_key(name: object, key: str) -> None:
    assert developer_key(name) == key


@pytest.mark.parametrize("bad", [None, 1, "x", [], {"games": "x", "tags": {}}])
def test_normalize_bad_input_gives_an_empty_list(bad: object) -> None:
    assert normalize(bad) == discover_hidden.empty()


def test_normalize_drops_bad_items_and_duplicates() -> None:
    assert normalize(
        {
            "games": [
                {"title": " A ", "ids": ["F95: 1", "f95:1", "dlsite:RJ1", 3, "bad"]},
                {"title": "Shares a listing", "ids": ["dlsite:rj1", "f95:2"]},
                {"title": "No listing", "ids": []},
                {"title": "", "ids": ["f95:3"]},
                "f95:4",
            ],
            "developers": ["Studio X", "studio-x", "☆", "☆", "", 5, "B", "x" * 301],
            "tags": ["big tits", "big-tits", "!!", "sandbox"],
        }
    ) == _list(
        [("A", ["f95:1", "dlsite:RJ1"]), ("f95:3", ["f95:3"])],
        ["Studio X", "☆", "B"],
        ["big tits", "sandbox"],
    )


def test_normalize_keeps_the_first_entries_at_a_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(discover_hidden, "GAMES_MAX", 2)
    monkeypatch.setattr(discover_hidden, "DEVELOPERS_MAX", 2)
    monkeypatch.setattr(discover_hidden, "TAGS_MAX", 1)
    hidden = normalize(
        _list(
            [(str(i), [f"f95:{i}"]) for i in range(1, 5)], ["a", "b", "c"], ["x", "y"]
        )
    )
    assert [game["title"] for game in hidden["games"]] == ["1", "2"]
    assert (hidden["developers"], hidden["tags"]) == (["a", "b"], ["x"])


def test_a_lone_surrogate_never_reaches_the_database() -> None:
    result = add(discover_hidden.empty(), "developer", "Studio\ud800 X")
    assert result.entry == "Studio X"
    _ = discover_hidden.encode(result.hidden).encode("utf-8")


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "  ",
        "not json",
        "[]",
        "{}",
        '{"other": []}',
        '{"games": "x"}',
        '{"developers": [1, ""]}',
    ],
)
def test_parse_reads_no_intent_as_none(raw: object) -> None:
    assert parse(raw) is None


def test_parse_keeps_an_emptied_list() -> None:
    raw = discover_hidden.encode(discover_hidden.empty())
    assert json.loads(raw) == {"games": [], "developers": [], "tags": []}
    assert parse(raw) == discover_hidden.empty()


def test_add_and_remove_each_kind() -> None:
    hidden = discover_hidden.empty()
    game = {"title": "A", "ids": ["f95:1", "dlsite:RJ1"]}
    for kind, value in (("game", game), ("developer", "Studio X"), ("tag", "big tits")):
        result = add(hidden, kind, value)  # pyright: ignore[reportArgumentType]
        assert result.added and result.entry == value
        hidden = result.hidden
    assert hidden == _list([("A", ["f95:1", "dlsite:RJ1"])], ["Studio X"], ["big tits"])
    # The same entry in another spelling is already there.
    again = add(hidden, "developer", "STUDIO X")
    assert (again.added, again.entry, again.hidden) == (False, "Studio X", hidden)
    assert not add(hidden, "tag", "big-tits").added
    assert not add(hidden, "game", {"title": "B", "ids": ["dlsite:rj1"]}).added
    hidden, removed = remove(hidden, "game", "DLSITE:rj1")
    assert removed == game and hidden["games"] == []
    hidden, removed = remove(hidden, "developer", "studio x")
    assert removed == "Studio X"
    hidden, removed = remove(hidden, "tag", "big-tits")
    assert removed == "big tits" and discover_hidden.is_empty(hidden)
    assert remove(hidden, "tag", None) == (hidden, None)


def test_a_full_kind_refuses_a_new_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover_hidden, "GAMES_MAX", 1)
    monkeypatch.setattr(discover_hidden, "DEVELOPERS_MAX", 1)
    monkeypatch.setattr(discover_hidden, "TAGS_MAX", 1)
    hidden = _list([("A", ["f95:1"])], ["Dev"], ["tag"])
    for kind, value in (
        ("game", {"title": "B", "ids": ["f95:2"]}),
        ("developer", "Other"),
        ("tag", "other"),
    ):
        result = add(hidden, kind, value)  # pyright: ignore[reportArgumentType]
        assert result.error_code == "list_full" and "full" in result.error
        assert not result.added and result.hidden == hidden


@pytest.mark.parametrize(
    ("kind", "value"),
    [("game", "f95:1"), ("game", {"ids": []}), ("developer", " "), ("tag", "!")],
)
def test_add_refuses_an_unusable_entry(kind: str, value: object) -> None:
    result = add(discover_hidden.empty(), kind, value)  # pyright: ignore[reportArgumentType]
    assert result.error_code == "invalid_entry" and not result.added


def test_merge_keeps_local_entries_and_adds_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    local = _list([("Mine", ["f95:1"])], ["Studio X"], ["b"])
    incoming = _list(
        [("Theirs", ["f95:1", "lc:2"]), ("New", ["f95:3"])], ["studio-x", "Y"], ["a"]
    )
    assert merge(local, incoming) == _list(
        [("Mine", ["f95:1", "lc:2"]), ("New", ["f95:3"])],
        ["Studio X", "Y"],
        ["b", "a"],
    )
    assert local["games"][0]["ids"] == ["f95:1"]
    # At the limit, a local entry never makes room for one of the file.
    monkeypatch.setattr(discover_hidden, "DEVELOPERS_MAX", 1)
    assert merge(local, incoming)["developers"] == ["Studio X"]


def test_merge_puts_a_listing_in_one_entry_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One game of the file holds listings of two local entries.
    local = _list([("A", ["f95:1"]), ("B", ["LC:2"])])
    incoming = _list([("Both", ["lc:2", "f95:1", "dlsite:RJ3"])])
    assert merge(local, incoming) == _list(
        [("A", ["f95:1"]), ("B", ["lc:2", "dlsite:RJ3"])]
    )
    monkeypatch.setattr(discover_hidden, "IDS_MAX", 1)
    monkeypatch.setattr(discover_hidden, "GAMES_MAX", 2)
    more = _list([("Both", ["lc:2", "dlsite:RJ3"]), ("New", ["f95:9"])])
    assert merge(local, more) == _list([("A", ["f95:1"]), ("B", ["lc:2"])])
