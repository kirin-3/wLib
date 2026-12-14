# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for offline game thread matching (`core/game_match.py`)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from core import catalog_discover
from core.game_match import (
    ExactNameCache,
    ScoredCandidate,
    decide,
    dlsite_codes,
    folder_name_for_exe,
    match_name,
    query_name,
    similarity,
    squash,
)


# --- Task 1.1: pure text helpers --------------------------------------------


def test_squash_ignores_case_accents_spaces_and_punctuation():
    title, version = query_name("BeingADIK_0.10.0")
    assert version == "0.10.0"
    assert squash(title) == squash("Being a DIK")
    assert squash("Café-Résumé! 2") == "caferesume2"


def test_squash_keeps_cjk_characters():
    title, version = query_name("ErodedTwins-公国陥落編-v1.03")
    assert version == "1.03"
    sq = squash(title)
    assert "公国陥落編" in sq
    assert sq != squash("ErodedTwins")


def test_dlsite_codes_finds_codes_with_underscores_or_mixed_case():
    assert dlsite_codes("RJ01664771_V1.03") == ["RJ01664771"]
    assert dlsite_codes("rj01077714 (English)") == ["RJ01077714"]
    assert dlsite_codes("[VJ012345] and BJ01234567 and re123456") == [
        "VJ012345",
        "BJ01234567",
        "RE123456",
    ]
    # Digits directly adjacent or embedded in an alphanumeric token must not match.
    assert dlsite_codes("FOORJ01077714") == []
    assert dlsite_codes("RJ1234567") == []
    assert dlsite_codes("RJ123456789") == []


def test_query_name_strips_version_platform_and_brackets():
    title, version = query_name("CelSector-0.9.1-pc")
    assert version == "0.9.1"
    assert squash(title) == squash("CelSector")

    title2, version2 = query_name("[Circle] My Game (Uncensored) 【EN】 -v2.1-win64")
    assert title2 == "My Game"
    assert version2 == "2.1"


def test_folder_name_for_exe_skips_generic_subfolders():
    assert (
        folder_name_for_exe("/games/CelSector-0.9.1-pc/Game.exe")
        == "CelSector-0.9.1-pc"
    )
    assert (
        folder_name_for_exe("/games/CelSector-0.9.1-pc/x64/Game.exe")
        == "CelSector-0.9.1-pc"
    )
    assert folder_name_for_exe("/games/Eternum/bin/Windows/Game.exe") == "Eternum"
    assert folder_name_for_exe("") == ""


# --- Task 1.2: sure rule ----------------------------------------------------


def test_decide_unique_exact_name_is_sure():
    c = ScoredCandidate(key="f95:1", title="CelSector", score=1.0, exact=True)
    result = decide([c], query_length=len(squash("CelSector")))
    assert result.status == "sure"
    assert result.match == c
    assert result.candidates == (c,)


def test_decide_two_equal_exact_names_are_unsure():
    c1 = ScoredCandidate(key="f95:1", title="Twin Title", score=1.0, exact=True)
    c2 = ScoredCandidate(key="f95:2", title="Twin Title", score=1.0, exact=True)
    result = decide([c1, c2], query_length=len(squash("Twin Title")))
    assert result.status == "unsure"
    assert result.match is None
    assert len(result.candidates) == 2


def test_decide_fuzzy_092_with_01_lead_is_sure_and_narrow_lead_is_unsure():
    best = ScoredCandidate(key="f95:1", title="Alpha Beta", score=0.92)
    second_far = ScoredCandidate(key="f95:2", title="Alpha Gamma", score=0.82)
    second_close = ScoredCandidate(key="f95:3", title="Alpha Delta", score=0.85)

    sure = decide([best, second_far], query_length=9)
    assert sure.status == "sure"
    assert sure.match == best

    unsure_margin = decide([best, second_close], query_length=9)
    assert unsure_margin.status == "unsure"
    assert unsure_margin.match is None

    below = ScoredCandidate(key="f95:4", title="Alpha", score=0.91)
    unsure_score = decide([below], query_length=9)
    assert unsure_score.status == "unsure"
    assert unsure_score.match is None


def test_decide_close_but_not_sure_long_subtitle():
    query = "Premature Ejaculator and a Succubus"
    target = "A Premature Ejaculator and a Succubus: 29 Nights Left"
    score = similarity(query, target)
    assert 0.55 <= score < 0.92
    c = ScoredCandidate(key="f95:77", title=target, score=score)
    result = decide([c], query_length=len(squash(query)))
    assert result.status == "unsure"
    assert result.match is None
    assert result.candidates == (c,)


