# SPDX-License-Identifier: GPL-3.0-or-later
"""Alternative listings read from the catalog (`core.game_lookup`)."""

from contextlib import closing

import pytest

from catalog_server.groups import rebuild_groups
from catalog_server.links import rebuild_links
from catalog_server.store import CatalogStore
from core import database, game_lookup
from core.catalog import CATALOG_FILE

NOW = "2026-12-19T00:00:00Z"


def _thread(catalog, thread_id, *, dlsite=(), fanza=(), language=None, title="t"):
    catalog.upsert(
        "animesharing_threads",
        "thread_id",
        [
            {
                "thread_id": thread_id,
                "raw_title": title,
                "title": title,
                "maker": "Maker",
                "dlsite_codes": list(dlsite),
                "fanza_codes": list(fanza),
                "language": language,
                "url": f"https://www.anime-sharing.com/threads/{thread_id}/",
            }
        ],
        NOW,
    )


def _f95(catalog, thread_id, *, dlsite=()):
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": thread_id, "title": f"F{thread_id}", "url": "u", "ts": 1}],
        NOW,
    )
    ids = {"dlsite": [{"id": value, "url": "x"} for value in dlsite]}
    catalog.upsert_f95_details(thread_id, 1, NOW, {"status": "ok", "external_ids": ids})


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    store = CatalogStore(str(tmp_path / CATALOG_FILE))
    store.upsert(
        "dlsite_works",
        "product_id",
        [
            {"product_id": value, "title": value, "url": "d", "site": "maniax"}
            for value in ("RJ01748604", "RJ01000001", "RJ01000002")
        ],
        NOW,
    )
    _f95(store, 7, dlsite=["RJ01748604"])
    _thread(store, 2144998, dlsite=["RJ01748604"], language="Japanese")
    _thread(store, 2100000, dlsite=["RJ01748604"], language="English", title="EN")
    _thread(store, 2000000, dlsite=["RJ01748604"], language="Chinese")
    _thread(store, 1900000, dlsite=["RJ01748604", "RJ01000001"])
    yield store
    store.close()


def _build(store):
    rebuild_links(store)
    rebuild_groups(store)


def _summary(listings):
    return {(item.site, item.external_id): item.relation for item in listings}


def test_a_group_member_lists_the_alternatives_of_its_group(catalog):
    _build(catalog)
    related = game_lookup.catalog_related_listings([("f95", "7")])
    assert _summary(related[("f95", "7")]) == {
        ("animesharing", "2100000"): "alternative",
        ("animesharing", "2000000"): "alternative",
        ("animesharing", "1900000"): "ambiguous",
    }
    english = next(
        item for item in related[("f95", "7")] if item.external_id == "2100000"
    )
    assert (english.language, english.evidence, english.anchor) == (
        "English",
        "work_code",
        ("dlsite", "RJ01748604"),
    )


def test_lookup_by_an_alternative_id(catalog):
    _build(catalog)
    related = game_lookup.catalog_related_listings([("animesharing", "2100000")])
    assert all(
        not item.language
        for item in related[("animesharing", "2100000")]
        if item.relation == "canonical"
    )
    assert _summary(related[("animesharing", "2100000")]) == {
        ("f95", "7"): "canonical",
        ("dlsite", "RJ01748604"): "canonical",
        ("animesharing", "2144998"): "canonical",
        ("animesharing", "2000000"): "alternative",
        ("animesharing", "1900000"): "ambiguous",
    }


def test_an_ambiguous_listing_only_names_its_anchors(catalog):
    _build(catalog)
    related = game_lookup.catalog_related_listings([("animesharing", "1900000")])
    assert _summary(related[("animesharing", "1900000")]) == {
        ("dlsite", "RJ01748604"): "ambiguous",
        ("dlsite", "RJ01000001"): "ambiguous",
    }


