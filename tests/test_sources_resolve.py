# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json


from core import database
from core.api import Api
from core.sources import (
    SourceRef,
    apply_choice,
    choose,
    effective_primary,
    merge_source_values,
    user_set_fields,
)
from core.thread_details import BASELINE_COLUMN


def test_effective_primary_default_chosen_and_missing():
    lc = SourceRef("lc", "5583", "https://lewdcorner.com/threads/5583/")
    dlsite = SourceRef(
        "dlsite", "RJ01", "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html"
    )
    f95 = SourceRef("f95", "72813", "https://f95zone.to/threads/72813/")

    assert effective_primary([]) == ""
    assert effective_primary([dlsite, lc]) == "lc"
    assert effective_primary([f95, dlsite], "dlsite") == "dlsite"
    # Chosen primary no longer active -> falls back to default order.
    assert effective_primary([f95, dlsite], "lc") == "f95"


def test_choose_primary_fallback_empty_skip_and_rating_pair():
    f95 = SourceRef("f95", "1", "https://f95zone.to/threads/1/")
    lc = SourceRef("lc", "2", "https://lewdcorner.com/threads/2/")
    dlsite = SourceRef(
        "dlsite", "RJ01", "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html"
    )
    values = {
        "f95": {
            "title": "F95 Title",
            "developer": "F95 Dev",
            "overview": "F95 Overview",
            "rating": "4.4/5 (120 reviews)",
            "rating_count": 120,
            "values_at": "2026-11-20T00:00:00Z",
        },
        "lc": {
            "title": "LC Title",
            "rating": "4.0/5",
            "rating_count": None,
            "values_at": "2026-11-21T00:00:00Z",
        },
        "dlsite": {
            "title": "DLsite Title",
            "developer": "DLsite Circle",
            "cover_image_path": "https://img.dlsite.jp/a.jpg",
            "values_at": "2026-11-20T00:00:00Z",
        },
    }

    # Default primary is F95.
    chosen = choose({}, [f95, dlsite], values)
    assert chosen["title"] == "F95 Title"
    assert chosen["developer"] == "F95 Dev"
    assert chosen["cover_image_path"] == "https://img.dlsite.jp/a.jpg"
    assert chosen["rating"] == "4.4/5 (120 reviews)"
    assert chosen["rating_count"] == 120
    assert "engine" not in chosen  # no source gave engine

    # Primary DLsite wins where it has values; F95 fills overview and rating.
    chosen_dl = choose({"primary_source": "dlsite"}, [f95, dlsite], values)
    assert chosen_dl["title"] == "DLsite Title"
    assert chosen_dl["developer"] == "DLsite Circle"
    assert chosen_dl["overview"] == "F95 Overview"
    assert chosen_dl["rating"] == "4.4/5 (120 reviews)"
    assert chosen_dl["rating_count"] == 120

    # Primary LC: rating and rating_count move together as one field (count becomes None).
    chosen_lc = choose({"primary_source": "lc"}, [f95, lc], values)
    assert chosen_lc["rating"] == "4.0/5"
    assert chosen_lc["rating_count"] is None
    assert chosen_lc["rating_updated_at"] == "2026-11-21T00:00:00Z"

    # Chosen primary missing -> falls back to F95.
    chosen_missing = choose({"primary_source": "vndb"}, [f95, dlsite], values)
    assert chosen_missing["title"] == "F95 Title"