def test_decide_three_char_name_is_never_sure():
    c = ScoredCandidate(key="f95:9", title="Lab", score=1.0, exact=True)
    result = decide([c], query_length=len(squash("Lab")))
    assert result.status == "unsure"
    assert result.match is None
    assert result.candidates == (c,)


def test_decide_no_candidates_gives_none():
    result = decide([], query_length=10)
    assert result.status == "none"
    assert result.match is None
    assert result.candidates == ()


# --- Task 1.3: Discover index candidate lookup ------------------------------


def _build_fixture_index(path: Path, *, built_at: str = "2026-12-01T00:00:00Z") -> Path:
    """Create a small Discover index matching `catalog_discover._SCHEMA`."""
    if path.exists():
        path.unlink()
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(catalog_discover._SCHEMA)
        rows = [
            # CelSector with F95 + LC threads
            (
                "g:celsector",
                "CelSector",
                "celsector",
                "DevA",
                "0.9.1",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"] | catalog_discover.SITE_BITS["lc"],
                1001,
                2001,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "celsector\ndev a",
            ),
            # DLsite-only CelSector (no thread)
            (
                "dlsite:RJ09999999",
                "CelSector",
                "celsector",
                "DevA",
                "",
                "",
                "",
                catalog_discover.SITE_BITS["dlsite"],
                None,
                None,
                "",
                "RJ09999999",
                "",
                None,
                None,
                "",
                None,
                "",
                "",
                "",
                None,
                None,
                None,
                None,
                "",
                100,
                "celsector",
            ),
            # Group with F95 + LC + two DLsite IDs (JP and EN editions)
            (
                "g:dual_rj",
                "Dual Edition Adventure",
                "dual edition adventure",
                "CircleJP",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"]
                | catalog_discover.SITE_BITS["lc"]
                | catalog_discover.SITE_BITS["dlsite"],
                1002,
                2002,
                "",
                "RJ01077714",
                "",
                None,
                None,
                "",
                None,
                "",
                "completed",
                "RPGM",
                None,
                None,
                None,
                None,
                "",
                100,
                "dual edition adventure\n二重冒険\ncirclejp",
            ),
            # DLsite-only RJ game (no F95 or LC thread)
            (
                "dlsite:RJ01409751",
                "Solo DLsite Work",
                "solo dlsite work",
                "SoloCircle",
                "",
                "",
                "",
                catalog_discover.SITE_BITS["dlsite"],
                None,
                None,
                "",
                "RJ01409751",
                "",
                None,
                None,
                "",
                None,
                "",
                "",
                "",
                None,
                None,
                None,
                None,
                "",
                100,
                "solo dlsite work",
            ),
            # Two threaded games that share an alternate title
            (
                "g:shared_1",
                "Shared Series Part 1",
                "shared series part 1",
                "StudioS",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1003,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "completed",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "shared series part 1\ncommon alt title",
            ),
            (
                "g:shared_2",
                "Shared Series Part 2",
                "shared series part 2",
                "StudioS",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1004,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "shared series part 2\ncommon alt title",
            ),
            # Long title for fuzzy check
            (
                "g:succubus",
                "A Premature Ejaculator and a Succubus: 29 Nights Left",
                "a premature ejaculator and a succubus 29 nights left",
                "DevS",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1005,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "completed",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "a premature ejaculator and a succubus 29 nights left\ndevs",
            ),
            # Short 3-char title
            (
                "g:lab",
                "Lab",
                "lab",
                "DevL",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1006,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "lab",
            ),
        ]
        conn.executemany(
            f"INSERT INTO games VALUES ({', '.join('?' * catalog_discover._GAME_COLUMNS)})",
            rows,
        )
        conn.executemany(
            "INSERT INTO entry_ids (kind, value, key) VALUES (?, ?, ?)",
            [
                ("f95", "1001", "g:celsector"),
                ("lc", "2001", "g:celsector"),
                ("dlsite", "RJ09999999", "dlsite:RJ09999999"),
                ("f95", "1002", "g:dual_rj"),
                ("lc", "2002", "g:dual_rj"),
                ("dlsite", "RJ01077714", "g:dual_rj"),
                ("dlsite", "RJ01077715", "g:dual_rj"),
                ("dlsite", "RJ01409751", "dlsite:RJ01409751"),
                ("f95", "1003", "g:shared_1"),
                ("f95", "1004", "g:shared_2"),
                ("f95", "1005", "g:succubus"),
                ("f95", "1006", "g:lab"),
            ],
        )
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                (catalog_discover.META_FORMAT, str(catalog_discover.INDEX_FORMAT)),
                (catalog_discover.META_CATALOG_SHA256, "abc"),
                (catalog_discover.META_BUILT_AT, built_at),
            ],
        )
        conn.commit()
    return path


