# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import itertools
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
from core.sources.evidence import Observation, freshest
from core.sources.fields import AcquisitionPath
from core.sources.selection import Candidate, SelectionInputs, select_fields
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


# --- Shared selector (metadata-resolution foundations, task 2.1) ---

_F95 = SourceRef("f95", "100", "https://f95zone.to/threads/100/")
_DLSITE = SourceRef(
    "dlsite", "RJ01", "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html"
)
_VNDB = SourceRef("vndb", "v1", "https://vndb.org/v1")


def test_selection_ignores_input_order():
    values = {
        "f95": {"developer": "F95 Dev", "rating": "4.0/5", "rating_count": None},
        "dlsite": {
            "title": "DL Title",
            "rating": "4.6/5 (12 reviews)",
            "rating_count": 12,
        },
        "vndb": {"title": "VN Title", "overview": "VN overview"},
    }
    expected = choose({}, [_F95, _DLSITE, _VNDB], values)
    assert expected["title"] == "DL Title"
    for refs in itertools.permutations([_F95, _DLSITE, _VNDB]):
        shuffled = dict(reversed(list(values.items())))
        assert choose({}, list(refs), shuffled) == expected
        assert choose({"primary_source": "vndb"}, list(refs), values)["title"] == (
            "VN Title"
        )


def test_rating_and_count_stay_paired():
    values = {
        # The selected rating has no count; another provider has one.
        "f95": {"rating": "4.0/5", "rating_count": None},
        "dlsite": {"rating": "4.6/5 (12 reviews)", "rating_count": 12},
    }
    chosen = choose({}, [_F95, _DLSITE], values)
    assert (chosen["rating"], chosen["rating_count"]) == ("4.0/5", None)
    chosen = choose({"primary_source": "dlsite"}, [_F95, _DLSITE], values)
    assert (chosen["rating"], chosen["rating_count"]) == ("4.6/5 (12 reviews)", 12)


def test_empty_candidates_retain_the_library_value():
    decisions = select_fields(
        SelectionInputs([], current={"title": "Mine", "rating": "", "overview": ""})
    )
    assert decisions["title"].reason == "retained"
    assert decisions["title"].value == "Mine"
    assert not decisions["title"].has_candidate
    assert decisions["overview"].value == ""
    assert choose({"title": "Mine"}, [], {}) == {}


def test_explicit_primary_selected_protected_and_automatic_reasons():
    candidates = [
        Candidate("f95", "100", {"title": "F95 Title", "overview": "F95 text"}),
        Candidate("vndb", "v1", {"title": "VN Title", "developer": "VN Dev"}),
    ]
    automatic = select_fields(SelectionInputs(candidates))
    assert automatic["title"].reason == "automatic"
    assert automatic["title"].site == "f95"
    # A default is shown as automatic, never as an explicit primary.
    inherited = select_fields(SelectionInputs(candidates, explicit_primary="vndb"))
    assert (inherited["title"].site, inherited["title"].reason) == ("vndb", "inherited")
    # The explicit primary lacks an overview: the built-in order fills it.
    assert (inherited["overview"].site, inherited["overview"].reason) == (
        "f95",
        "automatic",
    )
    selected = select_fields(
        SelectionInputs(candidates, field_choice={"title": "vndb"})
    )
    assert (selected["title"].site, selected["title"].reason) == ("vndb", "selected")
    protected = select_fields(
        SelectionInputs(
            candidates, protected=frozenset({"title"}), current={"title": "Mine"}
        )
    )
    assert protected["title"].reason == "protected"
    assert (protected["title"].value, protected["title"].candidate) == (
        "Mine",
        "F95 Title",
    )
    restricted = select_fields(
        SelectionInputs(candidates, restricted=frozenset({("f95", "title")}))
    )
    assert restricted["title"].site == "vndb"


def test_equal_observation_times_resolve_the_same_way_in_any_order():
    at = "2026-11-10T00:00:00Z"
    catalog = Observation("f95", "100", "title", AcquisitionPath.CATALOG, at, "Copy")
    page = Observation("f95", "100", "title", AcquisitionPath.PAGE, at, "Direct")
    unknown = Observation("f95", "100", "title", AcquisitionPath.LIVE, "", "No time")
    other = Observation("f95", "099", "title", AcquisitionPath.PAGE, at, "Other id")
    for items in itertools.permutations([catalog, page, unknown]):
        assert freshest(items) == page
    # Same time and path: the smaller listing identity is the stable tie break.
    for items in itertools.permutations([page, other]):
        assert freshest(items) == other
    # A known time outranks an unknown one, whatever the path.
    assert freshest([unknown, catalog]) == catalog
    assert freshest([]) is None


