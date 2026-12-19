# SPDX-License-Identifier: GPL-3.0-or-later
"""Game groups across catalog sites (catalog_server.groups)."""

from catalog_server.groups import build_groups, rebuild_groups
from catalog_server.links import rebuild_links
from catalog_server.store import CatalogStore

NOW = "2026-11-24T00:00:00Z"


def _catalog(tmp_path):
    return CatalogStore(str(tmp_path / "catalog.sqlite"))


def _f95(catalog, thread_id, *, dlsite=(), steam=(), removed=False):
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": thread_id, "title": f"F{thread_id}", "url": "u", "ts": 1}],
        NOW,
    )
    ids = {}
    if dlsite:
        ids["dlsite"] = [{"id": value, "url": "x"} for value in dlsite]
    if steam:
        ids["steam"] = [{"id": value, "url": "x"} for value in steam]
    catalog.upsert_f95_details(thread_id, 1, NOW, {"status": "ok", "external_ids": ids})
    if removed:
        catalog.conn.execute(
            "UPDATE f95_threads SET removed_at = ? WHERE thread_id = ?",
            (NOW, thread_id),
        )


def _works(catalog, *ids, site="maniax"):
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [
            {"product_id": value, "title": value, "url": "d", "site": site}
            for value in ids
        ],
        NOW,
    )


def _ryuu(catalog, post_id, *, rj=(), steam=()):
    catalog.upsert(
        "ryuu_posts",
        "post_id",
        [
            {
                "post_id": post_id,
                "title": "x",
                "raw_title": "x",
                "rj_codes": list(rj),
                "steam_ids": list(steam),
                "url": "p",
            }
        ],
        NOW,
    )


def _vndb(catalog, vn_id):
    catalog.upsert(
        "vndb_vns", "vn_id", [{"vn_id": vn_id, "title": vn_id, "url": "v"}], NOW
    )


def _groups(catalog, imported=()):
    rebuild_links(catalog, imported)
    rebuild_groups(catalog)
    return dict(
        ((src, identity), key)
        for src, identity, key in catalog.conn.execute(
            "SELECT src, id, group_key FROM game_groups"
        )
    )


def test_entries_without_links_removed_and_appx(tmp_path):
    catalog = _catalog(tmp_path)
    _f95(catalog, 1)
    _f95(catalog, 2, removed=True)
    _works(catalog, "RJ01000001", site="appx")
    _f95(catalog, 3, dlsite=["RJ01000001"])
    groups = _groups(catalog)
    assert groups == {("f95", "1"): "f95:1", ("f95", "3"): "f95:3"}


