# SPDX-License-Identifier: GPL-3.0-or-later
"""Field preferences: global orders, per-game choices and Copy markers
(configure-metadata-preferences)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.library_backup import (
    SECTION_METADATA,
    SECTION_SETTINGS_GENERAL,
    apply_library_backup,
    build_library_backup,
)
from core.metadata_preferences import (
    COPYABLE_FIELDS,
    FIELD_CHOICES_COLUMN,
    FIELD_ORDER_SETTING,
    ORDERABLE_FIELDS,
    PERSONAL_FIELDS_COLUMN,
    PreferenceError,
    eligible_providers,
    normalize_field_choices,
    normalize_field_orders,
    normalize_personal_fields,
    read_field_orders,
    validate_choice,
    validate_field_order,
    write_field_orders,
)
from core.sources.base import RESOLVED_FIELDS
from core.sources.resolve import store_page_values_for_game
from core.sources.service import resolve_games

F95_URL = "https://f95zone.to/threads/prefs.100/"
LC_URL = "https://lewdcorner.com/threads/prefs.200/"
AT_1 = "2026-11-01T00:00:00Z"
AT_2 = "2026-11-02T00:00:00Z"


@pytest.fixture(autouse=True)
def _db() -> None:
    database.init_db()
    database.update_setting("lc_enabled", "1")


def _api() -> Api:
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _game(gid: int) -> dict[str, object]:
    """One game as the library lists it (choices and markers decoded)."""
    return next(game for game in database.get_all_games() if game["id"] == gid)


_THREADS = iter(range(300, 10_000))


def _two_source_game(
    f95: dict[str, object] | None = None, lc: dict[str, object] | None = None
) -> int:
    """A game with an F95 and an LC thread, both read from their pages.

    Each game gets its own threads (`_f95_id`, `_lc_id`).
    """
    number = next(_THREADS)
    gid = database.add_game(
        f"Prefs {number}", "", f"https://f95zone.to/threads/prefs.{number}/"
    )
    assert gid is not None
    _ = database.update_game(
        gid, {"lc_url": f"https://lewdcorner.com/threads/prefs.{number + 10_000}/"}
    )
    assert store_page_values_for_game(
        gid,
        "f95",
        str(number),
        f95 or {"title": "F95 Title", "overview": "F95 text", "developer": "F95 Dev"},
        read_at=AT_1,
    )
    assert store_page_values_for_game(
        gid,
        "lc",
        str(number + 10_000),
        lc or {"title": "LC Title", "overview": "LC text", "developer": "LC Dev"},
        read_at=AT_1,
    )
    _ = resolve_games([gid])
    _IDS[gid] = number
    return gid


_IDS: dict[int, int] = {}


def _f95_id(gid: int) -> str:
    return str(_IDS[gid])


def _lc_id(gid: int) -> str:
    return str(_IDS[gid] + 10_000)


# ---------------------------------------------------------------------------
# 1.1 Storage, validation and portability
# ---------------------------------------------------------------------------


def test_orderable_fields_are_the_selector_fields():
    assert ORDERABLE_FIELDS == RESOLVED_FIELDS
    assert "rating" not in COPYABLE_FIELDS
    # Only capable providers are offered.
    assert eligible_providers("title")[:2] == ("f95", "lc")
    assert "animesharing" not in eligible_providers("overview")
    assert eligible_providers("tags") == ()


def test_normalize_orders_drops_unknown_incapable_and_repeats():
    raw = {
        "overview": ["VNDB", "vndb", "animesharing", "x", 3, "f95"],
        "title": [],
        "bogus": ["f95"],
    }
    assert normalize_field_orders(json.dumps(raw)) == {"overview": ["vndb", "f95"]}
    assert normalize_field_orders("") == {}
    assert normalize_field_orders("[1]") == {}


@pytest.mark.parametrize(
    ("field", "order", "code"),
    [
        ("overview", ["vndb", "vndb"], "duplicate_provider"),
        ("overview", ["animesharing"], "incapable_provider"),
        ("overview", ["nowhere"], "invalid_order"),
        ("overview", "vndb", "invalid_order"),
        ("tags", ["f95"], "invalid_field"),
    ],
)
def test_validate_rejects_bad_orders(field, order, code):
    with pytest.raises(PreferenceError) as exc:
        _ = validate_field_order(field, order)
    assert exc.value.code == code


def test_choices_and_markers_normalize():
    assert normalize_field_choices(
        {
            "title": "STEAM",
            "overview": "dlsite:rj01",
            "developer": "f95:999",
            "rating": "animesharing",
            "tags": "f95",
        }
    ) == {"title": "steam", "developer": "f95", "overview": "dlsite:RJ01"}
    assert normalize_personal_fields(["overview", "rating", "title", "x"]) == [
        "title",
        "overview",
    ]
    assert validate_choice("overview", "") == ("overview", "")
    with pytest.raises(PreferenceError):
        _ = validate_choice("overview", "animesharing")


def test_partial_saves_keep_other_fields_and_reject_bad_orders_whole():
    api = _api()
    try:
        assert api.set_metadata_field_order("title", ["vndb", "dlsite"])["success"]
        assert api.set_metadata_field_order("overview", ["lc"])["success"]
        assert read_field_orders() == {
            "title": ["vndb", "dlsite"],
            "overview": ["lc"],
        }
        bad = api.set_metadata_field_order("overview", ["lc", "lc"])
        assert (bad["success"], bad["error_code"], bad["field"]) == (
            False,
            "duplicate_provider",
            "overview",
        )
        assert read_field_orders()["overview"] == ["lc"]
        # Resetting one field leaves the other.
        assert api.set_metadata_field_order("overview", [])["success"]
        assert read_field_orders() == {"title": ["vndb", "dlsite"]}
        listing = api.get_metadata_field_orders()["fields"]
        title = next(row for row in listing if row["field"] == "title")
        assert title["order"] == ["vndb", "dlsite"]
        assert [p["site"] for p in title["providers"]][:3] == ["vndb", "dlsite", "f95"]
        assert next(row for row in listing if row["field"] == "overview")["automatic"]
    finally:
        api.source_resolver.shutdown()


def test_reset_all_is_explicit_and_distinct_from_never_set():
    assert database.get_setting(FIELD_ORDER_SETTING) is None
    assert write_field_orders({"title": ["vndb"]}) is not None
    assert write_field_orders({field: [] for field in ORDERABLE_FIELDS}) is not None
    assert database.get_setting(FIELD_ORDER_SETTING) == "{}"


def test_migration_adds_columns_again_safely_without_a_sync_bump():
    gid = database.add_game("Old", "", F95_URL)
    with closing(database.get_connection()) as conn, conn:
        conn.execute("DROP TRIGGER IF EXISTS sync_games_update")
        conn.execute(f"ALTER TABLE games DROP COLUMN {FIELD_CHOICES_COLUMN}")
        conn.execute(f"ALTER TABLE games DROP COLUMN {PERSONAL_FIELDS_COLUMN}")
    database.update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    for _ in range(2):
        with closing(database.get_connection()) as conn, conn:
            conn.row_factory = sqlite3.Row
            database._migrate_schema(conn)  # pyright: ignore[reportPrivateUsage]
    assert database.get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"
    game = _game(gid)
    assert game[FIELD_CHOICES_COLUMN] is None
    assert game[PERSONAL_FIELDS_COLUMN] is None


def _import_metadata(extra: dict[str, object], *, merge_mode="overwrite"):
    metadata: dict[str, object] = {"title": "Prefs", "f95_url": F95_URL, **extra}
    backup = build_library_backup({"sections": [SECTION_METADATA]})
    backup["games"] = [{"metadata": metadata}]
    return apply_library_backup(
        backup, {"sections": [SECTION_METADATA]}, merge_mode=merge_mode
    )


def test_backup_round_trip_older_omission_and_explicit_clear():
    gid = database.add_game("Prefs", "", F95_URL)
    meta = build_library_backup({"sections": [SECTION_METADATA]})["games"][0][
        "metadata"
    ]
    assert meta[FIELD_CHOICES_COLUMN] is None
    assert meta[PERSONAL_FIELDS_COLUMN] is None
    _ = database.update_game(
        gid,
        {
            FIELD_CHOICES_COLUMN: {"title": "steam:339800"},
            PERSONAL_FIELDS_COLUMN: ["overview"],
        },
    )
    meta = build_library_backup({"sections": [SECTION_METADATA]})["games"][0][
        "metadata"
    ]
    assert meta[FIELD_CHOICES_COLUMN] == {"title": "steam:339800"}
    assert meta[PERSONAL_FIELDS_COLUMN] == ["overview"]

    # An older file lacks both keys, or has null: nothing changes.
    _import_metadata({})
    _import_metadata({FIELD_CHOICES_COLUMN: None, PERSONAL_FIELDS_COLUMN: None})
    # Unusable content from a newer wLib is not a clear either.
    _import_metadata({FIELD_CHOICES_COLUMN: {"x": "y"}, PERSONAL_FIELDS_COLUMN: ["z"]})
    game = _game(gid)
    assert game[FIELD_CHOICES_COLUMN] == {"title": "steam:339800"}
    assert game[PERSONAL_FIELDS_COLUMN] == ["overview"]
    # Fill missing keeps the local values.
    _import_metadata(
        {FIELD_CHOICES_COLUMN: {"title": "f95"}}, merge_mode="fill_missing"
    )
    assert _game(gid)[FIELD_CHOICES_COLUMN] == {"title": "steam:339800"}
    # An explicit empty value clears.
    _import_metadata({FIELD_CHOICES_COLUMN: {}, PERSONAL_FIELDS_COLUMN: []})
    game = _game(gid)
    assert game[FIELD_CHOICES_COLUMN] == {}
    assert game[PERSONAL_FIELDS_COLUMN] == []


def _settings_backup(value: object | None) -> dict[str, object]:
    backup = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    general = backup["settings"]["general"]
    if value is None:
        del general[FIELD_ORDER_SETTING]
    else:
        general[FIELD_ORDER_SETTING] = value
    return backup


def _import_settings(backup: dict[str, object], *, merge_mode="overwrite"):
    return apply_library_backup(
        backup, {"sections": [SECTION_SETTINGS_GENERAL]}, merge_mode=merge_mode
    )


def test_order_setting_export_import_older_omission_and_reset():
    assert write_field_orders({"overview": ["vndb"]}) is not None
    exported = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    assert json.loads(exported["settings"]["general"][FIELD_ORDER_SETTING]) == {
        "overview": ["vndb"]
    }
    # Older file: no key, or a blank value. The local order stays.
    _ = _import_settings(_settings_backup(None))
    for ignored in ("", "not JSON", "[]", '{"future_field":["future_provider"]}'):
        _ = _import_settings(_settings_backup(ignored))
    assert read_field_orders() == {"overview": ["vndb"]}
    # Unknown providers and fields from a newer wLib are dropped.
    _ = _import_settings(
        _settings_backup(json.dumps({"title": ["newsite", "steam"], "new": ["x"]}))
    )
    assert read_field_orders() == {"title": ["steam"]}
    # An explicit reset travels.
    _ = _import_settings(_settings_backup("{}"))
    assert read_field_orders() == {}
    assert database.get_setting(FIELD_ORDER_SETTING) == "{}"
    # Fill missing never replaces an explicit local reset.
    _ = _import_settings(
        _settings_backup(json.dumps({"title": ["vndb"]})), merge_mode="fill_missing"
    )
    assert read_field_orders() == {}


def test_mixed_version_sync_keeps_preferences_on_omission(tmp_path, monkeypatch):
    from core.library_sync import SyncManager, SyncError, SyncConflict

    class Location:
        def __init__(self) -> None:
            self.data: bytes | None = None
            self.rev: str | None = None

        def revision(self):
            return self.rev

        def read(self):
            return self.data, self.rev

        def write(self, data, expected_revision):
            if expected_revision != self.rev:
                raise SyncConflict()
            self.data = data
            self.rev = str(int(self.rev or 0) + 1)
            return self.rev

        def change(self, backup) -> None:
            self.data = json.dumps(backup).encode()
            self.rev = str(int(self.rev or 0) + 1)

    assert SyncError
    location = Location()
    database.update_setting("sync_location", "folder")
    gid = database.add_game("Synced", "", F95_URL)
    _ = database.update_game(
        gid,
        {FIELD_CHOICES_COLUMN: {"overview": "lc"}, PERSONAL_FIELDS_COLUMN: ["title"]},
    )
    assert write_field_orders({"title": ["vndb"]}) is not None
    assert SyncManager(location).run()["state"] == "idle"

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "second.db"))
    database.init_db()
    database.update_setting("sync_location", "folder")
    other = SyncManager(location)
    assert other.run()["state"] == "idle"
    game = database.get_all_games()[0]
    assert game[FIELD_CHOICES_COLUMN] == {"overview": "lc"}
    assert game[PERSONAL_FIELDS_COLUMN] == ["title"]
    assert read_field_orders() == {"title": ["vndb"]}

    # An older device writes the library without the new keys.
    older = json.loads(location.data or b"{}")
    meta = older["games"][0]["metadata"]
    del meta[FIELD_CHOICES_COLUMN]
    del meta[PERSONAL_FIELDS_COLUMN]
    meta["title"] = "Renamed on older device"
    del older["settings"]["general"][FIELD_ORDER_SETTING]
    older["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    location.change(older)
    assert other.run()["state"] == "idle"
    game = database.get_all_games()[0]
    assert game["title"] == "Renamed on older device"
    assert game[FIELD_CHOICES_COLUMN] == {"overview": "lc"}
    assert game[PERSONAL_FIELDS_COLUMN] == ["title"]
    assert read_field_orders() == {"title": ["vndb"]}

    # A device with no local preferences exports a blank value.
    older["settings"]["general"][FIELD_ORDER_SETTING] = ""
    older["sync"]["modified_at"] = "2099-01-01T12:00:00Z"
    location.change(older)
    assert other.run()["state"] == "idle"
    assert read_field_orders() == {"title": ["vndb"]}

    # A newer device's explicit clears do travel.
    meta[FIELD_CHOICES_COLUMN] = {}
    meta[PERSONAL_FIELDS_COLUMN] = []
    older["settings"]["general"][FIELD_ORDER_SETTING] = "{}"
    older["sync"]["modified_at"] = "2099-01-02T00:00:00Z"
    location.change(older)
    assert other.run()["state"] == "idle"
    game = database.get_all_games()[0]
    assert game[FIELD_CHOICES_COLUMN] == {}
    assert game[PERSONAL_FIELDS_COLUMN] == []
    assert read_field_orders() == {}


# ---------------------------------------------------------------------------
# 1.2 Selection policy
# ---------------------------------------------------------------------------


def test_explicit_primary_wins_over_order_but_default_primary_does_not():
    gid = _two_source_game()
    assert _game(gid)["overview"] == "F95 text"
    assert write_field_orders({"overview": ["lc"]}) is not None
    _ = resolve_games([gid])
    # The calculated default primary (F95) never overrides the order.
    assert _game(gid)["overview"] == "LC text"
    _ = database.update_game(gid, {"primary_source": "f95"})
    _ = resolve_games([gid])
    assert _game(gid)["overview"] == "F95 text"


def test_disabled_source_in_the_order_falls_back_without_changing_it():
    gid = _two_source_game()
    assert write_field_orders({"overview": ["lc"]}) is not None
    _ = resolve_games([gid])
    assert _game(gid)["overview"] == "LC text"
    database.update_settings({"sources_off": json.dumps(["lc"])})
    _ = resolve_games([gid])
    assert _game(gid)["overview"] == "F95 text"
    assert read_field_orders() == {"overview": ["lc"]}
    database.update_settings({"sources_off": "[]"})
    _ = resolve_games([gid])
    assert _game(gid)["overview"] == "LC text"


# ---------------------------------------------------------------------------
# 1.3 Preview, batched application and scoped undo
# ---------------------------------------------------------------------------


def test_preview_counts_changes_and_kept_values_without_writing():
    api = _api()
    try:
        first = _two_source_game()
        second = _two_source_game()
        assert api.update_game(second, {"overview": "Mine"})["success"]
        before = {gid: _game(gid)["overview"] for gid in (first, second)}
        preview = api.preview_metadata_field_order("overview", ["lc"])
        assert preview["success"], preview
        assert (preview["changed"], preview["kept"]) == (1, 1)
        assert preview["samples"][0]["game_id"] == first
        assert preview["samples"][0]["after"] == "LC text"
        assert {gid: _game(gid)["overview"] for gid in (first, second)} == before
        assert read_field_orders() == {}
        bad = api.preview_metadata_field_order("overview", ["lc", "lc"])
        assert bad["error_code"] == "duplicate_provider"
    finally:
        api.source_resolver.shutdown()


def test_apply_and_undo_keep_intervening_edits():
    api = _api()
    try:
        first = _two_source_game()
        second = _two_source_game()
        result = api.set_metadata_field_order("overview", ["lc"])
        assert result["success"] and result["changed"] and result["undo_token"]
        assert api.source_resolver.wait_idle()
        assert _game(first)["overview"] == "LC text"
        assert _game(second)["overview"] == "LC text"
        # The user edits one game before the Undo.
        assert api.update_game(second, {"overview": "Typed"})["success"]
        undone = api.undo_metadata_field_order(result["undo_token"])
        assert undone["success"], undone
        assert api.source_resolver.wait_idle()
        assert read_field_orders() == {}
        assert _game(first)["overview"] == "F95 text"
        assert _game(second)["overview"] == "Typed"
        # A token works once.
        again = api.undo_metadata_field_order(result["undo_token"])
        assert again["error_code"] == "undo_expired"
    finally:
        api.source_resolver.shutdown()


def test_undo_never_replaces_a_later_order_change():
    api = _api()
    try:
        first = api.set_metadata_field_order("overview", ["lc"])
        assert api.set_metadata_field_order("title", ["vndb"])["success"]
        assert api.set_metadata_field_order("overview", ["vndb"])["success"]
        refused = api.undo_metadata_field_order(first["undo_token"])
        assert refused["error_code"] == "changed_since"
        assert read_field_orders() == {"overview": ["vndb"], "title": ["vndb"]}
        reset = api.reset_metadata_field_orders()
        assert reset["success"] and reset["undo_token"]
        assert read_field_orders() == {}
        assert api.undo_metadata_field_order(reset["undo_token"])["success"]
        assert read_field_orders() == {"title": ["vndb"], "overview": ["vndb"]}
        assert api.source_resolver.wait_idle()
    finally:
        api.source_resolver.shutdown()


def test_one_order_for_all_fields_is_one_change_with_one_undo():
    api = _api()
    try:
        assert api.set_metadata_field_order("title", ["vndb"])["success"]
        before = read_field_orders()

        # One bad order refuses the whole change.
        for bad in (
            {"title": ["lc"], "engine": ["vndb"]},
            {"title": ["lc"], "tags": ["f95"]},
            {},
            ["title"],
            None,
        ):
            assert api.set_metadata_field_orders(bad)["success"] is False
            assert read_field_orders() == before

        saved = api.set_metadata_field_orders(
            {"title": ["lc", "f95"], "engine": ["lc", "f95"], "rating": []}
        )
        assert saved["success"] and saved["changed"]
        assert read_field_orders() == {"title": ["lc", "f95"], "engine": ["lc", "f95"]}

        # One Undo puts every earlier order back, the automatic ones included.
        assert api.undo_metadata_field_order(saved["undo_token"])["success"]
        assert read_field_orders() == before

        same = api.set_metadata_field_orders({"title": ["vndb"]})
        assert same["success"] and not same["changed"] and same["undo_token"] == ""
        assert api.source_resolver.wait_idle()
    finally:
        api.source_resolver.shutdown()


def test_follow_choice_stays_dormant_while_unavailable_and_resumes():
    api = _api()
    try:
        gid = _two_source_game()
        follow = api.set_game_field_choice(gid, "overview", "lc")
        assert follow["success"], follow
        assert _game(gid)["overview"] == "LC text"
        database.update_settings({"sources_off": json.dumps(["lc"])})
        _ = resolve_games([gid])
        assert _game(gid)["overview"] == "F95 text"
        explained = api.get_game_field_explanations(gid)
        overview = next(f for f in explained["fields"] if f["field"] == "overview")
        # A site turned off is not named (redesign-game-source-management).
        assert (overview["choice"], overview["dormant"]) == ("", "")
        assert overview["dormant_policy"] is True
        assert overview["site"] == "f95"
        assert _game(gid)[FIELD_CHOICES_COLUMN] == {"overview": "lc"}
        database.update_settings({"sources_off": "[]"})
        _ = resolve_games([gid])
        assert _game(gid)["overview"] == "LC text"
        # Inherit removes the choice; Undo restores it with update_game.
        inherit = api.set_game_field_choice(gid, "overview", "")
        assert inherit["success"]
        assert _game(gid)[FIELD_CHOICES_COLUMN] == {}
        assert api.update_game(gid, inherit["previous"])["success"]
        assert _game(gid)[FIELD_CHOICES_COLUMN] == {"overview": "lc"}
        # A listing that is not a source of the game is refused.
        missing = api.set_game_field_choice(gid, "overview", "dlsite:RJ01")
        assert missing["error_code"] == "unavailable_listing"
    finally:
        api.source_resolver.shutdown()


def test_follow_versus_copy_when_the_provider_changes():
    api = _api()
    try:
        followed = _two_source_game()
        copied = _two_source_game()
        assert api.set_game_field_choice(followed, "overview", "lc")["success"]
        assert api.copy_game_field_value(copied, "overview", "lc")["success"]
        for gid in (followed, copied):
            assert store_page_values_for_game(
                gid, "lc", _lc_id(gid), {"overview": "LC changed"}, read_at=AT_2
            )
        _ = resolve_games([followed, copied])
        assert _game(followed)["overview"] == "LC changed"
        assert _game(copied)["overview"] == "LC text"
    finally:
        api.source_resolver.shutdown()


def test_follow_refuses_a_locked_field():
    api = _api()
    try:
        gid = _two_source_game()
        _ = database.update_game(gid, {"locked_fields": ["overview"]})
        refused = api.set_game_field_choice(gid, "overview", "lc")
        assert refused["error_code"] == "field_locked"
        assert _game(gid)[FIELD_CHOICES_COLUMN] is None
    finally:
        api.source_resolver.shutdown()


# ---------------------------------------------------------------------------
# 1.5 Round trips: equal copy, deliberate blank, lock versus reset
# ---------------------------------------------------------------------------


def test_equal_copy_survives_restore_and_reset_undo_restores_the_marker():
    api = _api()
    try:
        gid = _two_source_game()
        f95_id = _f95_id(gid)
        assert api.copy_game_field_value(gid, "overview", "f95")["success"]
        assert _game(gid)["overview"] == "F95 text"
        # A restart runs the migration again; the marker and the text stay.
        database.init_db()
        _ = resolve_games([gid])
        assert _game(gid)[PERSONAL_FIELDS_COLUMN] == ["overview"]
        backup = build_library_backup({"sections": [SECTION_METADATA]})
        with closing(database.get_connection()) as conn, conn:
            conn.execute("DELETE FROM games")
        assert (
            apply_library_backup(backup, {"sections": [SECTION_METADATA]})["created"]
            == 1
        )
        restored = database.get_all_games()[0]
        rid = int(str(restored["id"]))
        assert restored[PERSONAL_FIELDS_COLUMN] == ["overview"]
        assert store_page_values_for_game(
            rid, "f95", f95_id, {"overview": "Provider changed"}, read_at=AT_2
        )
        _ = resolve_games([rid])
        assert _game(rid)["overview"] == "F95 text"
        explained = api.get_game_field_explanations(rid)
        overview = next(f for f in explained["fields"] if f["field"] == "overview")
        assert overview["personal"] and overview["user_set"]

        # Lock and Reset stay distinct: a lock keeps the marker and blocks Reset.
        _ = database.update_game(rid, {"locked_fields": ["overview"]})
        assert api.reset_game_fields(rid, ["overview"])["error_code"] == "field_locked"
        assert _game(rid)[PERSONAL_FIELDS_COLUMN] == ["overview"]
        _ = database.update_game(rid, {"locked_fields": []})
        assert _game(rid)[PERSONAL_FIELDS_COLUMN] == ["overview"]

        reset = api.reset_game_fields(rid, ["overview"])
        assert reset["success"] and reset["changed"]
        assert _game(rid)["overview"] == "Provider changed"
        assert _game(rid)[PERSONAL_FIELDS_COLUMN] == []
        assert api.update_game(rid, reset["previous"])["success"]
        game = _game(rid)
        assert game["overview"] == "F95 text"
        assert game[PERSONAL_FIELDS_COLUMN] == ["overview"]
        _ = resolve_games([rid])
        assert _game(rid)["overview"] == "F95 text"
    finally:
        api.source_resolver.shutdown()


def test_reset_then_undo_of_an_equal_copy_regains_its_marker():
    api = _api()
    try:
        gid = _two_source_game()
        assert api.copy_game_field_value(gid, "overview", "f95")["success"]
        reset = api.reset_game_fields(gid, ["overview"])
        # The text never changed, but the marker did: Undo is offered.
        assert reset["success"] and reset["changed"]
        assert _game(gid)["overview"] == "F95 text"
        assert _game(gid)[PERSONAL_FIELDS_COLUMN] == []
        assert api.update_game(gid, reset["previous"])["success"]
        assert _game(gid)[PERSONAL_FIELDS_COLUMN] == ["overview"]
        # No automatic baseline was adopted for the explicit copy.
        _ = resolve_games([gid])
        assert store_page_values_for_game(
            gid, "f95", _f95_id(gid), {"overview": "Later"}, read_at=AT_2
        )
        _ = resolve_games([gid])
        assert _game(gid)["overview"] == "F95 text"
    finally:
        api.source_resolver.shutdown()


def test_deliberate_blank_survives_backup_and_order_changes():
    api = _api()
    try:
        gid = _two_source_game()
        f95_id = _f95_id(gid)
        assert api.update_game(gid, {"overview": ""})["success"]
        backup = build_library_backup({"sections": [SECTION_METADATA]})
        with closing(database.get_connection()) as conn, conn:
            conn.execute("DELETE FROM games")
        _ = apply_library_backup(backup, {"sections": [SECTION_METADATA]})
        rid = int(str(database.get_all_games()[0]["id"]))
        assert store_page_values_for_game(
            rid, "f95", f95_id, {"overview": "F95 text"}, read_at=AT_2
        )
        assert api.set_metadata_field_order("overview", ["lc"])["success"]
        assert api.source_resolver.wait_idle()
        _ = resolve_games([rid])
        assert _game(rid)["overview"] == ""
    finally:
        api.source_resolver.shutdown()


# ---------------------------------------------------------------------------
# 2.1 Bridge validation and the UI's copy of the capability table
# ---------------------------------------------------------------------------


def test_bridge_rejects_invalid_payloads_without_writing():
    api = _api()
    try:
        gid = _two_source_game()
        cases = [
            api.set_metadata_field_order("overview", "lc"),
            api.set_metadata_field_order(None, ["lc"]),
            api.set_metadata_field_order("overview", [1]),
            api.preview_metadata_field_order("tags", ["f95"]),
            api.undo_metadata_field_order(42),
            api.set_game_field_choice("x", "overview", "lc"),
            api.set_game_field_choice(gid, "tags", "lc"),
            api.set_game_field_choice(gid, "overview", 3),
            api.set_game_field_choice(gid, "engine", "steam"),
            api.copy_game_field_value(gid, "overview", "nowhere"),
            api.copy_game_field_value(gid, "overview", None),
            api.copy_game_field_value(999, "overview", "f95"),
        ]
        assert all(result["success"] is False for result in cases)
        assert all(isinstance(result["error"], str) for result in cases)
        assert database.get_setting(FIELD_ORDER_SETTING) is None
        game = _game(gid)
        assert game[FIELD_CHOICES_COLUMN] is None
        assert game[PERSONAL_FIELDS_COLUMN] is None
    finally:
        api.source_resolver.shutdown()


def test_ui_capability_table_matches_the_provider_contracts():
    import re
    from pathlib import Path

    text = (
        Path(__file__).resolve().parents[1] / "ui" / "src" / "utils" / "fieldOrder.ts"
    ).read_text(encoding="utf-8")
    block = text[
        text.index("const CAPABLE") : text.index("};", text.index("const CAPABLE"))
    ]
    table = {
        field: re.findall(r'"([a-z0-9]+)"', sites)
        for field, sites in re.findall(r"(\w+): \[([^\]]*)\]", block)
    }
    assert table == {
        field: list(eligible_providers(field)) for field in ORDERABLE_FIELDS
    }


def test_field_undo_preserves_unrelated_edits_choices_and_origin():
    api = _api()
    try:
        gid = _two_source_game()
        origin = database.get_field_origins([gid])[gid]["overview"]
        follow = api.set_game_field_choice(gid, "overview", "lc")
        assert follow["success"]
        assert api.copy_game_field_value(gid, "developer", "lc")["success"]
        assert api.set_game_field_choice(gid, "title", "lc")["success"]
        assert api.update_game(gid, follow["previous"])["success"]
        game = _game(gid)
        assert game["overview"] == "F95 text"
        assert game["developer"] == "LC Dev"
        assert game[PERSONAL_FIELDS_COLUMN] == ["developer"]
        assert game[FIELD_CHOICES_COLUMN] == {"title": "lc"}
        assert database.get_field_origins([gid])[gid]["overview"] == origin
    finally:
        api.source_resolver.shutdown()


def test_field_undo_rejects_wrong_game_and_later_edit():
    api = _api()
    try:
        gid = _two_source_game()
        other = _two_source_game()
        copy = api.copy_game_field_value(gid, "overview", "lc")
        assert copy["success"]
        assert not api.update_game(other, copy["previous"])["success"]
        assert _game(other)["overview"] == "F95 text"
        database.update_game(gid, {"overview": "A later edit"})
        assert api.update_game(gid, copy["previous"])["error_code"] == "changed_since"
        assert _game(gid)["overview"] == "A later edit"
    finally:
        api.source_resolver.shutdown()


def test_invalid_copy_listing_never_falls_back_to_provider():
    api = _api()
    try:
        gid = _two_source_game()
        for bad_id in (True, [], {}, "x" * 1000, "   "):
            assert not api.copy_game_field_value(gid, "overview", "lc", bad_id)[
                "success"
            ]
        assert _game(gid)["overview"] == "F95 text"
        assert _game(gid)[PERSONAL_FIELDS_COLUMN] is None
    finally:
        api.source_resolver.shutdown()


def test_settings_only_import_reapplies_orders_to_existing_games(tmp_path, monkeypatch):
    api = _api()
    try:
        gid = _two_source_game()
        backup = _settings_backup(json.dumps({"overview": ["lc"]}))
        path = tmp_path / "settings.json"
        path.write_text(json.dumps(backup), encoding="utf-8")
        rebuilt = []
        monkeypatch.setattr(
            api, "_invalidate_discover_index", lambda: rebuilt.append(True)
        )
        monkeypatch.setattr(
            api.source_resolver, "enqueue", lambda ids: resolve_games(ids)
        )
        result = api.import_library_backup(
            str(path),
            {"sections": [SECTION_SETTINGS_GENERAL], "merge_mode": "overwrite"},
        )
        assert result["success"], result
        assert read_field_orders() == {"overview": ["lc"]}
        assert _game(gid)["overview"] == "LC text"
        assert rebuilt
    finally:
        api.source_resolver.shutdown()
