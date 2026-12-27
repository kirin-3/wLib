# SPDX-License-Identifier: GPL-3.0-or-later
import gzip
import json

import pytest

from catalog_fakes import (
    FakeTransport,
    fixture_json,
    json_response,
    lanes,
    make_context,
    rows,
)
from catalog_server.config import DESCRIPTION_MAX_CHARS
from catalog_server.net import Response
from catalog_server.runner import background_step, fresh_step, run_source
from catalog_server.sources.vndb import (
    TAGS_DUMP_KEY,
    TAGS_DUMP_URL,
    VndbSource,
    clean_vndb_description,
    parse_vn,
)
from catalog_server.store import VndbTag

DUMP_TAGS = [
    {
        "id": 1,
        "name": "Theme",
        "parents": [],
        "meta": True,
        "applicable": False,
        "cat": "cont",
        "vns": 0,
    },
    {
        "id": 7,
        "name": "Jealousy",
        "parents": [1],
        "meta": False,
        "applicable": True,
        "cat": "cont",
    },
    {
        "id": 9,
        "name": "Netorare",
        "parents": [7],
        "meta": False,
        "applicable": True,
        "cat": "ero",
    },
]


def _dump(tags=DUMP_TAGS) -> Response:
    return Response(200, gzip.compress(json.dumps(tags).encode()), {})


def _api_bodies(transport):
    """The JSON bodies of the API requests (the dump GET has none)."""
    return [
        json.loads(request.body)
        for request in transport.requests
        if request.url != TAGS_DUMP_URL
    ]


def _transport():
    vn = fixture_json("vndb_vn.json")
    release = fixture_json("vndb_release.json")
    vn["more"] = False
    next(item for item in vn["results"] if item["id"] == "v1").update(
        rating=78.45,
        votecount=340,
        description="A [url=https://x]story[/url] about[spoiler] a twist[/spoiler].",
    )
    release["more"] = False
    transport = FakeTransport()
    transport.route(TAGS_DUMP_URL, _dump())
    transport.route("/kana/vn", json_response(vn))
    transport.route("/kana/release", json_response(release))
    return transport


def test_vns_and_release_store_ids_are_stored(tmp_path):
    transport = _transport()
    ctx, _ = make_context(tmp_path, transport)
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    vn = rows(
        ctx.catalog,
        "SELECT title, alttitle, developers, tags, url FROM vndb_vns WHERE vn_id = 'v1'",
    )[0]
    assert vn[1] == "みんなでニャンニャン"
    assert json.loads(vn[2]) == ["Yamikumo-Communications"]
    assert json.loads(vn[3]) and vn[4] == "https://vndb.org/v1"
    assert rows(
        ctx.catalog,
        "SELECT rating, votecount, description FROM vndb_vns WHERE vn_id = 'v1'",
    ) == [(78.45, 340, "A story about.")]
    release = rows(
        ctx.catalog,
        "SELECT vn_ids, dlsite_ids FROM vndb_releases WHERE release_id = 'r80'",
    )[0]
    assert json.loads(release[0]) == ["v37"]
    assert json.loads(release[1]) == ["VJ002520"]
    # Only 18+ material is asked for.
    bodies = _api_bodies(transport)
    assert len(bodies) == 3
    assert {"description", "rating", "votecount"} <= set(bodies[0]["fields"].split(","))
    assert bodies[0]["filters"] == ["release", "=", ["minage", "=", 18]]
    assert ["minage", "=", 18] in bodies[1]["filters"]
    # The evidence pass reads every release of the same works.
    assert bodies[2]["filters"] == ["vn", "=", ["release", "=", ["minage", "=", 18]]]
    assert all(
        request.method == "POST"
        for request in transport.requests
        if request.url != TAGS_DUMP_URL
    )


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        (
            "[b]With [i]style[/i][/b].\r\n\r\n[url=https://x][u]More[/u][/url].",
            "With style.\n\nMore.",
        ),
        (
            "Start[SPOILER] hidden [spoiler]twist[/spoiler] continues[/SPOILER] end.",
            "Start end.",
        ),
        ("Safe.[spoiler] Unclosed spoiler.", "Safe."),
        ("A [spoiler]secret[/spoiler] twist.", "A twist."),
        ("One.\n\n[spoiler]Hidden paragraph.[/spoiler]\n\nTwo.", "One.\n\nTwo."),
        ("<b>Prologue</b> [English]", "Prologue [English]"),
        ("[spoiler]All hidden.[/spoiler]", None),
        (None, None),
    ],
)
def test_clean_vndb_description(raw, cleaned):
    assert clean_vndb_description(raw) == cleaned


