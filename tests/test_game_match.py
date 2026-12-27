# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for offline game thread matching (`core/game_match.py`)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from core import catalog_discover, game_match
from core.game_match import (
    ExactNameCache,
    ScoredCandidate,
    decide,
    dlsite_codes,
    folder_name_for_exe,
    match_against_conn,
    match_name,
    open_index,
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
            [
                (
                    *row,
                    "\n".join(
                        line
                        for line in str(row[-1]).splitlines()
                        if squash(line) != squash(str(row[3]))
                    ),
                    "",
                    "",
                )
                for row in rows
            ],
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
    decision2, _ = match_name(idx, folder="RJ01355199 Shared Series Part 1")
    assert decision2.status == "sure"
    assert decision2.match is not None
    assert decision2.match.key == "g:shared_1"


def test_unknown_dlsite_code_conflicts_with_a_group_that_lists_another_work(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    # The title is unique, but its group lists DLsite RJ01409751, not the code.
    decision, _ = match_name(idx, folder="RJ01355199 Solo DLsite Work")
    assert decision.status == "unsure"
    assert decision.reasons == ("conflict",)
    assert [c.key for c in decision.candidates] == ["dlsite:RJ01409751"]


def test_same_title_on_independent_listings_goes_to_review(tmp_path):
    # A forum group and a separate DLsite work share a title: forum presence
    # never breaks the tie (this fixture used to give the forum group).
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    decision, version = match_name(idx, folder="CelSector-0.9.1-pc")
    assert version == "0.9.1"
    assert decision.status == "unsure"
    assert decision.match is None
    assert decision.reasons == ("tie",)
    assert {c.key for c in decision.candidates} == {"g:celsector", "dlsite:RJ09999999"}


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

    first, _ = match_name(idx, folder="Dual Edition Adventure", cache=cache)
    assert first.status == "sure"

    # Replace index with a new built_at and a new title
    _build_fixture_index(idx, built_at="2026-12-02T00:00:00Z")
    with closing(sqlite3.connect(idx)) as conn:
        conn.execute(
            "UPDATE games SET title = 'Brand New Title', search_text = 'brand new title', match_titles = 'brand new title' "
            "WHERE key = 'g:dual_rj'"
        )
        conn.commit()

    second, _ = match_name(idx, folder="Brand New Title", cache=cache)
    assert second.status == "sure"
    assert second.match is not None
    assert second.match.key == "g:dual_rj"

    cache.clear()
    third, _ = match_name(idx, folder="Dual Edition Adventure", cache=cache)
    assert third.status == "none"


def test_developer_name_is_not_a_title(tmp_path):
    # search_text lists developers too; a folder named after one is no match.
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    decision, _ = match_name(idx, folder="DevS")
    assert decision.status != "sure"
    assert all(c.key != "g:succubus" or c.score < 1.0 for c in decision.candidates)


# --- Change 06: all eligible groups, review reasons -------------------------


def _row(
    key: str,
    title: str,
    search_text: str,
    *,
    developer: str = "",
    f95_id: int | None = None,
    steam_id: int | None = None,
    vndb_id: str = "",
    dlsite_id: str = "",
) -> tuple[object, ...]:
    sites = 0
    for site, value in (
        ("f95", f95_id),
        ("steam", steam_id),
        ("vndb", vndb_id),
        ("dlsite", dlsite_id),
    ):
        if value:
            sites |= catalog_discover.SITE_BITS[site]
    return (
        key,
        title,
        squash(title),
        developer,
        "",
        "",
        "",
        sites,
        f95_id,
        None,
        "",
        dlsite_id,
        vndb_id,
        None,
        steam_id,
        "",
        None,
        "",
        "ongoing",
        "",
        None,
        None,
        None,
        None,
        "",
        100,
        search_text,
        "\n".join(
            line
            for line in search_text.splitlines()
            if squash(line) != squash(developer)
        ),
    )


def _add_rows(
    idx: Path,
    rows: list[tuple[object, ...]],
    ids: list[tuple[str, str, str]] = (),  # pyright: ignore[reportArgumentType]
    hidden: list[tuple[str, str, str]] = (),  # pyright: ignore[reportArgumentType]
) -> None:
    with closing(sqlite3.connect(idx)) as conn:
        conn.executemany(
            f"INSERT INTO games VALUES ({', '.join('?' * catalog_discover._GAME_COLUMNS)})",
            [(*row, "", "") for row in rows],
        )
        conn.executemany("INSERT INTO entry_ids VALUES (?, ?, ?)", ids)
        conn.executemany("INSERT INTO hidden_ids VALUES (?, ?, ?)", hidden)
        conn.commit()


def test_unique_japanese_alias_of_a_vndb_only_entry_is_sure(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    _add_rows(
        idx,
        [
            _row(
                "vndb:v77",
                "Mirror Forest Manor",
                "mirror forest manor\n鏡の森の館",
                vndb_id="v77",
            )
        ],
        [("vndb", "v77", "vndb:v77")],
    )
    decision, _ = match_name(idx, folder="鏡の森の館")
    assert decision.status == "sure"
    assert decision.match is not None
    assert decision.match.key == "vndb:v77"


def test_mixed_group_with_a_disabled_forum_matches_on_steam_evidence(tmp_path):
    # The effective index keeps only the enabled Steam entry of the group; the
    # turned-off F95 thread is in hidden_ids, which matching never reads.
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    _add_rows(
        idx,
        [_row("g:mixed", "Harbor Lights", "harbor lights", steam_id=4242)],
        [("steam", "4242", "g:mixed")],
        [("f95", "9090", "g:mixed")],
    )
    decision, _ = match_name(idx, folder="Harbor Lights v1.2")
    assert decision.status == "sure"
    assert decision.match is not None
    assert decision.match.key == "g:mixed"

    # A name that only the disabled forum entry used finds nothing.
    hidden_title, _ = match_name(idx, folder="Forum Only Name")
    assert hidden_title.status == "none"


def test_developer_only_query_never_matches_a_store_only_work(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    _add_rows(
        idx,
        [
            _row(
                "dlsite:RJ02000001",
                "Moonlit Bath",
                "moonlit bath\nstudio kumo",
                developer="Studio Kumo",
                dlsite_id="RJ02000001",
            )
        ],
        [("dlsite", "RJ02000001", "dlsite:RJ02000001")],
    )
    decision, _ = match_name(idx, folder="Studio Kumo")
    assert decision.status != "sure"
    assert all(c.score < 1.0 for c in decision.candidates)


def test_two_work_ids_of_different_groups_are_not_linked(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    decision, _ = match_name(idx, folder="RJ01409751", path="/games/RJ01077714/x")
    assert decision.status == "unsure"
    assert decision.reasons == ("several_ids",)
    assert {c.key for c in decision.candidates} == {"dlsite:RJ01409751", "g:dual_rj"}


def test_known_store_id_that_disagrees_blocks_the_sure_match(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    with closing(open_index(idx)) as conn:
        cache = ExactNameCache()
        conflict, _ = match_against_conn(
            conn,
            idx,
            cache,
            folder="Dual Edition Adventure",
            known_ids=[("dlsite", "RJ05555555")],
        )
        agree, _ = match_against_conn(
            conn,
            idx,
            cache,
            folder="Dual Edition Adventure",
            known_ids=[("dlsite", "rj01077715")],
        )
        other_kind, _ = match_against_conn(
            conn,
            idx,
            cache,
            folder="Dual Edition Adventure",
            known_ids=[("steam", "1")],
        )
        code_conflict, _ = match_against_conn(
            conn,
            idx,
            cache,
            folder="RJ01409751",
            known_ids=[("dlsite", "RJ05555555")],
        )
    assert conflict.status == "unsure"
    assert conflict.reasons == ("conflict",)
    assert [c.key for c in conflict.candidates] == ["g:dual_rj"]
    assert agree.status == "sure"
    # The group has no Steam ID, so a Steam link of the game is no conflict.
    assert other_kind.status == "sure"
    assert code_conflict.status == "unsure"
    assert code_conflict.reasons == ("conflict",)


def test_decide_threshold_and_margin_boundaries():
    def pair(best: float, second: float) -> tuple[ScoredCandidate, ScoredCandidate]:
        return (
            ScoredCandidate(key="a", title="Alpha", score=best),
            ScoredCandidate(key="b", title="Beta", score=second),
        )

    assert decide(pair(0.92, 0.82), query_length=9).status == "sure"
    low = decide(pair(0.9199, 0.5), query_length=9)
    assert (low.status, low.reasons) == ("unsure", ("low_score",))
    close = decide(pair(0.95, 0.8501), query_length=9)
    assert (close.status, close.reasons) == ("unsure", ("close_score",))
    tie = decide(pair(0.95, 0.95), query_length=9)
    assert (tie.status, tie.reasons) == ("unsure", ("tie",))
    lone = decide([ScoredCandidate(key="a", title="Alpha", score=0.93)], query_length=9)
    assert lone.status == "sure"


def test_decide_short_name_and_truncated_search_need_review():
    exact = ScoredCandidate(key="g:lab", title="Lab", score=1.0, exact=True)
    short = decide([exact], query_length=3)
    assert (short.status, short.reasons) == ("unsure", ("short_name",))
    assert short.candidates == (exact,)

    best = ScoredCandidate(key="a", title="Alpha", score=0.96)
    runner = ScoredCandidate(key="b", title="Beta", score=0.6)
    capped = decide([best, runner], query_length=9, truncated=True)
    assert (capped.status, capped.reasons) == ("unsure", ("truncated",))
    assert capped.candidates[0] == best

    # The exact name map is complete, so a capped fuzzy search never matters.
    assert decide([exact], query_length=9, truncated=True).status == "sure"


def test_decide_candidate_list_is_cut_to_three():
    ties = [
        ScoredCandidate(key=f"g:{n}", title="Same", score=1.0, exact=True)
        for n in range(5)
    ]
    result = decide(ties, query_length=4)
    assert result.status == "unsure"
    assert result.reasons == ("tie", "more_candidates")
    assert [c.key for c in result.candidates] == ["g:0", "g:1", "g:2"]


def test_capped_fuzzy_search_needs_review(tmp_path, monkeypatch: pytest.MonkeyPatch):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    rows = [
        _row(
            f"steam:{n}",
            f"Velvet Garden Story {n:02d} Remix Bonus Pack",
            f"velvet garden story {n:02d} remix bonus pack",
            steam_id=n,
        )
        for n in range(1, 4)
    ]
    rows.append(
        _row("steam:99", "Velvet Garden Story", "velvet garden story", steam_id=99)
    )
    _add_rows(idx, rows)
    query = "Velvet Garden Storyx"
    complete, _ = match_name(idx, folder=query)
    assert complete.status == "sure"
    assert complete.match is not None
    assert complete.match.key == "steam:99"

    monkeypatch.setattr(game_match, "FUZZY_PREFILTER_LIMIT", 2)
    capped, _ = match_name(idx, folder=query)
    assert capped.status == "unsure"
    assert "truncated" in capped.reasons


def test_edition_label_matches_that_edition_not_the_base_work(tmp_path):
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    _add_rows(
        idx,
        [
            _row(
                "dlsite:RJ03000001", "不気味照明", "不気味照明", dlsite_id="RJ03000001"
            ),
            _row(
                "dlsite:RJ03000002",
                "不気味照明(Mac版)",
                "不気味照明(mac版)",
                dlsite_id="RJ03000002",
            ),
            _row("vndb:v6508", "Futaba Channel", "futaba channel", vndb_id="v6508"),
            _row(
                "vndb:v15799",
                "Futaba Channel 4.5",
                "futaba channel 4.5",
                vndb_id="v15799",
            ),
            _row("f95:8101", "Sister Quest", "sister quest", f95_id="8101"),
            _row("f95:8102", "Sister Quest 2", "sister quest 2", f95_id="8102"),
        ],
    )
    mac, version = match_name(idx, folder="不気味照明(Mac版) v1.0")
    assert mac.match is not None and mac.match.key == "dlsite:RJ03000002"
    assert version == "1.0"
    base, _ = match_name(idx, folder="不気味照明 v1.0")
    assert base.match is not None and base.match.key == "dlsite:RJ03000001"
    sequel, _ = match_name(idx, folder="Futaba Channel 4.5 v1.0")
    assert sequel.match is not None and sequel.match.key == "vndb:v15799"
    numbered, _ = match_name(idx, name="Sister Quest 2")
    assert numbered.match is not None and numbered.match.key == "f95:8102"


def test_disagreeing_exact_title_and_folder_need_review(tmp_path: Path) -> None:
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    decision, version = match_name(
        idx, name="Dual Edition Adventure", folder="Shared Series Part 1 v1.2"
    )
    assert version == "1.2"
    assert decision.status == "unsure"
    assert "conflict" in decision.reasons
    assert {c.key for c in decision.candidates} == {"g:dual_rj", "g:shared_1"}


def test_fuzzy_runner_up_missing_one_query_word_still_counts(tmp_path: Path) -> None:
    idx = _build_fixture_index(tmp_path / "discover-index.db")
    _add_rows(
        idx,
        [
            _row(
                "steam:80",
                "Midnight Adventure GardenX",
                "midnight adventure gardenx",
                steam_id=80,
            ),
            _row(
                "steam:81",
                "Midnight Adventure Gardem",
                "midnight adventure gardem",
                steam_id=81,
            ),
        ],
    )
    decision, _ = match_name(idx, folder="Midnight Adventure Garden")
    assert decision.status == "unsure"
    assert len(decision.candidates) == 2