def test_one_stated_partner_joins_and_f95_is_primary(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567")
    _vndb(catalog, "v123")
    catalog.upsert(
        "vndb_releases",
        "release_id",
        [
            {
                "release_id": "r1",
                "title": "r",
                "vn_ids": ["v123"],
                "dlsite_ids": ["RJ01234567"],
                "url": "r",
            }
        ],
        NOW,
    )
    _f95(catalog, 223393, dlsite=["RJ01234567"])
    groups = _groups(catalog)
    assert set(groups.values()) == {"f95:223393"}
    assert len(groups) == 3


def test_dlsite_and_vndb_group_has_the_dlsite_primary(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567")
    _vndb(catalog, "v123")
    catalog.upsert(
        "vndb_releases",
        "release_id",
        [
            {
                "release_id": "r1",
                "title": "r",
                "vn_ids": ["v123"],
                "dlsite_ids": ["RJ01234567"],
                "url": "r",
            }
        ],
        NOW,
    )
    assert _groups(catalog)[("vndb", "v123")] == "dlsite:RJ01234567"


def test_bundle_post_joins_none_of_its_works(tmp_path):
    catalog = _catalog(tmp_path)
    codes = [f"RJ0100{index:04d}" for index in range(61)]
    _works(catalog, *codes)
    _ryuu(catalog, 9, rj=codes)
    groups = _groups(catalog)
    assert len(set(groups.values())) == 62


def test_steam_id_stated_by_two_f95_threads_joins_nothing(tmp_path):
    catalog = _catalog(tmp_path)
    _f95(catalog, 1, steam=["1234"])
    _f95(catalog, 2, steam=["1234"])
    _ryuu(catalog, 7, steam=["1234"])
    groups = _groups(catalog)
    assert len(set(groups.values())) == 3


def test_steam_id_joins_one_entry_per_site(tmp_path):
    catalog = _catalog(tmp_path)
    _f95(catalog, 1, steam=["1234"])
    _ryuu(catalog, 7, steam=["1234"])
    groups = _groups(catalog)
    assert groups[("ryuugames", "7")] == "f95:1"


def test_join_that_brings_a_second_dlsite_work_is_skipped(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01000001", "RJ01000002")
    _f95(catalog, 100, dlsite=["RJ01000001"], steam=["555"])
    _ryuu(catalog, 7, rj=["RJ01000002"], steam=["555"])
    groups = _groups(catalog)
    assert groups[("f95", "100")] == groups[("dlsite", "RJ01000001")] == "f95:100"
    assert groups[("ryuugames", "7")] != "f95:100"


def test_stated_link_wins_over_an_imported_pair(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ153359")
    _works(catalog, "VJ008354", site="pro")
    _f95(catalog, 5027, dlsite=["RJ153359"])
    groups = _groups(catalog, [("f95", "5027", "dlsite", "VJ008354")])
    assert groups[("dlsite", "RJ153359")] == "f95:5027"
    assert groups[("dlsite", "VJ008354")] == "dlsite:VJ008354"


def test_title_link_and_imported_pair_join(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01000001", "RJ01000002")
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": 10, "title": "A", "url": "u", "ts": 1}],
        NOW,
    )
    catalog.upsert_f95_details(
        10, 1, NOW, {"status": "ok", "original_title": "RJ01000001"}
    )
    _f95(catalog, 11)
    groups = _groups(catalog, [("f95", "11", "dlsite", "RJ01000002")])
    assert groups[("dlsite", "RJ01000001")] == "f95:10"
    assert groups[("dlsite", "RJ01000002")] == "f95:11"


def test_build_groups_covers_every_current_entry(tmp_path):
    catalog = _catalog(tmp_path)
    _f95(catalog, 1)
    _works(catalog, "RJ01000001")
    _vndb(catalog, "v1")
    _ryuu(catalog, 3)
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [{"thread_id": 4, "title": "L", "url": "u", "ts": 1}],
        NOW,
    )
    rebuild_links(catalog)
    assert set(build_groups(catalog)) == {
        ("f95", "1"),
        ("dlsite", "RJ01000001"),
        ("vndb", "v1"),
        ("ryuugames", "3"),
        ("lc", "4"),
    }


# --- Steam, itch.io and Anime-Sharing are placed last (vndb-steam-providers D7) ---


def _steam(catalog, *app_ids):
    catalog.upsert(
        "steam_apps",
        "app_id",
        [{"app_id": app_id, "title": f"S{app_id}", "url": "s"} for app_id in app_ids],
        NOW,
    )


def _itch(catalog, *ids):
    catalog.upsert(
        "itch_games",
        "id",
        [{"id": value, "title": value, "url": "i"} for value in ids],
        NOW,
    )


def _thread(catalog, thread_id, *, dlsite=(), fanza=(), language=None):
    catalog.upsert(
        "animesharing_threads",
        "thread_id",
        [
            {
                "thread_id": thread_id,
                "raw_title": "t",
                "title": "t",
                "dlsite_codes": list(dlsite),
                "fanza_codes": list(fanza),
                "language": language,
                "url": "a",
            }
        ],
        NOW,
    )


def test_steam_joins_the_one_stating_group(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567")
    _f95(catalog, 7, dlsite=["RJ01234567"], steam=["339800"])
    _steam(catalog, 339800)
    groups = _groups(catalog)
    assert groups[("steam", "339800")] == "f95:7"
    assert groups[("dlsite", "RJ01234567")] == "f95:7"


def test_steam_stated_by_two_groups_is_its_own_group(tmp_path):
    catalog = _catalog(tmp_path)
    _f95(catalog, 7, steam=["339800"])
    _ryuu(catalog, 8, steam=["339800"])
    _f95(catalog, 9, steam=["339800"])
    _steam(catalog, 339800)
    groups = _groups(catalog)
    assert groups[("steam", "339800")] == "steam:339800"
    # The five sites keep the groups they had without Steam.
    assert groups[("f95", "7")] == "f95:7" and groups[("f95", "9")] == "f95:9"


def test_steam_only_app_has_a_steam_key(tmp_path):
    catalog = _catalog(tmp_path)
    _steam(catalog, 42)
    assert _groups(catalog) == {("steam", "42"): "steam:42"}


def test_groups_of_the_five_sites_do_not_change(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567")
    _f95(catalog, 7, dlsite=["RJ01234567"], steam=["339800"])
    _ryuu(catalog, 8, rj=["RJ01234567"], steam=["339800"])
    before = _groups(catalog)
    _steam(catalog, 339800, 1)
    _itch(catalog, "studio/game")
    _thread(catalog, 100, dlsite=["RJ01234567"])
    after = _groups(catalog)
    assert {node: key for node, key in after.items() if node in before} == before


def test_itch_joins_the_group_of_the_post_that_links_it(tmp_path):
    catalog = _catalog(tmp_path)
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": 5, "title": "F5", "url": "u", "ts": 1}],
        NOW,
    )
    catalog.upsert_f95_details(
        5,
        1,
        NOW,
        {"status": "ok", "external_ids": {"itch": [{"id": "studio/game", "url": "x"}]}},
    )
    _itch(catalog, "studio/game", "other/game")
    groups = _groups(catalog)
    assert groups[("itch", "studio/game")] == "f95:5"
    assert groups[("itch", "other/game")] == "itch:other/game"


def test_a_thread_joins_its_dlsite_works_group(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567")
    _f95(catalog, 7, dlsite=["RJ01234567"])
    _thread(catalog, 100, dlsite=["RJ01234567"])
    assert _groups(catalog)[("animesharing", "100")] == "f95:7"


def test_two_threads_with_one_code_place_only_the_newest(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567")
    _thread(catalog, 100, dlsite=["RJ01234567"])
    _thread(catalog, 200, dlsite=["RJ01234567"])
    groups = _groups(catalog)
    assert groups[("animesharing", "200")] == "dlsite:RJ01234567"
    assert ("animesharing", "100") not in groups


def test_a_fanza_only_thread_is_its_own_group(tmp_path):
    catalog = _catalog(tmp_path)
    _thread(catalog, 300, fanza=["d_123456"])
    assert _groups(catalog) == {("animesharing", "300"): "animesharing:300"}


def _relations(catalog, imported=()):
    _groups(catalog, imported)
    return {
        (src, identity, alt_src, alt_id): (relation, evidence, language)
        for src, identity, alt_src, alt_id, relation, evidence, language in (
            catalog.conn.execute(
                "SELECT src, id, alt_src, alt_id, relation, evidence, language "
                "FROM listing_relations"
            )
        )
    }


def test_an_older_thread_with_one_code_is_an_alternative(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01748604")
    _f95(catalog, 7, dlsite=["RJ01748604"])
    _thread(catalog, 2100000, dlsite=["RJ01748604"], language="English")
    _thread(catalog, 2144998, dlsite=["RJ01748604"], language="Japanese")
    groups = _groups(catalog)
    assert groups[("animesharing", "2144998")] == "f95:7"
    assert ("animesharing", "2100000") not in groups
    assert _relations(catalog) == {
        ("dlsite", "RJ01748604", "animesharing", "2100000"): (
            "alternative",
            "work_code",
            "English",
        )
    }


def test_several_translations_are_each_alternatives(tmp_path):
    catalog = _catalog(tmp_path)
    _thread(catalog, 10, fanza=["d_1"], language="English")
    _thread(catalog, 20, fanza=["d_1"], language="Chinese")
    _thread(catalog, 30, fanza=["d_1"])
    assert _relations(catalog) == {
        ("animesharing", "30", "animesharing", "10"): (
            "alternative",
            "work_code",
            "English",
        ),
        ("animesharing", "30", "animesharing", "20"): (
            "alternative",
            "work_code",
            "Chinese",
        ),
    }


def test_an_older_bundle_thread_is_only_ambiguous(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01000001", "RJ01000002")
    _thread(catalog, 50, dlsite=["RJ01000001", "RJ01000002"])
    _thread(catalog, 60, dlsite=["RJ01000001"])
    relations = _relations(catalog)
    assert relations == {
        ("dlsite", "RJ01000001", "animesharing", "50"): (
            "ambiguous",
            "work_code",
            None,
        ),
        ("dlsite", "RJ01000002", "animesharing", "50"): (
            "ambiguous",
            "work_code",
            None,
        ),
    }
    assert not any(value[0] == "alternative" for value in relations.values())


def test_a_forum_thread_outside_its_works_group_is_an_alternative(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567", "RJ07654321")
    # Two threads state the work: neither joins it (one-to-one evidence only).
    _f95(catalog, 7, dlsite=["RJ01234567"])
    _f95(catalog, 8, dlsite=["RJ01234567"])
    _f95(catalog, 9, dlsite=["RJ01234567", "RJ07654321"])
    groups = _groups(catalog)
    assert groups[("f95", "7")] == "f95:7"
    assert groups[("dlsite", "RJ01234567")] == "dlsite:RJ01234567"
    assert _relations(catalog) == {
        ("dlsite", "RJ01234567", "f95", "7"): ("alternative", "stated_link", None),
        ("dlsite", "RJ01234567", "f95", "8"): ("alternative", "stated_link", None),
        ("dlsite", "RJ01234567", "f95", "9"): ("ambiguous", "stated_link", None),
        ("dlsite", "RJ07654321", "f95", "9"): ("ambiguous", "stated_link", None),
    }


def test_a_thread_in_its_works_group_is_no_alternative(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567")
    _f95(catalog, 7, dlsite=["RJ01234567"])
    _thread(catalog, 100, dlsite=["RJ01234567"])
    assert _relations(catalog) == {}


def test_relations_leave_groups_unchanged(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01234567", "RJ01000001")
    _f95(catalog, 7, dlsite=["RJ01234567"])
    _f95(catalog, 8, dlsite=["RJ01000001"])
    _thread(catalog, 300, dlsite=["RJ01234567"])
    before = _groups(catalog)
    _thread(catalog, 100, dlsite=["RJ01234567"])
    _thread(catalog, 90, dlsite=["RJ01234567", "RJ01000001"])
    after = _groups(catalog)
    assert {node: key for node, key in after.items() if node in before} == before
    assert ("animesharing", "100") not in after
    assert ("animesharing", "90") not in after
    assert len(_relations(catalog)) == 3


def test_relations_are_rewritten_on_each_rebuild(tmp_path):
    catalog = _catalog(tmp_path)
    _thread(catalog, 10, fanza=["d_1"])
    _thread(catalog, 20, fanza=["d_1"])
    assert len(_relations(catalog)) == 1
    catalog.conn.execute(
        "UPDATE animesharing_threads SET removed_at = ? WHERE thread_id = 10", (NOW,)
    )
    assert _relations(catalog) == {}


def test_newest_bundle_cannot_establish_exact_sibling_listings(tmp_path):
    catalog = _catalog(tmp_path)
    _works(catalog, "RJ01000001", "RJ01000002")
    _thread(catalog, 50, dlsite=["RJ01000001", "RJ01000002"])
    _thread(catalog, 60, fanza=["d_1"])
    _thread(catalog, 70, fanza=["d_1", "d_2"])
    relations = _relations(catalog)
    assert relations == {
        ("dlsite", "RJ01000001", "animesharing", "50"): (
            "ambiguous",
            "work_code",
            None,
        ),
        ("dlsite", "RJ01000002", "animesharing", "50"): (
            "ambiguous",
            "work_code",
            None,
        ),
        ("animesharing", "70", "animesharing", "60"): ("ambiguous", "work_code", None),
    }


def _vndb_sweep(tmp_path, monkeypatch, *, evidence):
    """A real VNDB sweep: the store-link pages hold only the adult release
    r200 (DLsite RJ01000017); the evidence pages add the all-ages trial r201
    (Steam 9999) and a machine-translated patch r202."""
    import gzip
    import json

    from catalog_fakes import FakeTransport, fixture_json, json_response, make_context
    from catalog_server.net import Response
    from catalog_server.runner import run_source
    from catalog_server.sources.vndb import EVIDENCE_ENV, TAGS_DUMP_URL, VndbSource

    monkeypatch.setenv(EVIDENCE_ENV, "1" if evidence else "0")
    evidence_page = fixture_json("vndb_release_evidence.json")
    adult = {
        "more": False,
        "results": [
            {
                "id": "r200",
                "title": "Ever17 Premium Edition",
                "released": "2003-07-24",
                "vns": [{"id": "v17"}],
                "extlinks": [{"name": "dlsite", "id": "RJ01000017"}],
            }
        ],
    }
    transport = FakeTransport()
    transport.route(TAGS_DUMP_URL, Response(200, gzip.compress(b"[]"), {}))
    transport.route("/kana/vn", json_response(fixture_json("vndb_vn_enriched.json")))

    def release(request):
        filters = json.loads(request.body)["filters"]
        return json_response(evidence_page if filters[0] == "vn" else adult)

    transport.route("/kana/release", release)
    folder = tmp_path / ("with" if evidence else "without")
    folder.mkdir()
    ctx, _ = make_context(folder, transport)
    _works(ctx.catalog, "RJ01000017")
    _steam(ctx.catalog, 9999)
    assert run_source(VndbSource(), ctx).sweep_completed
    return ctx


def test_trial_and_all_ages_evidence_cannot_widen_canonical_links(
    tmp_path, monkeypatch
):
    with_evidence = _vndb_sweep(tmp_path, monkeypatch, evidence=True)
    # The evidence really holds the trial's Steam link and the all-ages age.
    records = {
        str(record["release_id"]): record
        for record in with_evidence.state.vndb_release_evidence()
    }
    assert records["r201"]["steam_ids"] == ["9999"]
    assert records["r201"]["minage"] == 0
    assert records["r201"]["vns"] == [{"vn_id": "v17", "rtype": "trial"}]
    groups = _groups(with_evidence.catalog)
    assert groups[("vndb", "v17")] == groups[("dlsite", "RJ01000017")]
    assert groups[("steam", "9999")] == "steam:9999"  # its own group, unjoined
    # The canonical subset is only the adult store-link release.
    assert [
        row[0]
        for row in with_evidence.catalog.conn.execute(
            "SELECT release_id FROM vndb_releases"
        )
    ] == ["r200"]
    # Groups and links are the same as a sweep without any evidence.
    without = _vndb_sweep(tmp_path, monkeypatch, evidence=False)
    assert _groups(without.catalog) == groups
    links = "SELECT * FROM links ORDER BY 1, 2, 3, 4"
    assert (
        with_evidence.catalog.conn.execute(links).fetchall()
        == without.catalog.conn.execute(links).fetchall()
    )