def test_apply_choice_baseline_rules():
    # 1. Empty fields take chosen value and record baseline.
    chosen1 = {
        "developer": "Studio A",
        "cover_image_path": "https://example.com/a.jpg",
        "rating": "4.4/5 (10 reviews)",
        "rating_count": 10,
        "rating_updated_at": "2026-11-01T00:00:00Z",
    }
    updates1 = apply_choice(
        {"developer": "", "cover_image_path": "", "rating": ""}, chosen1
    )
    assert updates1["developer"] == "Studio A"
    assert updates1["cover_image_path"] == "https://example.com/a.jpg"
    assert updates1["rating"] == "4.4/5 (10 reviews)"
    assert updates1["rating_count"] == 10
    assert json.loads(str(updates1[BASELINE_COLUMN]))["developer"] == "Studio A"

    # 2. Untouched field follows source change.
    row = {**updates1}
    chosen2 = {
        "developer": "Studio A Games",
        "cover_image_path": "https://example.com/b.jpg",
    }
    updates2 = apply_choice(row, chosen2)
    assert updates2["developer"] == "Studio A Games"
    assert updates2["cover_image_path"] == "https://example.com/b.jpg"

    # 3. User-edited field stays; cleared field stays empty.
    row_edited = {**row, **updates2, "developer": "My Dev", "cover_image_path": ""}
    chosen3 = {
        "developer": "Studio C",
        "cover_image_path": "https://example.com/c.jpg",
    }
    updates3 = apply_choice(row_edited, chosen3)
    assert "developer" not in updates3
    assert "cover_image_path" not in updates3
    assert user_set_fields(row_edited, chosen3) == {
        "developer": "Studio C",
        "cover_image_path": "https://example.com/c.jpg",
    }

    # 4. No baseline + equal value records baseline so it follows later snapshots.
    row_equal = {"developer": "Studio X", BASELINE_COLUMN: None}
    u_eq = apply_choice(row_equal, {"developer": "Studio X"})
    assert "developer" not in u_eq
    assert json.loads(str(u_eq[BASELINE_COLUMN]))["developer"] == "Studio X"
    u_follow = apply_choice({**row_equal, **u_eq}, {"developer": "Studio X Games"})
    assert u_follow["developer"] == "Studio X Games"

    # 5. No baseline + different non-empty value counts as user-set.
    row_diff = {"developer": "My Dev", BASELINE_COLUMN: None}
    assert apply_choice(row_diff, {"developer": "Studio X"}) == {}
    assert user_set_fields(row_diff, {"developer": "Studio X"}) == {
        "developer": "Studio X"
    }

    # 6. No source value keeps current value.
    assert apply_choice({"developer": "Old Dev", BASELINE_COLUMN: None}, {}) == {}

    # 7. Force reset overwrites user-set value and resumes following.
    reset = apply_choice(row_edited, chosen3, force_fields=frozenset({"developer"}))
    assert reset["developer"] == "Studio C"
    assert json.loads(str(reset[BASELINE_COLUMN]))["developer"] == "Studio C"


def test_merge_source_values_newer_page_and_newer_catalog():
    catalog_old = {
        "cover_image_path": "https://cat/old.jpg",
        "rating": "4.2/5 (50 reviews)",
        "rating_count": 50,
        "overview": "Catalog overview",
    }
    page_newer = {
        "cover_image_path": "https://page/new.jpg",
        "rating": "4.5/5 (100 reviews)",
        "rating_count": 100,
    }
    # Newer page cover/rating wins over older catalog, while catalog overview stays.
    merged, merged_at = merge_source_values(
        catalog_old,
        "2026-11-01T12:00:00Z",
        page_newer,
        "2026-11-02T12:00:00Z",
    )
    assert merged["cover_image_path"] == "https://page/new.jpg"
    assert merged["rating"] == "4.5/5 (100 reviews)"
    assert merged["rating_count"] == 100
    assert merged["overview"] == "Catalog overview"
    assert merged_at == "2026-11-02T12:00:00Z"

    # An older catalog arriving after the newer page does NOT replace page cover/rating.
    merged_again, merged_at_again = merge_source_values(
        merged,
        merged_at,
        {"cover_image_path": "https://cat/stale.jpg", "language": "English"},
        "2026-11-01T12:00:00Z",
    )
    assert merged_again["cover_image_path"] == "https://page/new.jpg"
    assert merged_again["language"] == "English"
    assert merged_at_again == "2026-11-02T12:00:00Z"

    # A newer catalog rating wins over an older page rating.
    merged_newer_cat, merged_at_cat = merge_source_values(
        merged,
        merged_at,
        {"rating": "4.8/5 (200 reviews)", "rating_count": 200},
        "2026-11-05T12:00:00Z",
    )
    assert merged_newer_cat["rating"] == "4.8/5 (200 reviews)"
    assert merged_newer_cat["rating_count"] == 200
    assert merged_at_cat == "2026-11-05T12:00:00Z"

    # Newer catalog with same 1dp rating and no review count preserves existing count.
    merged_no_count, _ = merge_source_values(
        merged_newer_cat,
        merged_at_cat,
        {"rating": "4.8/5", "rating_count": None},
        "2026-11-06T12:00:00Z",
    )
    assert merged_no_count["rating"] == "4.8/5 (200 reviews)"
    assert merged_no_count["rating_count"] == 200