def test_identities_are_read_in_batches(catalog, monkeypatch):
    _build(catalog)
    calls = []
    real = game_lookup._relation_rows

    def counting(conn, identities, *, by_alternative):
        calls.append(by_alternative)
        return real(conn, identities, by_alternative=by_alternative)

    monkeypatch.setattr(game_lookup, "_relation_rows", counting)
    queried = [
        ("f95", "7"),
        ("animesharing", "2100000"),
        *(("f95", str(n)) for n in range(1000, 1700)),
    ]
    related = game_lookup.catalog_related_listings(queried)
    assert sorted(calls) == [False, True]
    assert set(related) == {("f95", "7"), ("animesharing", "2100000")}


def test_missing_table_and_old_columns_fall_back(catalog):
    _build(catalog)
    assert game_lookup.catalog_group_partners([("f95", "7")])
    catalog.conn.execute("DROP TABLE listing_relations")
    catalog.conn.commit()
    assert game_lookup.catalog_related_listings([("f95", "7")]) == {}
    # Groups still work without the table.
    assert ("dlsite", "RJ01748604") in game_lookup.catalog_group_partners(
        [("f95", "7")]
    )[("f95", "7")]
    catalog.conn.execute("CREATE TABLE listing_relations (src TEXT, id TEXT)")
    catalog.conn.commit()
    assert set(
        game_lookup.source_catalog_values("animesharing", ["2144998", "2100000"])
    ) == {"2144998"}
    assert game_lookup.catalog_related_listings([("f95", "7")]) == {}


def test_catalog_off_gives_nothing(catalog):
    _build(catalog)
    database.update_setting("catalog_enabled", "0")
    assert game_lookup.catalog_related_listings([("f95", "7")]) == {}


def test_values_of_an_alternative_thread_are_read(catalog):
    _build(catalog)
    values = game_lookup.source_catalog_values(
        "animesharing", ["2144998", "2100000", "1900000"]
    )
    assert values["2100000"]["title"] == "EN"
    assert "2144998" in values
    # An ambiguous thread names several works: no values.
    assert "1900000" not in values


def test_a_rebuilt_group_key_keeps_the_relation_by_id(catalog):
    _build(catalog)
    before = game_lookup.catalog_related_listings([("animesharing", "2100000")])
    # The F95 thread leaves: the group key becomes dlsite:RJ01748604.
    catalog.conn.execute(
        "UPDATE f95_threads SET removed_at = ? WHERE thread_id = 7", (NOW,)
    )
    _build(catalog)
    after = game_lookup.catalog_related_listings([("animesharing", "2100000")])
    assert ("dlsite", "RJ01748604") in _summary(before[("animesharing", "2100000")])
    assert (
        _summary(after[("animesharing", "2100000")])[("dlsite", "RJ01748604")]
        == "canonical"
    )
    assert ("f95", "7") not in _summary(after[("animesharing", "2100000")])


# --- Library: one effective default per provider -------------------------

F95_URL = "https://f95zone.to/threads/game.7/"
OWN_WORK = "RJ02000000"


def _game(*, links=(), choices=None, ignored=()):
    from core.store_links import link_from_id

    game_id = database.add_game("Game", "", f95_url=F95_URL)
    assert game_id is not None
    if links:
        database.replace_game_links(
            game_id,
            "user",
            [link_from_id(site, ext_id) for site, ext_id in links],
            replace_all=True,
        )
    fields = {}
    if choices is not None:
        fields["source_listings"] = choices
    if ignored:
        fields["ignored_sources"] = list(ignored)
    if fields:
        database.update_game(game_id, fields)
    return game_id


def _detail(game_id, **kwargs):
    from core.sources.game_sources import sources_for_games_detailed

    game = database.get_game(game_id)
    game["links"] = database.get_game_links(game_id)
    return sources_for_games_detailed([game], **kwargs)[game_id]


def _keys(refs):
    return [ref.key for ref in refs]