def test_description_is_capped_at_a_word_boundary():
    cap = DESCRIPTION_MAX_CHARS
    whole_words = ("word " * ((cap - 3) // 5)).rstrip()
    assert len(whole_words) < cap
    assert clean_vndb_description(whole_words + " incomplete") == whole_words
    exact = "word " + "x" * (cap - 5)
    assert clean_vndb_description(exact + " more") == exact
    assert clean_vndb_description("短" * (cap + 10)) == "短" * cap


def test_more_pages_with_no_results_is_a_failed_step(tmp_path):
    transport = FakeTransport()
    transport.route("/kana/vn", json_response({"results": [], "more": True}))
    ctx, _ = make_context(tmp_path, transport)
    ctx.state.put("vndb", "sweep_cursor", ["vn", None])
    with pytest.raises(ValueError, match="no results"):
        VndbSource().sweep_step(ctx)


def test_refresh_follows_the_weekly_schedule(tmp_path):
    transport = _transport()
    ctx, clock = make_context(tmp_path, transport)
    run_source(VndbSource(), ctx)
    sent = len(transport.requests)
    clock.now += 6 * 86400
    run_source(VndbSource(), ctx)
    assert len(transport.requests) == sent  # under a week: nothing
    clock.now += 86400
    run_source(VndbSource(), ctx)
    assert len(transport.requests) > sent


def test_paging_continues_after_the_last_id(tmp_path):
    first = fixture_json("vndb_vn.json")  # "more": true
    last = dict(first, results=[], more=False)
    transport = FakeTransport()
    transport.route(TAGS_DUMP_URL, _dump())
    calls = {"vn": 0}

    def vn(request):
        calls["vn"] += 1
        return json_response(first if calls["vn"] == 1 else last)

    transport.route("/kana/vn", vn)
    transport.route("/kana/release", json_response({"results": [], "more": False}))
    ctx, _ = make_context(tmp_path, transport)
    run_source(VndbSource(), ctx)
    second_filters = _api_bodies(transport)[1]["filters"]
    assert ["id", ">", first["results"][-1]["id"]] in second_filters


def test_the_refresh_uses_the_background_lane(tmp_path):
    transport = _transport()
    ctx, _ = make_context(tmp_path, transport)
    fresh_step(VndbSource(), ctx)
    assert background_step(VndbSource(), ctx) is False  # tags
    assert background_step(VndbSource(), ctx) is False  # vn
    assert background_step(VndbSource(), ctx) is False  # release
    assert background_step(VndbSource(), ctx) is True  # evidence
    assert lanes(ctx.state, "vndb") == ["background"] * 4


def test_the_vn_request_asks_for_tag_ids_categories_and_lies(tmp_path):
    transport = _transport()
    ctx, _ = make_context(tmp_path, transport)
    run_source(VndbSource(), ctx)
    fields = set(_api_bodies(transport)[0]["fields"].split(","))
    assert {
        "tags.id",
        "tags.name",
        "tags.rating",
        "tags.spoiler",
        "tags.category",
        "tags.lie",
    } <= fields


def _tag(tag_id, name, rating, category="cont", spoiler=0, lie=False):
    return {
        "id": tag_id,
        "name": name,
        "rating": rating,
        "category": category,
        "spoiler": spoiler,
        "lie": lie,
    }


def test_filtered_tags():
    # Spec scenario "Filtered tags".
    vn = parse_vn(
        {
            "id": "v9",
            "tags": [
                _tag("g133", "Male Protagonist", 3.0),
                _tag("g32", "ADV", 2.0, category="tech"),
                _tag("g905", "Sexual Thing", 1.5, category="ero"),
                _tag("g514", "Spoiler Thing", 2.0, category="ero", spoiler=1),
            ],
        }
    )
    assert vn["tag_ids"] == ["g133"]


def test_tag_ids_skip_lies_and_sort_by_level_then_id():
    vn = parse_vn(
        {
            "id": "v9",
            "tags": [
                _tag("g20", "B", 2.0),
                _tag("g3", "A", 2.0),
                _tag("g7", "Lie", 3.0, lie=True),
                _tag("g9", "Top", 2.5, category="ero"),
                {"id": "bad", "name": "Bad ID", "rating": 3.0, "spoiler": 0},
            ],
        }
    )
    assert vn["tag_ids"] == ["g9", "g3", "g20"]


def test_tag_names_are_the_same_as_before():
    item = fixture_json("vndb_vn.json")["results"][0]
    # Names keep the old filter: rated 1.0 or more, no spoiler, by level.
    assert parse_vn(item)["tags"] == [
        "Robot Heroine",
        "ADV",
        "Comedy",
        "Maid Heroine",
        "Protagonist's Senpai as a Heroine",
    ]
    # The fixture has no category, so ADV (g32) is not known as technical here.
    assert parse_vn(item)["tag_ids"] == ["g126", "g32", "g104", "g112", "g113"]


def test_a_sweep_reads_the_tag_tree_before_the_first_vn_page(tmp_path):
    transport = _transport()
    ctx, _ = make_context(tmp_path, transport)
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    assert [request.url for request in transport.requests][:2] == [
        TAGS_DUMP_URL,
        "https://api.vndb.org/kana/vn",
    ]
    assert transport.requests[0].method == "GET"
    assert ctx.state.vndb_tags() == {
        "g1": VndbTag("g1", "Theme", "cont", True, False, ()),
        "g7": VndbTag("g7", "Jealousy", "cont", False, True, ("g1",)),
        "g9": VndbTag("g9", "Netorare", "ero", False, True, ("g7",)),
    }
    record = ctx.state.get("vndb", TAGS_DUMP_KEY)
    assert record["error"] is None and record["checked_at"].startswith("20")


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (Response(500, b"", {}), "HttpStatusError"),
        (Response(200, b"not gzip", {}), "gzip"),
        (Response(200, gzip.compress(b'{"tags": []}'), {}), "list of tags"),
        (Response(200, gzip.compress(b'[{"name": "No ID"}]'), {}), "numeric id"),
    ],
)
def test_a_failed_or_bad_dump_keeps_the_old_tree(tmp_path, caplog, answer, error):
    transport = FakeTransport()
    transport.route(TAGS_DUMP_URL, answer)
    vn = dict(fixture_json("vndb_vn.json"), more=False)
    transport.route("/kana/vn", json_response(vn))
    transport.route("/kana/release", json_response({"results": [], "more": False}))
    ctx, _ = make_context(tmp_path, transport)
    old = VndbTag("g7", "Jealousy", "cont", False, True, ())
    ctx.state.replace_vndb_tags([old])
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    assert ctx.state.vndb_tags() == {"g7": old}
    record = ctx.state.get("vndb", TAGS_DUMP_KEY)
    assert error in record["error"] and record["checked_at"]
    assert "kept the old tree" in caplog.text
    # The sweep went on to the VN pages.
    assert rows(ctx.catalog, "SELECT COUNT(*) FROM vndb_vns") == [(3,)]


