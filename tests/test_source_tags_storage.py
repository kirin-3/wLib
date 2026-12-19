# SPDX-License-Identifier: GPL-3.0-or-later
"""`games.source_tags`: migration, update, backups and sync (multi-source-tags)."""

import json
from pathlib import Path

from core import database
from core.api import Api
from core.backup_format import BACKUP_FORMAT, BACKUP_FORMAT_VERSION
from core.database import (
    SYNC_GAME_COLUMNS,
    add_game,
    get_all_games,
    get_connection,
    get_game,
    init_db,
    update_game,
)
from core.library_backup import SECTION_METADATA
from core.library_sync import SyncConflict, SyncManager

DLSITE_LIST = '{"dlsite": ["moe"]}'


def _drop_source_tags_column() -> None:
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN source_tags")
        conn.commit()
    finally:
        conn.close()


def test_migration_adds_source_tags_and_update_game_sets_it():
    init_db()
    game_id = add_game("Old", "/tmp/old.exe", tags="3dcg")
    assert game_id is not None
    _drop_source_tags_column()

    init_db()

    game = get_game(game_id) or {}
    assert game["source_tags"] is None
    assert game["tags"] == "3dcg"
    assert update_game(game_id, {"source_tags": {"vndb": ["a", "A"]}}) == {
        "source_tags": '{"vndb": ["a"]}'
    }
    assert update_game(game_id, {"source_tags": None}) == {"source_tags": None}
    assert (get_game(game_id) or {})["source_tags"] is None
    assert "source_tags" in SYNC_GAME_COLUMNS


def test_migration_seeds_the_lc_list_from_the_lc_fill():
    init_db()
    lc_id = add_game("LC", "", tags="3d-game, big-tits")
    plain_id = add_game("Plain", "", tags="mine")
    assert lc_id is not None and plain_id is not None
    _ = update_game(
        lc_id,
        {"thread_details_baseline": json.dumps({"tags": "3d-game, big-tits"})},
    )
    _ = update_game(
        plain_id, {"thread_details_baseline": json.dumps({"overview": "x"})}
    )
    _drop_source_tags_column()

    init_db()

    lc_game = get_game(lc_id) or {}
    assert lc_game["tags"] == "3d-game, big-tits"
    assert json.loads(str(lc_game["source_tags"])) == {"lc": ["3d-game", "big-tits"]}
    assert (get_game(plain_id) or {})["source_tags"] is None


def _base_backup(games: list[dict[str, object]]) -> dict[str, object]:
    return {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "exported_at": "2026-11-29T12:00:00",
        "app": {"name": "wLib", "version": "test"},
        "selected_sections": [SECTION_METADATA],
        "games": games,
    }


def test_source_tags_round_trip_in_backups(tmp_path: Path):
    init_db()
    game_id = add_game("Kept", "", f95_url="https://f95zone.to/threads/kept.900/")
    assert game_id is not None
    _ = update_game(
        game_id, {"tags": "3dcg, moe", "f95_tags": "3dcg", "source_tags": DLSITE_LIST}
    )
    api = Api()
    exported = api.export_library_backup(destination_path=str(tmp_path / "s.json"))
    assert exported["success"] is True
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    assert backup["games"][0]["metadata"]["source_tags"] == DLSITE_LIST

    _ = update_game(game_id, {"source_tags": None})
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert (get_game(game_id) or {})["source_tags"] == DLSITE_LIST


def test_older_backup_keeps_local_lists_and_gives_new_games_none(tmp_path: Path):
    init_db()
    url = "https://f95zone.to/threads/kept.901/"
    game_id = add_game("Kept", "", f95_url=url)
    assert game_id is not None
    _ = update_game(game_id, {"source_tags": DLSITE_LIST})
    path = tmp_path / "old.json"
    path.write_text(
        json.dumps(
            _base_backup(
                [
                    {"metadata": {"title": "Kept", "f95_url": url, "tags": "moe"}},
                    {
                        "metadata": {
                            "title": "New Game",
                            "f95_url": "https://f95zone.to/threads/new.902/",
                            "tags": "rpg",
                        }
                    },
                ]
            )
        ),
        encoding="utf-8",
    )
    assert Api().import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    games = {str(game["title"]): game for game in get_all_games()}
    assert games["Kept"]["source_tags"] == DLSITE_LIST
    assert games["New Game"]["source_tags"] is None