def test_without_a_choice_the_canonical_partner_is_the_default(catalog):
    _build(catalog)
    detail = _detail(_game())
    assert _keys(detail.sources) == [
        "f95:7",
        "dlsite:RJ01748604",
        "animesharing:2144998",
    ]
    assert detail.fallback == detail.sources and detail.dormant == {}


def test_a_chosen_alternative_is_followed_without_a_link(catalog):
    _build(catalog)
    game_id = _game(choices={"animesharing": "2100000"})
    detail = _detail(game_id)
    assert "animesharing:2100000" in _keys(detail.sources)
    assert "animesharing:2144998" in _keys(detail.fallback)
    chosen = next(ref for ref in detail.sources if ref.site == "animesharing")
    assert chosen.origin == "group"
    assert database.get_game_links(game_id) == []


def test_own_link_wins_over_the_group_and_a_choice_wins_over_both(catalog):
    _build(catalog)
    game_id = _game(links=[("dlsite", OWN_WORK)])
    assert f"dlsite:{OWN_WORK}" in _keys(_detail(game_id).sources)
    database.update_game(game_id, {"source_listings": {"dlsite": "RJ01748604"}})
    detail = _detail(game_id)
    assert "dlsite:RJ01748604" in _keys(detail.sources)
    assert f"dlsite:{OWN_WORK}" in _keys(detail.fallback)


def test_a_choice_that_is_not_eligible_stays_dormant(catalog):
    _build(catalog)
    game_id = _game()
    for choice in ("9999999", "1900000"):  # unknown, ambiguous
        database.update_game(game_id, {"source_listings": {"animesharing": choice}})
        detail = _detail(game_id)
        assert detail.dormant == {"animesharing": choice}
        assert "animesharing:2144998" in _keys(detail.sources)
        assert database.get_all_games()[0]["source_listings"] == {
            "animesharing": choice
        }


def test_ignore_and_restore_check_eligibility_again(catalog):
    _build(catalog)
    game_id = _game(
        choices={"animesharing": "2100000"},
        ignored=["animesharing:2100000", "animesharing:2000000"],
    )
    detail = _detail(game_id)
    assert detail.dormant == {"animesharing": "2100000"}
    assert "animesharing:2144998" in _keys(detail.sources)
    database.update_game(game_id, {"ignored_sources": ["animesharing:2000000"]})
    detail = _detail(game_id)
    assert detail.dormant == {}
    assert "animesharing:2100000" in _keys(detail.sources)
    listing = {
        item.ref.key: item for item in _detail(game_id, with_listings=True).listings
    }
    assert listing["animesharing:2000000"].ignored
    assert not listing["animesharing:2000000"].selectable


def test_a_site_turned_off_gives_no_listing(catalog):
    _build(catalog)
    database.update_setting("sources_off", '["animesharing"]')
    detail = _detail(_game(choices={"animesharing": "2100000"}))
    assert not any(ref.site == "animesharing" for ref in detail.sources)
    assert detail.dormant == {"animesharing": "2100000"}


def test_listings_show_every_relation_and_the_default(catalog):
    _build(catalog)
    game_id = _game(
        links=[("dlsite", OWN_WORK), ("dlsite", "RJ01000002")],
        choices={"animesharing": "2100000"},
    )
    listings = {
        item.ref.key: (item.relation, item.selectable, item.default)
        for item in _detail(game_id, with_listings=True).listings
    }
    assert listings == {
        "f95:7": ("own", False, True),
        f"dlsite:{OWN_WORK}": ("own", True, True),
        "dlsite:RJ01000002": ("own", True, False),
        "dlsite:RJ01748604": ("partner", True, False),
        "animesharing:2144998": ("partner", True, False),
        "animesharing:2100000": ("alternative", True, True),
        "animesharing:2000000": ("alternative", True, False),
        "animesharing:1900000": ("ambiguous", False, False),
    }