@pytest.mark.parametrize("cursor", [["vn", "v1"], ["vn", None], ["release", "r5"]])
def test_an_old_sweep_cursor_resumes_in_place(tmp_path, cursor):
    transport = _transport()
    ctx, _ = make_context(tmp_path, transport)
    ctx.state.put("vndb", "sweep_cursor", cursor)
    VndbSource().sweep_step(ctx)
    (request,) = transport.requests
    assert request.url == f"https://api.vndb.org/kana/{cursor[0]}"
    if cursor[1] is not None:
        assert ["id", ">", cursor[1]] in json.loads(request.body)["filters"]
    assert ctx.state.get("vndb", TAGS_DUMP_KEY) is None


def test_the_vn_request_asks_for_devstatus_and_rows_keep_it(tmp_path):
    transport = _transport()
    ctx, _ = make_context(tmp_path, transport)
    run_source(VndbSource(), ctx)
    assert "devstatus" in _api_bodies(transport)[0]["fields"].split(",")
    columns = {
        str(row[1])
        for row in ctx.catalog.conn.execute("PRAGMA table_info(vndb_vns)").fetchall()
    }
    assert "devstatus" in columns


@pytest.mark.parametrize(
    ("raw", "stored"),
    [(0, 0), (1, 1), (2, 2), (3, None), (True, None), ("2", None), (None, None)],
)
def test_parse_vn_keeps_only_known_dev_statuses(raw, stored):
    item = {"id": "v5", "title": "Novel", "devstatus": raw}
    assert parse_vn(item)["devstatus"] == stored