def test_refresh_f95_info_stores_page_values_and_keeps_undo(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    database.update_setting("onboarding", "done")
    url = "https://f95zone.to/threads/my-game.555/"
    game_id = database.add_game(
        "My Game",
        "/games/my.exe",
        f95_url=url,
        cover_image="https://old/cover.jpg",
        tags="3dcg",
    )
    assert game_id is not None

    api = Api()
    monkeypatch.setattr(api.cover_cache, "wake", lambda: None)
    metadata = {
        "success": True,
        "title": "My Game [v1.0] [Page Dev]",
        "cover_image": "https://page/new-cover.jpg",
        "engine": "Ren'Py",
        "rating": 4.7,
        "rating_count": "88 reviews",
        "tags": ["3dcg", "rpg"],
    }
    previous = api._refresh_f95_info_for_url(url, metadata)
    assert game_id in previous
    assert previous[game_id]["cover_image_path"] == "https://old/cover.jpg"
    assert (
        database.get_game(game_id)["cover_image_path"] == "https://page/new-cover.jpg"
    )

    # Undo restores old cover and tags.
    database.update_game(game_id, previous[game_id])
    assert database.get_game(game_id)["cover_image_path"] == "https://old/cover.jpg"

    # Page values were recorded in game_source_state with a read time.
    states = database.get_game_source_states([game_id])[game_id]
    assert "f95" in states
    assert states["f95"]["external_id"] == "555"
    assert states["f95"]["values_at"] != ""
    f95_vals = states["f95"]["field_values"]
    assert f95_vals["cover_image_path"] == "https://page/new-cover.jpg"
    assert f95_vals["developer"] == "Page Dev"
    assert f95_vals["rating"] == "4.7/5 (88 reviews)"
    assert f95_vals["rating_count"] == 88


def test_apply_choice_respects_locks_for_pinned_blanks_and_rating_tuple():
    # Pinning an identical value keeps both value and baseline unchanged when
    # a newer snapshot supplies a different title.
    pinned_row = {
        "title": "Catalog Title",
        "developer": "Old Dev",
        "overview": "",
        "rating": "4.2/5 (100 reviews)",
        "rating_count": 100,
        "rating_updated_at": "2026-10-01T00:00:00Z",
        "metadata_locked": 0,
        "locked_fields": ["title", "overview", "rating"],
        BASELINE_COLUMN: json.dumps({"title": "Catalog Title", "developer": "Old Dev"}),
    }
    chosen = {
        "title": "New Snapshot Title",
        "developer": "New Dev",
        "overview": "First overview from source",
        "rating": "4.9/5 (900 reviews)",
        "rating_count": 900,
        "rating_updated_at": "2026-12-01T00:00:00Z",
    }
    updates = apply_choice(pinned_row, chosen)
    # Only unlocked developer changes.
    assert updates["developer"] == "New Dev"
    assert "title" not in updates
    assert "overview" not in updates
    assert "rating" not in updates
    assert "rating_count" not in updates
    assert "rating_updated_at" not in updates
    # Baseline for locked title stays unchanged; locked blank overview records
    # no baseline; locked rating records no baseline.
    baseline = json.loads(str(updates[BASELINE_COLUMN]))
    assert baseline["title"] == "Catalog Title"
    assert baseline["developer"] == "New Dev"
    assert "overview" not in baseline
    assert "rating" not in baseline

    # Even force_fields cannot bypass a lock (e.g. Refresh F95 info or reset).
    forced = apply_choice(
        pinned_row,
        chosen,
        force_fields=frozenset({"title", "overview", "rating"}),
    )
    assert "title" not in forced
    assert "overview" not in forced
    assert "rating" not in forced
    assert "rating_count" not in forced

    # Whole-game lock suppresses every field and leaves baseline untouched.
    game_locked = {
        **pinned_row,
        "metadata_locked": 1,
        "locked_fields": [],
    }
    assert apply_choice(game_locked, chosen) == {}


def test_merge_thread_details_respects_locks():
    from core.thread_details import merge_thread_details

    row = {
        "aliases": "[]",
        "external_links": "[]",
        "version": "",
        "thread_completed": 0,
        "metadata_locked": 0,
        "locked_fields": ["aliases"],
        BASELINE_COLUMN: None,
    }
    catalog = {
        "aliases": ["Alias One"],
        "external_links": ["https://example.com/dev"],
        "version": "1.2",
        "thread_completed": 1,
    }
    updates = merge_thread_details(row, catalog)
    assert "aliases" not in updates
    assert json.loads(str(updates["external_links"])) == ["https://example.com/dev"]
    assert updates["version"] == "1.2"
    assert updates["thread_completed"] == "1"
    baseline = json.loads(str(updates[BASELINE_COLUMN]))
    assert "aliases" not in baseline

    # Under whole-game lock, descriptive details stay suppressed while
    # operational version and thread_completed still update.
    locked_all = {**row, "metadata_locked": 1, "locked_fields": []}
    updates_all = merge_thread_details(locked_all, catalog)
    assert "aliases" not in updates_all
    assert "external_links" not in updates_all
    assert updates_all["version"] == "1.2"
    assert updates_all["thread_completed"] == "1"