def test_a_game_with_an_alternative_link_sees_its_canonical_listings(catalog):
    _build(catalog)
    game_id = database.add_game("EN", "")
    from core.store_links import link_from_id

    database.replace_game_links(
        game_id, "user", [link_from_id("animesharing", "2100000")], replace_all=True
    )
    listings = {
        item.ref.key: item.relation
        for item in _detail(game_id, with_listings=True).listings
    }
    assert listings["animesharing:2100000"] == "own"
    assert listings["dlsite:RJ01748604"] == "canonical"
    assert listings["f95:7"] == "canonical"
    # A canonical listing can be followed; it never becomes a link.
    database.update_game(game_id, {"source_listings": {"dlsite": "RJ01748604"}})
    assert "dlsite:RJ01748604" in _keys(_detail(game_id).sources)
    assert [link["source"] for link in database.get_game_links(game_id)] == [
        "animesharing"
    ]


def test_checks_never_read_a_listing_followed_by_choice(catalog):
    from core.sources.game_sources import sources_for_checks

    _build(catalog)
    game_id = _game(choices={"animesharing": "2100000"})
    game = database.get_game(game_id)
    game["links"] = []
    checked = _keys(sources_for_checks([game])[game_id])
    assert "animesharing:2100000" not in checked
    assert "animesharing:2144998" not in checked
    assert "f95:7" in checked


def _purchase(workno):
    database.replace_dlsite_purchases(
        [
            {
                "workno": workno,
                "site_id": "maniax",
                "name_en": "Owned",
                "content_count": 1,
            }
        ]
    )


def test_the_purchased_listing_stays_the_purchase_target(catalog):
    from core.downloads import credentials
    from core.dlsite_import import owned_game_ids, record_purchase_values
    from core.sources import registry

    _build(catalog)
    credentials.put({credentials.DLSITE_SESSION: '{"cookies": [], "user_agent": "UA"}'})
    _purchase(OWN_WORK)
    game_id = _game(
        links=[("dlsite", OWN_WORK), ("dlsite", "RJ01000002")],
        choices={"dlsite": "RJ01000002"},
    )
    game = database.get_game(game_id)
    game["links"] = database.get_game_links(game_id)
    assert "dlsite:RJ01000002" in _keys(_detail(game_id).sources)
    assert owned_game_ids([game]) == {game_id}
    work = registry._owned_dlsite_work(game)  # pyright: ignore[reportPrivateUsage]
    assert work is not None and work["workno"] == OWN_WORK

    database.upsert_game_source_state(
        game_id, "dlsite", "RJ01000002", "own", field_values={"title": "Shown"}
    )
    record_purchase_values(
        {OWN_WORK: {"workno": OWN_WORK, "name_en": "Owned"}},
        "2026-12-19T00:00:00Z",
        [game],
    )
    row = database.get_game_source_states([game_id])[game_id]["dlsite"]
    # The shown listing keeps its own state; the purchase keeps its evidence.
    assert (row["external_id"], row["field_values"]) == (
        "RJ01000002",
        {"title": "Shown"},
    )
    evidence = database.get_field_evidence([game_id])[game_id]
    assert {(obs.site, obs.external_id) for obs in evidence} == {("dlsite", OWN_WORK)}


def test_a_followed_catalog_listing_never_grants_a_purchase(catalog):
    from core.downloads import credentials
    from core.dlsite_import import owned_game_ids

    _build(catalog)
    credentials.put({credentials.DLSITE_SESSION: '{"cookies": [], "user_agent": "UA"}'})
    _purchase("RJ01000001")
    # RJ01000001 is only related (ambiguous thread) or chosen: no purchase.
    game_id = _game(links=[("dlsite", OWN_WORK)], choices={"dlsite": "RJ01000001"})
    game = database.get_game(game_id)
    game["links"] = database.get_game_links(game_id)
    assert owned_game_ids([game]) == set()


# --- Matching: alternatives are the same work, editions need review -------