def test_a_cancelled_novel_keeps_its_status_in_the_catalog(tmp_path):
    transport = _transport()
    ctx, _ = make_context(tmp_path, transport)
    vn = fixture_json("vndb_vn.json")
    first = vn["results"][0]
    first["devstatus"] = 2
    row = parse_vn(first)
    _ = ctx.catalog.upsert("vndb_vns", "vn_id", [row], "2026-12-10T00:00:00Z")
    stored = ctx.catalog.conn.execute(
        "SELECT devstatus FROM vndb_vns WHERE vn_id = ?", (first["id"],)
    ).fetchone()
    assert stored == (2,)


# --- enrich-vndb-metadata: work observations ---------------------------------


def _enriched_transport(evidence=None):
    transport = FakeTransport()
    transport.route(TAGS_DUMP_URL, _dump())
    transport.route("/kana/vn", json_response(fixture_json("vndb_vn_enriched.json")))

    def release(request):
        body = json.loads(request.body)
        if body["filters"][0] == "vn" or body["filters"][1][0] == "vn":
            return json_response(evidence or fixture_json("vndb_release_evidence.json"))
        return json_response({"results": [], "more": False})

    transport.route("/kana/release", release)
    return transport


def _enriched_vn(vn_id="v17"):
    return next(
        item
        for item in fixture_json("vndb_vn_enriched.json")["results"]
        if item["id"] == vn_id
    )


def test_a_vn_keeps_its_available_languages(tmp_path):
    vn = fixture_json("vndb_vn.json")
    vn["more"] = False
    next(item for item in vn["results"] if item["id"] == "v1").update(
        olang="ja", languages=["ja", "en", "zh-Hans"]
    )
    transport = FakeTransport()
    transport.route(TAGS_DUMP_URL, _dump())
    transport.route("/kana/vn", json_response(vn))
    transport.route("/kana/release", json_response({"results": [], "more": False}))
    ctx, _ = make_context(tmp_path, transport)
    run_source(VndbSource(), ctx)
    fields = _api_bodies(transport)[0]["fields"].split(",")
    assert "languages" in fields and "olang" in fields
    assert rows(
        ctx.catalog,
        "SELECT olang, languages FROM vndb_vns WHERE vn_id = 'v1'",
    ) == [("ja", '["ja", "en", "zh-Hans"]')]
    # An answer without the field says nothing about the languages.
    others = rows(ctx.catalog, "SELECT languages FROM vndb_vns WHERE vn_id != 'v1'")
    assert others and set(others) == {(None,)}


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        (["ja", "en"], ["ja", "en"]),
        (["en", 3, "", None, "en"], ["en"]),
        ([], []),
        (None, None),
        ("en", None),
        ({"en": True}, None),
    ],
)
def test_parse_vn_reads_available_languages(raw, stored):
    row = parse_vn({"id": "v5", "title": "Novel", "olang": "ja", "languages": raw})
    assert row["languages"] == stored and row["olang"] == "ja"


def test_a_store_from_before_the_available_languages(tmp_path):
    from catalog_server.store import CatalogStore

    path = str(tmp_path / "catalog.sqlite")
    catalog = CatalogStore(path)
    row = parse_vn({"id": "v5", "title": "Novel", "olang": "ja", "languages": ["en"]})
    _ = catalog.upsert("vndb_vns", "vn_id", [row], "2026-12-10T00:00:00Z")
    with catalog.conn:
        _ = catalog.conn.execute("ALTER TABLE vndb_vns DROP COLUMN languages")
    catalog.close()
    catalog = CatalogStore(path)
    read = "SELECT olang, languages FROM vndb_vns WHERE vn_id = 'v5'"
    assert rows(catalog, read) == [("ja", None)]
    # VNDB gave an empty list: not the same as not read yet.
    _ = catalog.upsert(
        "vndb_vns", "vn_id", [{**row, "languages": []}], "2026-12-17T00:00:00Z"
    )
    assert rows(catalog, read) == [("ja", "[]")]
    catalog.close()