class _MemoryLocation:
    def __init__(self) -> None:
        self.data: bytes | None = None
        self.rev: str | None = None

    def revision(self) -> str | None:
        return self.rev

    def read(self) -> tuple[bytes | None, str | None]:
        return self.data, self.rev

    def write(self, data: bytes, expected_revision: str | None) -> str:
        if expected_revision != self.rev:
            raise SyncConflict()
        self.data = data
        self.rev = str(int(self.rev or 0) + 1)
        return self.rev


def _manager(location: _MemoryLocation) -> SyncManager:
    database.update_setting("sync_location", "folder")
    return SyncManager(location)  # pyright: ignore[reportArgumentType]


def test_sync_carries_source_tags_and_the_setting(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "device-a.db"))
    init_db()
    location = _MemoryLocation()
    game_id = add_game(
        "Synced", "/games/a.exe", f95_url="https://f95zone.to/threads/synced.903/"
    )
    assert game_id is not None
    _ = update_game(
        game_id, {"tags": "3dcg, moe", "f95_tags": "3dcg", "source_tags": DLSITE_LIST}
    )
    database.update_setting("source_tags_enabled", "false")
    assert _manager(location).run()["state"] == "idle"
    assert location.data is not None
    pushed = json.loads(location.data)
    assert pushed["games"][0]["metadata"]["source_tags"] == DLSITE_LIST
    assert pushed["settings"]["general"]["source_tags_enabled"] == "false"

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "device-b.db"))
    init_db()
    assert _manager(location).run()["state"] == "idle"
    game = get_all_games()[0]
    assert (game["tags"], game["source_tags"]) == ("3dcg, moe", DLSITE_LIST)
    assert database.get_setting("source_tags_enabled") == "false"

    # A change of only the lists counts as a local change to push.
    other = _manager(location)
    _ = update_game(int(str(game["id"])), {"source_tags": '{"dlsite": []}'})
    assert other.local_changed()


# customize-game-artwork-and-tags: tag policy and explicit personal edits


def _tag_state(game_id: int) -> dict[str, object]:
    return {str(game["id"]): game for game in get_all_games()}[str(game_id)]


def _edits(game_id: int) -> dict[str, object]:
    raw = (get_game(game_id) or {})["tag_edits"]
    return json.loads(str(raw)) if raw else {}


def _drop_tag_policy_columns() -> None:
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN tag_policy")
        conn.execute("ALTER TABLE games DROP COLUMN tag_edits")
        conn.commit()
    finally:
        conn.close()


def test_migration_adds_the_tag_policy_columns_and_update_game_normalizes():
    init_db()
    game_id = add_game("Old", "", tags="3dcg")
    assert game_id is not None
    _drop_tag_policy_columns()
    init_db()
    init_db()  # safe to run again
    game = get_game(game_id) or {}
    assert (game["tag_policy"], game["tag_edits"]) == ("", "")
    assert {"tag_policy", "tag_edits"} <= set(SYNC_GAME_COLUMNS)

    applied = update_game(
        game_id,
        {"tag_policy": {"mode": "selected", "sources": ["dlsite", "bogus", "dlsite"]}},
    )
    assert json.loads(str(applied["tag_policy"])) == {
        "mode": "selected",
        "sources": ["dlsite"],
    }
    assert update_game(game_id, {"tag_policy": None}) == {"tag_policy": ""}
    # A never-written game exports null; an explicit reset exports the default.
    assert _tag_state(game_id)["tag_policy"] is None
    _ = update_game(game_id, {"tag_policy": {}})
    assert _tag_state(game_id)["tag_policy"] == {
        "mode": "all",
        "sources": [],
        "exclude": [],
    }


def _listed_game() -> int:
    game_id = add_game("Listed", "", f95_url="https://f95zone.to/threads/listed.910/")
    assert game_id is not None
    _ = update_game(
        game_id,
        {
            "tags": "3dcg, moe, pure love",
            "f95_tags": "3dcg",
            "source_tags": '{"dlsite": ["moe", "pure love"]}',
        },
    )
    return game_id


def test_a_user_edit_is_recorded_apart_from_the_source_lists():
    init_db()
    game_id = _listed_game()
    api = Api()
    res = api.update_game(
        game_id, {"tags": "3dcg, pure love, mine", "tags_user_edited": True}
    )
    assert res["success"] is True
    game = get_game(game_id) or {}
    # The lists stay as the sources gave them.
    assert game["source_tags"] == '{"dlsite": ["moe", "pure love"]}'
    assert _edits(game_id) == {
        "removed": ["moe"],
        "added": ["mine"],
        "visible": ["3dcg", "pure love", "mine"],
    }

    # Undo through an edit back: the removal ends, the addition goes.
    assert api.update_game(
        game_id, {"tags": "3dcg, moe, pure love", "tags_user_edited": True}
    )["success"]
    assert _edits(game_id)["removed"] == [] and _edits(game_id)["added"] == []