def test_invalid_observation_time_cannot_displace_a_known_time():
    known = Observation(
        "vndb",
        "v1",
        "title",
        AcquisitionPath.CATALOG,
        "2026-01-01T11:00:00Z",
        "Original",
    )
    invalid = Observation(
        "vndb", "v1", "title", AcquisitionPath.LIVE, "unknown", "Older"
    )
    assert freshest([invalid, known]) == known


def test_restricted_purchase_does_not_supply_projection_values():
    from core.sources.field_state import overlay_evidence

    purchase = Observation(
        "dlsite",
        "RJ123456",
        "title",
        AcquisitionPath.PURCHASE,
        "2026-01-02",
        "Personal",
    )
    catalog = Observation(
        "dlsite", "RJ123456", "title", AcquisitionPath.CATALOG, "2026-01-01", "Public"
    )
    allowed = frozenset({AcquisitionPath.CATALOG})
    hidden, _ = overlay_evidence({"title": "Personal"}, [purchase], allowed)
    assert not hidden
    shown, evidence = overlay_evidence(
        {"title": "Personal"}, [purchase, catalog], allowed
    )
    assert shown["title"] == "Public" and evidence["title"].path == "catalog"


# configure-metadata-preferences: global field orders and per-game choices.
_CANDIDATES = [
    Candidate("f95", "100", {"title": "F95", "overview": "F95 text"}),
    Candidate("dlsite", "RJ01", {"title": "DL", "overview": "DL text"}),
    Candidate("vndb", "v1", {"title": "VN", "overview": ""}),
]


def test_order_per_field_and_precedence():
    orders = {"overview": ["vndb", "dlsite"]}
    decided = select_fields(SelectionInputs(_CANDIDATES, field_orders=orders))
    # The order applies to the overview only; VNDB has none, DLsite is next.
    assert (decided["overview"].site, decided["overview"].reason) == (
        "dlsite",
        "ordered",
    )
    assert (decided["title"].site, decided["title"].reason) == ("f95", "automatic")
    # An explicit primary comes before the global order.
    primary = select_fields(
        SelectionInputs(_CANDIDATES, field_orders=orders, explicit_primary="f95")
    )
    assert (primary["overview"].site, primary["overview"].reason) == (
        "f95",
        "inherited",
    )
    # The game's own choice comes before both.
    chosen = select_fields(
        SelectionInputs(
            _CANDIDATES,
            field_orders=orders,
            explicit_primary="f95",
            field_choice={"overview": "dlsite:rj01"},
        )
    )
    assert (chosen["overview"].site, chosen["overview"].reason) == (
        "dlsite",
        "selected",
    )
    # A choice of another listing stays dormant and the fallback is explained.
    dormant = select_fields(
        SelectionInputs(_CANDIDATES, field_choice={"overview": "dlsite:RJ99"})
    )
    assert dormant["overview"].site == "f95"
    assert dormant["overview"].dormant == "dlsite:RJ99"


def test_paired_rating_follows_its_order():
    candidates = [
        Candidate("f95", "100", {"rating": "4.0/5", "rating_count": None}),
        Candidate("steam", "1", {"rating": "90%", "rating_count": 1200}),
    ]
    decided = select_fields(
        SelectionInputs(candidates, field_orders={"rating": ["steam"]})
    )
    assert (decided["rating"].value, decided["rating"].rating_count) == ("90%", 1200)


def test_catalog_text_matches_full_decisions_with_one_listing():
    from core.sources.selection import catalog_values

    fields = ("title", "cover_image_path", "developer", "engine")
    orders = {"title": ["steam", "vndb"], "developer": ["itch"]}
    candidates = [
        Candidate(
            "vndb", "v10", {"title": "  Title  ", "developer": None, "engine": " "}
        )
    ]
    decisions = select_fields(
        SelectionInputs(candidates, fields=fields, field_orders=orders)
    )
    assert catalog_values(candidates, fields, orders) == {
        name: decisions[name].value for name in fields
    }
