# SPDX-License-Identifier: GPL-3.0-or-later
"""The format, limits, operations and merge rule of Discover's saved searches."""

import json
from collections.abc import Callable

import pytest

from core import discover_searches
from core.discover_searches import (
    SavedSearch,
    SavedSearches,
    merge,
    normalize,
    parse,
    remove,
    rename,
    restore,
    save,
    set_default,
    stored,
)


def _entry(name: str, search: str = "", **filters: object) -> SavedSearch:
    return {"name": name, "search": search, "filters": filters}  # pyright: ignore[reportReturnType]


def _saved(*names: str, default: str = "") -> SavedSearches:
    return {"searches": [_entry(name, name) for name in names], "default": default}


def _names(saved: SavedSearches) -> list[str]:
    return [item["name"] for item in saved["searches"]]


@pytest.mark.parametrize(
    "bad",
    [
        *(None, 1, "", " ", "x", "[]", "{}", "null", [], {}),
        {"searches": "x"},
        {"searches": {}},
        {"default": "A"},
        {"searches": [1, {"name": "A"}, {"name": " ", "filters": {}}]},
        "[" * 100_000,
    ],
)
def test_a_value_that_says_nothing_is_none(bad: object) -> None:
    assert parse(bad) is None
    assert stored(bad) == discover_searches.empty()


def test_an_emptied_list_is_not_nothing() -> None:
    assert parse('{"searches": []}') == discover_searches.empty()
    raw = discover_searches.encode(discover_searches.empty())
    assert parse(raw) == discover_searches.empty()


def test_one_bad_entry_is_dropped() -> None:
    good = _entry("Good", "a", includeSites=["vndb"])
    value = {"searches": [{"name": "", "filters": {}}, "x", {"name": 1}, good]}
    assert parse(json.dumps(value)) == {"searches": [good], "default": ""}


def test_names_are_trimmed_and_unique_without_case() -> None:
    saved = normalize(
        {
            "searches": [
                _entry("  My VNs ", "first"),
                _entry("MY VNS", "second"),
                _entry("x" * 40),
                _entry("y" * 41),
                _entry("Straße"),
                _entry("STRASSE"),
                _entry("A\ud800B"),
            ],
            "default": "my vns",
        }
    )
    assert _names(saved) == ["My VNs", "x" * 40, "Straße", "AB"]
    assert saved["searches"][0]["search"] == "first"
    assert saved["default"] == "My VNs"
    _ = discover_searches.encode(saved).encode("utf-8")


def test_a_default_that_names_nothing_is_dropped() -> None:
    for default in ("Gone", 1, None, ""):
        value = {"searches": [_entry("A")], "default": default}
        assert normalize(value)["default"] == ""


def test_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover_searches, "SEARCHES_MAX", 2)
    assert _names(normalize(_saved("A", "B", "C", default="C"))) == ["A", "B"]
    assert normalize(_saved("A", "B", "C", default="C"))["default"] == ""
    entry = normalize(
        {
            "searches": [
                _entry(
                    "A",
                    "s" * 300,
                    includeTags=[f"t{i}" for i in range(300)],
                    excludeTags=["x" * 201, "x" * 200, " ok ", "ok", "", 1],
                    long="x" * 201,
                )
            ]
        }
    )["searches"][0]
    assert entry["search"] == "s" * 200
    assert entry["filters"] == {
        "includeTags": [f"t{i}" for i in range(200)],
        "excludeTags": ["x" * 200, "ok"],
    }
    many = {f"k{i}": True for i in range(40)}
    entry = normalize({"searches": [_entry("A", **many)]})["searches"][0]
    assert len(entry["filters"]) == 32