def test_dlsite_code_matches_with_thread_and_secondary_edition(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    cache = ExactNameCache()

    # Primary DLsite ID in lowercase with suffix
    decision, _version = match_name(idx, folder="rj01077714 (English)", cache=cache)
    assert decision.status == "sure"
    assert decision.match is not None
    assert decision.match.key == "g:dual_rj"

    # Second DLsite ID on the same group (only in entry_ids, not games.dlsite_id)
    decision2, _ = match_name(idx, folder="RJ01077715_v1.0", cache=cache)
    assert decision2.status == "sure"
    assert decision2.match is not None
    assert decision2.match.key == "g:dual_rj"


def test_dlsite_code_without_thread_still_matches_sure(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    decision, _ = match_name(idx, folder="RJ01409751")
    assert decision.status == "sure"
    assert decision.match is not None
    assert decision.match.key == "dlsite:RJ01409751"


def test_unknown_dlsite_code_falls_back_to_name_rules(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    # Bare unknown code -> no match
    decision, _ = match_name(idx, folder="RJ01355199")
    assert decision.status == "none"
    assert decision.candidates == ()

    # Unknown code + real game title -> falls back to matching the title
    decision2, _ = match_name(idx, folder="RJ01355199 CelSector")
    assert decision2.status == "sure"
    assert decision2.match is not None
    assert decision2.match.key == "g:celsector"


def test_store_only_copy_does_not_block_threaded_match(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    decision, version = match_name(idx, folder="CelSector-0.9.1-pc")
    assert version == "0.9.1"
    assert decision.status == "sure"
    assert decision.match is not None
    assert decision.match.key == "g:celsector"


def test_alternate_title_matches_and_shared_alt_title_is_unsure(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    # Japanese alternate title in search_text (4 chars)
    decision, _ = match_name(idx, folder="二重冒険")
    assert decision.status == "sure"
    assert decision.match is not None
    assert decision.match.key == "g:dual_rj"

    # Two threaded games sharing an alternate title -> unsure with both candidates
    shared, _ = match_name(idx, folder="Common Alt Title")
    assert shared.status == "unsure"
    assert shared.match is None
    assert {c.key for c in shared.candidates} == {"g:shared_1", "g:shared_2"}


def test_fuzzy_prefilter_finds_close_title_and_short_name_is_unsure(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")

    close, _ = match_name(idx, folder="Premature Ejaculator and a Succubus")
    assert close.status == "unsure"
    assert close.candidates[0].key == "g:succubus"

    short, _ = match_name(idx, folder="Lab")
    assert short.status == "unsure"
    assert short.candidates[0].key == "g:lab"


def test_exact_name_cache_rebuilds_when_built_at_changes(tmp_path):
    idx = _build_fixture_index(
        tmp_path / "discover-index.db", built_at="2026-12-01T00:00:00Z"
    )
    cache = ExactNameCache()

    first, _ = match_name(idx, folder="CelSector", cache=cache)
    assert first.status == "sure"

    # Replace index with a new built_at and a new title
    _build_fixture_index(idx, built_at="2026-12-02T00:00:00Z")
    with closing(sqlite3.connect(idx)) as conn:
        conn.execute(
            "UPDATE games SET title = 'Brand New Title', search_text = 'brand new title' "
            "WHERE key = 'g:celsector'"
        )
        conn.commit()

    second, _ = match_name(idx, folder="Brand New Title", cache=cache)
    assert second.status == "sure"
    assert second.match is not None
    assert second.match.key == "g:celsector"

    cache.clear()
    third, _ = match_name(idx, folder="CelSector", cache=cache)
    assert third.status == "none"


def test_developer_name_is_not_a_title(tmp_path):
    # search_text lists developers too; a folder named after one is no match.
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    decision, _ = match_name(idx, folder="DevS")
    assert decision.status != "sure"
    assert all(c.key != "g:succubus" or c.score < 1.0 for c in decision.candidates)