@pytest.fixture
def editions(tmp_path, monkeypatch):
    """A catalog with two F95 editions of one work and its index."""
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    store = CatalogStore(str(tmp_path / CATALOG_FILE))
    store.upsert(
        "dlsite_works",
        "product_id",
        [
            {
                "product_id": "RJ01000020",
                "title": "ヒーロー",
                "url": "d",
                "site": "maniax",
            },
            {
                "product_id": "RJ01748604",
                "title": "Wife Story",
                "url": "d",
                "site": "maniax",
            },
        ],
        NOW,
    )
    _f95(store, 20, dlsite=["RJ01000020"])
    _f95(store, 21, dlsite=["RJ01000020"])
    store.conn.execute(
        "UPDATE f95_threads SET title = 'Hero Quest' WHERE thread_id = 20"
    )
    store.conn.execute(
        "UPDATE f95_threads SET title = 'Hero Quest EN' WHERE thread_id = 21"
    )
    _thread(store, 2144998, dlsite=["RJ01748604"], title="Wife Story JP")
    _thread(store, 2100000, dlsite=["RJ01748604"], language="English")
    _thread(store, 1900000, dlsite=["RJ01748604", "RJ01000020"])
    store.conn.commit()
    yield store, tmp_path
    store.close()


def _index(store, tmp_path):
    from core.catalog_discover import build_index

    _build(store)
    target = tmp_path / "discover-index.db"
    build_index(tmp_path / CATALOG_FILE, target)
    return target


def _match(index, name, known=()):
    from core import game_match

    with closing(game_match.open_index(index)) as conn:
        decision, _version = game_match.match_against_conn(
            conn, index, game_match.ExactNameCache(), name=name, known_ids=known
        )
    return decision


def test_two_editions_of_one_work_need_review(editions):
    store, tmp_path = editions
    index = _index(store, tmp_path)
    decision = _match(index, "Hero Quest")
    assert decision.status == "unsure"
    assert decision.reasons == ("edition",)
    assert {c.key for c in decision.candidates} >= {"f95:20", "f95:21"}


def test_a_known_alternative_id_is_the_same_work(editions):
    store, tmp_path = editions
    index = _index(store, tmp_path)
    # Before alternatives, an Anime-Sharing thread other than the group's was
    # a conflict; the exact older English thread is the same work.
    sure = _match(index, "Wife Story", known=[("animesharing", "2100000")])
    assert sure.status == "sure" and sure.match.key == "dlsite:RJ01748604"
    # An ambiguous bundle thread is no evidence for the work.
    unsure = _match(index, "Wife Story", known=[("animesharing", "1900000")])
    assert unsure.status == "unsure" and unsure.reasons == ("conflict",)


def test_alternatives_are_never_offered_for_attachment(editions):
    from core import game_match, match_selection

    store, tmp_path = editions
    index = _index(store, tmp_path)
    decision = _match(index, "Wife Story")
    with closing(game_match.open_index(index)) as conn:
        result = match_selection.build_match_result(conn, decision, "")
    (candidate,) = result["candidates"]
    keys = {item["key"] for item in candidate["identities"]}
    assert "animesharing:2144998" in keys
    assert not keys & {"animesharing:2100000", "animesharing:1900000"}


def test_a_rejected_listing_stays_suppressed_after_a_rebuild(editions):
    from core import game_match, match_selection

    store, tmp_path = editions
    _index(store, tmp_path)
    rejected = frozenset({"f95:20"})
    # The second edition leaves: thread 20 now joins the work's group.
    store.conn.execute(
        "UPDATE f95_threads SET removed_at = ? WHERE thread_id = 21", (NOW,)
    )
    store.conn.commit()
    index = _index(store, tmp_path)
    decision = _match(index, "Hero Quest")
    assert decision.match is not None and decision.match.key == "f95:20"
    with closing(game_match.open_index(index)) as conn:
        result = match_selection.build_match_result(
            conn, decision, "", rejected=rejected
        )
    assert result["candidates"] == [] and result["status"] == "none"