def test_unknown_values_and_keys_stay() -> None:
    filters = {
        "includeSites": ["vndb", "newsite"],
        "sort": "newsort",
        "minRating": "4.75",
        "newText": "x",
        "newNumber": 4.5,
        "newSwitch": False,
        "newList": ["a"],
    }
    unusable = {"a": {"b": 1}, "b": None, "c": float("nan"), "d": 1e400, "e": 2**60}
    value = {"searches": [_entry("New", "", **filters, **unusable), _entry("Old")]}
    saved = normalize(value)
    assert saved["searches"][0]["filters"] == filters
    # A change to another entry keeps them.
    after = rename(saved, "Old", "Older").saved
    assert after["searches"][0]["filters"] == filters
    assert stored(discover_searches.encode(after)) == after


def test_a_developer_filter_is_kept() -> None:
    filters: dict[str, object] = {"includeDevelopers": ["Studio X"], "sort": "updated"}
    result = save(_saved(), "By Studio X", "", filters, "create")
    raw = discover_searches.encode(result.saved)
    assert stored(raw)["searches"] == [_entry("By Studio X", "", **filters)]


def test_a_language_filter_is_kept() -> None:
    # Also a language that only a newer wLib knows.
    filters: dict[str, object] = {
        "includeLanguages": ["English", "Newlang"],
        "unknownLanguage": True,
        "sort": "updated",
    }
    result = save(_saved(), "Readable", "", filters, "create")
    raw = discover_searches.encode(result.saved)
    assert stored(raw)["searches"] == [_entry("Readable", "", **filters)]
    merged = merge(_saved(), stored(raw))
    assert merged["searches"] == [_entry("Readable", "", **filters)]


def test_save_adds_at_the_end_and_refuses_a_used_name() -> None:
    saved = _saved("A")
    result = save(saved, " My VNs ", " academy ", {"includeSites": ["vndb"]}, "create")
    assert result.error == ""
    assert _names(result.saved) == ["A", "My VNs"]
    assert result.saved["searches"][1] == _entry(
        "My VNs", "academy", includeSites=["vndb"]
    )
    used = save(result.saved, "my vns", "x", {}, "create")
    assert (used.error_code, used.saved) == ("name_in_use", result.saved)
    assert "My VNs" in used.error


def test_replace_and_update_keep_the_place_and_the_default() -> None:
    saved = _saved("A", "B", default="A")
    replaced = save(saved, "a", "new", {"hideLibrary": True}, "replace").saved
    assert replaced["searches"][0] == _entry("a", "new", hideLibrary=True)
    assert (_names(replaced), replaced["default"]) == (["a", "B"], "a")
    updated = save(saved, "a", "new", {}, "update").saved
    assert updated["searches"][0] == _entry("A", "new")
    assert updated["default"] == "A"
    # The search went away while the question was open.
    assert _names(save(saved, "C", "c", {}, "replace").saved) == ["A", "B", "C"]
    assert save(saved, "C", "c", {}, "update").error_code == "not_found"


def test_a_full_list_refuses_new_names_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover_searches, "SEARCHES_MAX", 2)
    saved = _saved("A", "B")
    for mode in ("create", "replace"):
        full = save(saved, "C", "c", {}, mode)
        assert (full.error_code, full.saved) == ("list_full", saved)
        assert "2" in full.error
    assert save(saved, "B", "c", {}, "replace").error == ""
    assert save(saved, "B", "c", {}, "create").error_code == "name_in_use"
    assert restore(saved, _entry("C"), 0, False).error_code == "list_full"


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (("", "x", {}, "create"), "invalid_name"),
        (("n" * 41, "x", {}, "create"), "invalid_name"),
        ((None, "x", {}, "create"), "invalid_name"),
        (("A", None, {}, "create"), "invalid_entry"),
        (("A", "x", None, "create"), "invalid_entry"),
        (("A", "x", [], "create"), "invalid_entry"),
        (("A", "x", {}, "other"), "invalid_entry"),
        (("A", "x", {}, ["create"]), "invalid_entry"),
    ],
)
def test_save_checks_its_input(
    args: tuple[object, object, object, object], code: str
) -> None:
    result = save(_saved("Z"), *args)
    assert (result.error_code, result.saved) == (code, _saved("Z"))