def test_the_vn_request_asks_for_the_work_fields(tmp_path):
    transport = _transport()
    ctx, _ = make_context(tmp_path, transport)
    run_source(VndbSource(), ctx)
    fields = set(_api_bodies(transport)[0]["fields"].split(","))
    assert {
        "aliases",
        "titles.lang",
        "titles.title",
        "titles.latin",
        "titles.official",
        "titles.main",
        "platforms",
        "length",
        "length_minutes",
        "length_votes",
        "relations.id",
        "relations.relation",
        "relations.relation_official",
        "image.dims",
        "image.sexual",
        "image.violence",
        "image.votecount",
        "screenshots.url",
        "screenshots.dims",
        "screenshots.sexual",
        "screenshots.release.id",
    } <= fields


def test_multiple_titles_keep_role_and_language():
    # Spec scenario "Multiple titles".
    row = parse_vn(_enriched_vn())
    assert row["title"] == "Ever17 -the out of infinity-"
    assert row["alttitle"] == "エバー17"
    assert row["aliases"] == ["E17", "Ever 17"]
    assert row["titles"] == [
        {
            "lang": "ja",
            "title": "エバー17",
            "latin": "Ever17",
            "official": True,
            "main": True,
        },
        {
            "lang": "en",
            "title": "Ever17 -the out of infinity-",
            "official": True,
            "main": False,
        },
        {
            "lang": "zh-Hans",
            "title": "时空轮回",
            "latin": "Shikong Lunhui",
            "official": False,
            "main": False,
        },
    ]


def test_platforms_length_and_typed_relations():
    row = parse_vn(_enriched_vn())
    assert row["platforms"] == ["win", "ps2", "psp"]
    # The category (1-5), the average play time in minutes and its votes.
    assert (row["length"], row["length_minutes"], row["length_votes"]) == (
        4,
        2190,
        312,
    )
    assert row["relations"] == [
        {"vn_id": "v18", "relation": "seq", "official": True},
        {"vn_id": "v1234", "relation": "fan", "official": False},
    ]


def test_empty_and_missing_work_fields_stay_distinct():
    empty = parse_vn(_enriched_vn("v18"))
    assert empty["aliases"] == [] and empty["relations"] == []
    assert empty["length"] is None and empty["length_minutes"] is None
    assert empty["length_votes"] == 0
    missing = parse_vn({"id": "v5", "title": "Old answer"})
    for column in ("aliases", "titles", "platforms", "relations", "length"):
        assert missing[column] is None


def test_cover_scores_and_a_cover_without_votes():
    scored = parse_vn(_enriched_vn())
    assert (
        scored["cover_width"],
        scored["cover_height"],
        scored["cover_sexual"],
        scored["cover_violence"],
        scored["cover_votecount"],
    ) == (256, 363, 0.0, 0.0, 14)
    unvoted = parse_vn(_enriched_vn("v18"))
    assert unvoted["cover_sexual"] is None and unvoted["cover_votecount"] == 0


def test_missing_score_is_unclassified():
    # Spec scenario "Missing score".
    from core.catalog_format import vndb_image_content

    assert vndb_image_content(None, None, None) == "unclassified"
    assert vndb_image_content(0, 0, 0) == "unclassified"
    assert vndb_image_content(0.1, 0, 9) == "safe"
    assert vndb_image_content(0.7, 0, 9) == "suggestive"
    assert vndb_image_content(1.8, 0, 9) == "explicit"
    assert vndb_image_content(0, 1.2, 9) == "violent"


