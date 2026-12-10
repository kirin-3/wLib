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
    assert len(bodies) == 2
    assert {"description", "rating", "votecount"} <= set(bodies[0]["fields"].split(","))
    assert bodies[0]["filters"] == ["release", "=", ["minage", "=", 18]]
    assert ["minage", "=", 18] in bodies[1]["filters"]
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
    assert background_step(VndbSource(), ctx) is True  # release
    assert lanes(ctx.state, "vndb") == ["background"] * 3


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