def test_rename() -> None:
    saved = _saved("A", "B", "C", default="B")
    result = rename(saved, "b", " VNs ")
    assert _names(result.saved) == ["A", "VNs", "C"]
    assert result.saved["default"] == "VNs"
    assert result.saved["searches"][1]["search"] == "B"
    assert rename(saved, "A", "a").saved["default"] == "B"
    assert _names(rename(saved, "A", "a").saved) == ["a", "B", "C"]
    for name, new_name, code in (
        ("A", "c", "name_in_use"),
        ("A", " ", "invalid_name"),
        ("A", "n" * 41, "invalid_name"),
        ("X", "Y", "not_found"),
        (None, "Y", "not_found"),
    ):
        refused = rename(saved, name, new_name)
        assert (refused.error_code, refused.saved) == (code, saved)


def test_delete_and_undo() -> None:
    saved = _saved("A", "B", "C", default="B")
    removal = remove(saved, "b")
    assert _names(removal.saved) == ["A", "C"]
    assert removal.saved["default"] == ""
    assert (removal.place, removal.was_default) == (1, True)
    back = restore(removal.saved, removal.removed, 1, True)
    assert back.saved == saved
    # Another default was set since.
    other = set_default(removal.saved, "C").saved
    assert restore(other, removal.removed, 1, True).saved["default"] == "C"
    assert remove(saved, "A").saved["default"] == "B"
    assert remove(saved, "X").removed is None
    assert remove(saved, "X").saved == saved


@pytest.mark.parametrize("index", [99, -1, None, "1", True, 1.0])
def test_undo_with_an_odd_place_goes_last(index: object) -> None:
    result = restore(_saved("A", "B"), _entry("C"), index, False)
    assert _names(result.saved) == ["A", "B", "C"]


def test_undo_checks_the_entry() -> None:
    saved = _saved("A")
    assert restore(saved, _entry("a"), 0, False).error_code == "name_in_use"
    for bad in (None, "A", {"name": "B"}, {"filters": {}}):
        assert restore(saved, bad, 0, False).error_code == "invalid_entry"


def test_set_default() -> None:
    saved = _saved("A", "B", default="A")
    assert set_default(saved, "b").saved == _saved("A", "B", default="B")
    assert set_default(saved, " ").saved == _saved("A", "B")
    assert set_default(saved, "X").error_code == "not_found"
    assert set_default(saved, None).error_code == "not_found"


def test_merge_keeps_the_local_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    local = _saved("My VNs", "B")
    incoming: SavedSearches = {
        "searches": [_entry("MY VNS", "other"), _entry("Sandbox")],
        "default": "my vns",
    }
    merged = merge(local, normalize(incoming))
    assert _names(merged) == ["My VNs", "B", "Sandbox"]
    assert merged["searches"][0]["search"] == "My VNs"
    assert merged["default"] == "My VNs"
    local["default"] = "B"
    assert merge(local, normalize(incoming))["default"] == "B"
    # An entry over the limit is not added, and is then no default either.
    monkeypatch.setattr(discover_searches, "SEARCHES_MAX", 2)
    full = merge(_saved("A", "B"), _saved("C", default="C"))
    assert full == _saved("A", "B")


def test_no_operation_changes_its_input() -> None:
    saved = _saved("A", "B", default="A")
    before = json.dumps(saved)
    calls: list[Callable[[], object]] = [
        lambda: save(saved, "A", "x", {}, "replace"),
        lambda: save(saved, "C", "x", {}, "create"),
        lambda: rename(saved, "A", "C"),
        lambda: remove(saved, "A"),
        lambda: restore(saved, _entry("C"), 0, True),
        lambda: set_default(saved, "B"),
        lambda: merge(saved, _saved("C")),
    ]
    for call in calls:
        _ = call()
        assert json.dumps(saved) == before