def test_screenshots_are_staged_with_content_roles_and_facts(tmp_path):
    transport = _enriched_transport()
    ctx, _ = make_context(tmp_path, transport)
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    revision, assets = ctx.state.provider_gallery("vndb")["v17"]
    assert assets == [
        ("screenshot", "https://t.vndb.org/sf/01/1.jpg"),
        ("screenshot_mature", "https://t.vndb.org/sf/02/2.jpg"),
        ("screenshot_unclassified", "https://t.vndb.org/sf/03/3.jpg"),
        ("screenshot_unclassified", "https://t.vndb.org/sf/04/4.jpg"),
    ]
    facts = ctx.state.provider_gallery_facts("vndb")["v17"]
    assert facts["https://t.vndb.org/sf/01/1.jpg"] == {
        "width": 800,
        "height": 600,
        "sexual": 0.1,
        "violence": 0.0,
        "votecount": 9,
        "release_id": "r200",
    }
    assert facts["https://t.vndb.org/sf/04/4.jpg"] == {"width": 640, "height": 480}
    # The core row holds the revision the staged references belong to.
    assert rows(
        ctx.catalog, "SELECT asset_revision FROM vndb_vns WHERE vn_id = 'v17'"
    ) == [(revision,)]
    assert "v18" not in ctx.state.provider_gallery("vndb")
    assert rows(
        ctx.catalog, "SELECT asset_revision FROM vndb_vns WHERE vn_id = 'v18'"
    ) == [(None,)]


def test_work_columns_reach_the_catalog_as_json(tmp_path):
    transport = _enriched_transport()
    ctx, _ = make_context(tmp_path, transport)
    run_source(VndbSource(), ctx)
    aliases, titles, platforms, relations = rows(
        ctx.catalog,
        "SELECT aliases, titles, platforms, relations FROM vndb_vns "
        + "WHERE vn_id = 'v17'",
    )[0]
    assert json.loads(aliases) == ["E17", "Ever 17"]
    assert [title["lang"] for title in json.loads(titles)] == ["ja", "en", "zh-Hans"]
    assert json.loads(platforms) == ["win", "ps2", "psp"]
    assert json.loads(relations)[0] == {
        "vn_id": "v18",
        "relation": "seq",
        "official": True,
    }


# --- enrich-vndb-metadata: release evidence pages ----------------------------

from catalog_server.sources.vndb import (  # noqa: E402
    EVIDENCE_ENV,
    EVIDENCE_GENERATION_KEY,
    EVIDENCE_PROGRESS_KEY,
    parse_release_evidence,
)


def _release(number, vns=("v17",), **extra):
    return {
        "id": f"r{number}",
        "title": f"Release {number}",
        "released": "2020-01-01",
        "minage": 18,
        "patch": False,
        "official": True,
        "engine": "KiriKiri",
        "languages": [{"lang": "ja", "mtl": False, "main": True}],
        "vns": [{"id": vn, "rtype": "complete"} for vn in vns],
        "extlinks": [],
        **extra,
    }


def _evidence_pages(releases, page_size=100):
    """A /release handler for the evidence pass that pages like VNDB: by
    release ID after the cursor, `page_size` per answer."""
    ordered = sorted(releases, key=lambda item: int(item["id"][1:]))

    def answer(request):
        body = json.loads(request.body)
        filters = body["filters"]
        if filters[0] != "vn" and filters[1][0] != "vn":
            return json_response({"results": [], "more": False})
        after = filters[2][2] if filters[0] == "and" else None
        rest = [
            item
            for item in ordered
            if after is None or int(item["id"][1:]) > int(after[1:])
        ]
        page = rest[:page_size]
        return json_response({"results": page, "more": len(rest) > page_size})

    return answer


def _evidence_transport(releases, page_size=100, fail_after=None):
    transport = FakeTransport()
    transport.route(TAGS_DUMP_URL, _dump())
    transport.route("/kana/vn", json_response(fixture_json("vndb_vn_enriched.json")))
    pages = _evidence_pages(releases, page_size)
    calls = {"evidence": 0}

    def release(request):
        body = json.loads(request.body)
        filters = body["filters"]
        if filters[0] == "vn" or filters[1][0] == "vn":
            calls["evidence"] += 1
            if fail_after is not None and calls["evidence"] > fail_after:
                return Response(502, b"", {})
        return pages(request)

    transport.route("/kana/release", release)
    return transport


def _evidence_ids(state):
    return sorted(str(record["release_id"]) for record in state.vndb_release_evidence())