def test_a_rejected_alternative_leaves_its_work_reviewable(editions):
    from core import game_match, match_selection

    store, tmp_path = editions
    index = _index(store, tmp_path)
    decision = _match(index, "Wife Story")
    with closing(game_match.open_index(index)) as conn:
        result = match_selection.build_match_result(
            conn, decision, "", rejected=frozenset({"animesharing:2100000"})
        )
    assert [c["key"] for c in result["candidates"]] == ["dlsite:RJ01748604"]


def test_a_listing_another_game_owns_is_a_duplicate_claim(editions):
    from core import game_match, match_selection

    store, tmp_path = editions
    index = _index(store, tmp_path)
    owner = database.add_game("Owner", "", f95_url="https://f95zone.to/threads/20/")
    # Another game owning only the older English thread claims nothing here.
    other = database.add_game("EN owner", "")
    from core.store_links import link_from_id

    database.replace_game_links(
        other, "user", [link_from_id("animesharing", "2100000")], replace_all=True
    )
    game = database.add_game("Mine", "")
    with closing(game_match.open_index(index)) as conn:
        hero = match_selection.build_match_result(
            conn, _match(index, "Hero Quest"), "", exclude_id=game
        )
        wife = match_selection.build_match_result(
            conn, _match(index, "Wife Story"), "", exclude_id=game
        )
    claimed = {c["key"]: c["conflict"] for c in hero["candidates"]}
    assert claimed["f95:20"]["id"] == owner
    assert [c["conflict"] for c in wife["candidates"]] == [None]


def test_a_group_rebuild_attaches_no_suggested_partner(catalog):
    _build(catalog)
    game_id = _game()
    before = _detail(game_id)
    assert "dlsite:RJ01748604" in _keys(before.sources)
    catalog.conn.execute(
        "UPDATE dlsite_works SET removed_at = ? WHERE product_id = 'RJ01748604'",
        (NOW,),
    )
    catalog.conn.commit()
    _build(catalog)
    after = _detail(game_id)
    assert "dlsite:RJ01748604" not in _keys(after.sources)
    assert database.get_game_links(game_id) == []
    assert database.get_all_games()[0]["source_listings"] is None


def test_edition_rivals_do_not_reintroduce_excluded_live_threads(editions):
    from core import game_match

    store, tmp_path = editions
    index = _index(store, tmp_path)
    with closing(game_match.open_index(index)) as conn:
        decision, _ = game_match.match_against_conn(
            conn,
            index,
            game_match.ExactNameCache(),
            name="Hero Quest",
            exclude_keys={"f95:21"},
        )
    assert "f95:20" in {c.key for c in decision.candidates}
    assert "f95:21" not in {c.key for c in decision.candidates}


def test_listings_apply_lc_access_to_group_and_related_threads(catalog, monkeypatch):
    game_id = _game()
    monkeypatch.setattr(
        game_lookup,
        "catalog_group_partners",
        lambda ids: {("f95", "7"): [("lc", "41")]},
    )
    monkeypatch.setattr(
        game_lookup,
        "catalog_related_listings",
        lambda ids: {
            ("f95", "7"): [
                game_lookup.RelatedListing(
                    "lc",
                    "42",
                    "alternative",
                    "stated_link",
                    "",
                    "",
                    ("dlsite", "RJ01748604"),
                )
            ]
        },
    )
    monkeypatch.setattr(
        game_lookup, "lc_thread_tiers", lambda ids: {i: "Premium" for i in ids}
    )

    def visible(enabled, plus):
        detail = _detail(game_id, with_listings=True, lc_enabled=enabled, lc_plus=plus)
        return [
            item.ref.external_id for item in detail.listings if item.ref.site == "lc"
        ]

    assert visible(False, False) == []
    assert visible(True, False) == []
    assert visible(True, True) == ["41", "42"]
    database.update_game(
        game_id, {"lc_url": "https://lewdcorner.com/threads/title.42/"}
    )
    database.update_game(game_id, {"lc_url": ""})
    assert visible(True, True) == ["41"]