def _reconcile(game_id: int, answers: dict[str, list[str]], **kwargs: object):
    from core.source_tags import reconcile_row

    game = get_game(game_id) or {}
    updates = reconcile_row(game, answers, others_enabled=True, **kwargs)  # pyright: ignore[reportArgumentType]
    if updates:
        _ = update_game(game_id, updates)
    return get_game(game_id) or {}


def test_a_removed_tag_stays_removed_when_its_source_lists_it_again():
    init_db()
    game_id = _listed_game()
    assert Api().update_game(
        game_id, {"tags": "3dcg, pure love", "tags_user_edited": True}
    )["success"]
    # DLsite drops "moe", then lists it again: it stays removed.
    assert _reconcile(game_id, {"dlsite": ["pure love"]})["tags"] == "3dcg, pure love"
    game = _reconcile(game_id, {"dlsite": ["pure love", "moe", "outdoor"]})
    assert game["tags"] == "3dcg, pure love, outdoor"


def test_a_personal_addition_stays_after_a_source_lists_and_drops_it():
    init_db()
    game_id = _listed_game()
    assert Api().update_game(
        game_id,
        {"tags": "3dcg, moe, pure love, netorare", "tags_user_edited": True},
    )["success"]
    _ = _reconcile(game_id, {"dlsite": ["moe", "pure love", "netorare"]})
    game = _reconcile(game_id, {"dlsite": ["moe", "pure love"]})
    assert game["tags"] == "3dcg, moe, pure love, netorare"


def test_locked_tags_keep_the_edit_record():
    init_db()
    game_id = _listed_game()
    assert Api().update_game(
        game_id, {"tags": "3dcg, pure love", "tags_user_edited": True}
    )["success"]
    before = get_game(game_id) or {}
    _ = update_game(game_id, {"locked_fields": ["tags"]})
    from core.sources.service import merge_game_tags

    locked = {**before, "locked_fields": '["tags"]'}
    assert merge_game_tags(locked, [], {}, catalog_on=True, tags_enabled=True) == {}


def test_an_older_file_keeps_local_tag_choices_and_its_edits_are_read(tmp_path: Path):
    init_db()
    game_id = _listed_game()
    url = "https://f95zone.to/threads/listed.910/"
    api = Api()
    assert api.set_game_tag_policy(game_id, {"exclude": ["outdoor"]})["success"]
    policy = (get_game(game_id) or {})["tag_policy"]
    # An older wLib removed "moe" on another device: its file has no tag keys.
    path = tmp_path / "old.json"
    path.write_text(
        json.dumps(
            _base_backup(
                [
                    {
                        "metadata": {
                            "title": "Listed",
                            "f95_url": url,
                            "tags": "3dcg, pure love",
                            "tags_user_edited": True,
                        }
                    }
                ]
            )
        ),
        encoding="utf-8",
    )
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    game = get_game(game_id) or {}
    assert game["tag_policy"] == policy
    assert game["tags"] == "3dcg, pure love"
    # The next merge reads the older device's removal as the user's.
    game = _reconcile(game_id, {"dlsite": ["moe", "pure love", "outdoor"]})
    assert game["tags"] == "3dcg, pure love"
    assert _edits(game_id)["removed"] == ["moe"]


def test_tag_choices_round_trip_and_an_explicit_reset_travels(tmp_path: Path):
    init_db()
    game_id = _listed_game()
    api = Api()
    assert api.set_game_tag_policy(game_id, {"mode": "selected", "sources": ["f95"]})[
        "success"
    ]
    exported = api.export_library_backup(destination_path=str(tmp_path / "b.json"))
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    metadata = backup["games"][0]["metadata"]
    assert metadata["tag_policy"] == {
        "mode": "selected",
        "sources": ["f95"],
        "exclude": [],
    }
    assert metadata["tag_edits"]["visible"] == ["3dcg"]

    _ = update_game(game_id, {"tag_policy": None, "tag_edits": None})
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    game = get_game(game_id) or {}
    assert json.loads(str(game["tag_policy"])) == {
        "mode": "selected",
        "sources": ["f95"],
    }

    metadata["tag_policy"] = {}
    path.write_text(json.dumps(backup), encoding="utf-8")
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert (get_game(game_id) or {})["tag_policy"] == "{}"