def test_evidence_follows_every_page_past_one_hundred(tmp_path):
    releases = [_release(n) for n in range(1, 251)]
    transport = _evidence_transport(releases)
    ctx, _ = make_context(tmp_path, transport)
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    bodies = [
        body
        for body in _api_bodies(transport)
        if body["fields"].startswith("id,title,alttitle,released,minage")
    ]
    assert len(bodies) == 3
    assert bodies[1]["filters"][2] == ["id", ">", "r100"]
    assert bodies[2]["filters"][2] == ["id", ">", "r200"]
    assert all(body["results"] == 100 and body["sort"] == "id" for body in bodies)
    assert len(_evidence_ids(ctx.state)) == 250
    generation = ctx.state.get("vndb", EVIDENCE_GENERATION_KEY)
    assert generation["releases"] == 250 and generation["requests"] == 3
    assert generation["bytes"] > 0 and generation["completed_at"]
    assert ctx.state.get("vndb", EVIDENCE_PROGRESS_KEY) is None
    assert ctx.state.staged_vndb_release_count() == 0


def test_a_shared_release_is_kept_once_with_every_work(tmp_path):
    shared = _release(5, vns=("v17", "v18"))
    transport = _evidence_transport([_release(1), shared])
    ctx, _ = make_context(tmp_path, transport)
    run_source(VndbSource(), ctx)
    records = {
        str(record["release_id"]): record
        for record in ctx.state.vndb_release_evidence()
    }
    assert sorted(records) == ["r1", "r5"]
    assert [vn["vn_id"] for vn in records["r5"]["vns"]] == ["v17", "v18"]
    # The same release on two pages (a repeat of an earlier page) stays one row.
    _ = ctx.state.stage_vndb_releases([parse_release_evidence(shared)], "later")
    _ = ctx.state.stage_vndb_releases([parse_release_evidence(shared)], "later")
    assert ctx.state.staged_vndb_release_count() == 1


def test_evidence_pages_wait_for_the_shared_vndb_budget(tmp_path):
    # 160 one-release pages: past 150 requests in 5 minutes the pacer waits
    # instead of failing; ordinary VN and release pages count too.
    releases = [_release(n) for n in range(1, 161)]
    transport = _evidence_transport(releases, page_size=1)
    ctx, clock = make_context(tmp_path, transport)
    start = clock.now
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    sent = len(transport.requests)
    assert sent == 1 + 1 + 1 + 160  # dump, vn, release, evidence pages
    # Never more than 150 requests in any 5 minutes.
    assert clock.now - start >= 300
    assert len(_evidence_ids(ctx.state)) == 160


def test_an_interrupted_pass_keeps_the_complete_generation(tmp_path):
    # Spec scenario "Interrupted pagination".
    first = [_release(n) for n in range(1, 151)]
    ctx, clock = make_context(tmp_path, _evidence_transport(first))
    assert run_source(VndbSource(), ctx).sweep_completed
    links_before = rows(ctx.catalog, "SELECT * FROM vndb_releases ORDER BY release_id")
    complete = _evidence_ids(ctx.state)
    generation = ctx.state.get("vndb", EVIDENCE_GENERATION_KEY)

    # The next week's pass: r1 is gone and r300 is new, but page 2 fails.
    clock.now += 7 * 86400
    second = [_release(n) for n in range(2, 151)] + [_release(300)]
    ctx.pacer._transport = _evidence_transport(second, fail_after=1)
    result = run_source(VndbSource(), ctx)
    assert result.status == "error"
    # The published generation is untouched: nothing retired, nothing added.
    assert _evidence_ids(ctx.state) == complete and "r1" in complete
    assert ctx.state.get("vndb", EVIDENCE_GENERATION_KEY) == generation
    assert ctx.state.staged_vndb_release_count() == 100
    assert ctx.state.get("vndb", "sweep_cursor") == ["evidence", "r101"]
    # Canonical links come only from the store-link release pages.
    assert rows(ctx.catalog, "SELECT * FROM vndb_releases ORDER BY release_id") == (
        links_before
    )

    # The next run resumes after the last stored page and completes.
    ctx.pacer._transport = _evidence_transport(second)
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    ids = _evidence_ids(ctx.state)
    assert "r1" not in ids and "r300" in ids and len(ids) == 150
    resumed = json.loads(ctx.pacer._transport.requests[0].body)
    assert resumed["filters"][2] == ["id", ">", "r101"]


def test_a_reset_abandons_the_running_pass_only(tmp_path):
    ctx, _ = make_context(tmp_path, _evidence_transport([_release(1)]))
    run_source(VndbSource(), ctx)
    _ = ctx.state.stage_vndb_releases([parse_release_evidence(_release(9))], "x")
    VndbSource().reset_sweep(ctx)
    assert ctx.state.staged_vndb_release_count() == 0
    assert _evidence_ids(ctx.state) == ["r1"]


def test_evidence_can_be_switched_off_for_a_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv(EVIDENCE_ENV, "0")
    transport = _evidence_transport([_release(1)])
    ctx, _ = make_context(tmp_path, transport)
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    assert len(_api_bodies(transport)) == 2  # vn and release pages only
    assert _evidence_ids(ctx.state) == []


def test_the_bench_measures_pages_bytes_and_the_sweep(tmp_path):
    from catalog_server.tools.bench_vndb_releases import measure, sweep_seconds

    releases = [
        _release(n, vns=("v17", "v18") if n == 3 else ("v17",)) for n in range(1, 251)
    ]
    pages = _evidence_pages(releases)
    sent = []

    class _Request:
        def __init__(self, body):
            self.body = json.dumps(body).encode()

    def post(endpoint, body):
        sent.append((endpoint, body))
        if body.get("count"):
            counts = {"vn": 16000, "release": 21484}
            if endpoint == "release" and body["filters"][0] == "vn":
                return json.dumps({"count": 250, "results": [], "more": False}).encode()
            return json.dumps(
                {"count": counts[endpoint], "results": [], "more": False}
            ).encode()
        if endpoint == "vn":
            return json.dumps(fixture_json("vndb_vn_enriched.json")).encode()
        return pages(_Request(body)).body

    pauses = []
    report = measure(post, 3, str(tmp_path), pause=pauses.append)
    assert pauses == [2.0] * 7
    assert report["measurement_requests"] == len(sent)
    assert report["releases_of_eligible_vns"] == 250
    assert report["measured_evidence_pages"] == 3
    assert report["measured_releases"] == 250
    assert report["pages"] == {"vn": 160, "release": 215, "evidence": 3}
    assert report["requests_per_sweep"] == {"before": 376, "after": 379}
    assert report["bytes_per_evidence_page"] > 0
    assert report["package_estimate_bytes"] > 0
    # Three counts, three evidence pages, two VN pages; nothing else.
    assert len(sent) == 8
    # The pacer: 150 requests per 5 minutes, 1 second apart.
    assert sweep_seconds(150) == 149.0
    assert sweep_seconds(151) == 300.0
    assert sweep_seconds(379) == 678.0


def test_resume_after_promotion_does_not_republish_only_the_final_page(tmp_path):
    from catalog_server.packages import vndb_release_evidence

    transport = _evidence_transport([_release(i) for i in range(1, 251)])
    ctx, _ = make_context(tmp_path, transport)
    source = VndbSource()
    for _ in range(10):
        if source.sweep_step(ctx):
            break
    else:
        pytest.fail("sweep failed to complete")
    before = len(transport.requests)
    # Restart after the generation was committed but before runner cleanup.
    assert VndbSource().sweep_step(ctx)
    assert len(transport.requests) == before
    evidence = vndb_release_evidence(ctx.catalog, ctx.state)
    assert evidence and len(evidence.records) == len(evidence.listings) == 250
    assert ("v17", "r1", "complete") in evidence.listings


@pytest.mark.parametrize(
    "page",
    [
        {},
        {"results": []},
        {"results": [None], "more": False},
        {"results": [_release(1)], "more": True},
        {"results": [_release(9, vns=())], "more": False},
    ],
)
def test_bad_evidence_page_cannot_replace_a_complete_generation(tmp_path, page):
    ctx, _ = make_context(tmp_path, _evidence_transport([_release(2)]))
    assert run_source(VndbSource(), ctx).sweep_completed
    ctx.state.put("vndb", "sweep_cursor", ["evidence", "r1"])
    transport = FakeTransport()
    transport.route("/kana/release", json_response(page))
    ctx.pacer._transport = transport
    with pytest.raises(ValueError):
        VndbSource().sweep_step(ctx)
    assert _evidence_ids(ctx.state) == ["r2"]
    assert ctx.state.get("vndb", "sweep_cursor") == ["evidence", "r1"]
