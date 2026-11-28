# SPDX-License-Identifier: GPL-3.0-or-later
import json
import re

import pytest

from catalog_fakes import (
    lanes,
    FakeTransport,
    fixture_bytes,
    fixture_json,
    json_response,
    make_context,
    rows,
)
from catalog_server.config import DESCRIPTION_MAX_CHARS
from catalog_server.net import Response
from catalog_server.runner import background_step, fresh_step
from catalog_server.sources.ryuugames import RyuugamesSource, clean_title, parse_post


def _transport():
    transport = FakeTransport()
    transport.route(
        "/wp-json/wp/v2/posts",
        Response(
            200,
            fixture_bytes("ryuugames_posts.json"),
            {"X-WP-Total": "3", "X-WP-TotalPages": "1"},
        ),
    )
    return transport


def test_posts_store_ids_version_and_categories(tmp_path):
    ctx, _ = make_context(tmp_path, _transport())
    assert RyuugamesSource().sweep_step(ctx) is True
    stored = {
        row[0]: row[1:]
        for row in rows(
            ctx.catalog,
            "SELECT post_id, title, version, developer, categories, rj_codes, steam_ids, vndb_ids, cover_url "
            "FROM ryuu_posts",
        )
    }
    title, version, developer, categories, rj, steam, vndb, cover = stored[116270]
    assert (title, version, developer) == ("Snow x Hime", "V2.7.1", "Kazuya, tensun3d")
    assert json.loads(categories) == ["English", "Japanese RAW"]
    assert json.loads(steam) == ["3771570"] and json.loads(rj) == []
    assert cover.startswith("https://www.ryuugames.com/wp-content/uploads/")
    assert json.loads(stored[169623][4]) == ["RJ01071738"]
    assert json.loads(stored[24446][6]) == ["v2480"]


def test_parse_metadata_from_saved_posts():
    posts = {post["id"]: post for post in fixture_json("ryuugames_posts.json")}
    titled = parse_post(posts[24446])
    assert titled["original_title"] == "兄嫁はいじっぱり"
    assert titled["language"] == "Japanese"
    assert titled["description"] == "…"
    dashed = parse_post(posts[116270])
    assert dashed["original_title"] is None
    assert dashed["language"] == "Japanese, English, Chinese, etc (official)"


def test_reread_fills_metadata_on_an_existing_post(tmp_path):
    ctx, _ = make_context(tmp_path, _transport())
    first_seen = "2026-10-01T00:00:00Z"
    ctx.catalog.upsert(
        "ryuu_posts",
        "post_id",
        [
            {
                "post_id": 24446,
                "title": "Old title",
                "raw_title": "Old title",
                "url": "u",
            }
        ],
        first_seen,
    )
    assert RyuugamesSource().sweep_step(ctx)
    assert rows(
        ctx.catalog,
        "SELECT original_title, language, description, first_seen "
        "FROM ryuu_posts WHERE post_id = 24446",
    ) == [("兄嫁はいじっぱり", "Japanese", "…", first_seen)]


@pytest.mark.parametrize(
    "heading",
    [
        "SCREENSHOTS",
        "LINK DOWNLOAD&nbsp;( 2.07GB )",
        "LINK DOWNLOAD (size :<br>568 MB)",
    ],
)
def test_parse_info_and_description_sections(heading):
    post = parse_post(
        {
            "id": 1,
            "content": {
                "rendered": "<h4>INFO</h4><div>Original Title : 雪×姫</div>"
                "<p>Language :<strong>Japanese, English</strong></p>"
                "<h4>DESCRIPTION</h4><p>First &amp; <i>short</i> paragraph.</p>"
                "<p>Second paragraph.<BR/>Its second line.</p>"
                f"<h4>{heading}</h4><p>Unrelated text.</p>"
            },
        }
    )
    assert post["original_title"] == "雪×姫"
    assert post["language"] == "Japanese, English"
    assert post["description"] == (
        "First & short paragraph.\n\nSecond paragraph.\nIts second line."
    )


def test_description_is_capped_to_snapshot_budget():
    text = "a" * (DESCRIPTION_MAX_CHARS + 1)
    post = parse_post(
        {"id": 1, "content": {"rendered": f"<h4>DESCRIPTION</h4><p>{text}</p>"}}
    )
    assert post["description"] == text[:DESCRIPTION_MAX_CHARS]


def test_description_cap_does_not_split_a_word():
    kept = ("word " * ((DESCRIPTION_MAX_CHARS - 5) // 5)).rstrip()
    post = parse_post(
        {
            "id": 1,
            "content": {"rendered": f"<h4>DESCRIPTION</h4><p>{kept} incomplete</p>"},
        }
    )
    assert post["description"] == kept


@pytest.mark.parametrize("original_title", ["–", "-", ""])
def test_a_post_without_description_is_still_stored(tmp_path, original_title):
    transport = FakeTransport()
    transport.route(
        "/wp-json/wp/v2/posts",
        json_response(
            [
                {
                    "id": 1,
                    "title": {"rendered": "Game"},
                    "content": {
                        "rendered": "<h4>INFO</h4><div>Original Title : "
                        + original_title
                        + "</div><h4>LINK DOWNLOAD</h4><p>Other text.</p>"
                    },
                }
            ],
            headers={"X-WP-TotalPages": "1"},
        ),
    )
    ctx, _ = make_context(tmp_path, transport)
    assert RyuugamesSource().sweep_step(ctx)
    assert rows(
        ctx.catalog, "SELECT title, original_title, description FROM ryuu_posts"
    ) == [("Game", None, None)]


def test_an_empty_page_inside_the_post_list_is_a_failed_step(tmp_path):
    def transport(request):
        page = int(re.search(r"[?&]page=(\d+)", request.url).group(1))
        if page == 1:
            return Response(
                200, fixture_bytes("ryuugames_posts.json"), {"X-WP-TotalPages": "3"}
            )
        return Response(200, b"[]", {"X-WP-TotalPages": "3"})

    ctx, _ = make_context(tmp_path, transport)
    source = RyuugamesSource()
    assert source.sweep_step(ctx) is False
    with pytest.raises(ValueError, match="empty page"):
        source.sweep_step(ctx)


def test_a_400_on_the_first_page_does_not_empty_the_catalog(tmp_path):
    ctx, _ = make_context(
        tmp_path,
        lambda request: Response(400, b'{"code":"rest_post_invalid_page_number"}'),
    )
    ctx.catalog.upsert(
        "ryuu_posts",
        "post_id",
        [{"post_id": 1, "title": "T", "raw_title": "T", "url": "u"}],
        "2026-01-01T00:00:00Z",
    )
    with pytest.raises(ValueError, match="first page"):
        RyuugamesSource().sweep_step(ctx)


def test_download_links_are_never_stored(tmp_path):
    raw = fixture_bytes("ryuugames_posts.json").decode()
    assert "cloud.ryuugames.com" in raw and "ouo.io" in raw
    ctx, _ = make_context(tmp_path, _transport())
    RyuugamesSource().sweep_step(ctx)
    dump = "\n".join(ctx.catalog.conn.iterdump())
    assert "cloud.ryuugames.com" not in dump
    assert "ouo.io" not in dump
    assert "LINK DOWNLOAD" not in dump


def test_incremental_uses_modified_after(tmp_path):
    transport = _transport()
    ctx, clock = make_context(tmp_path, transport)
    source = RyuugamesSource()
    source.incremental(ctx)
    assert transport.requests == []  # first install: the sweep does the work
    source.sweep_step(ctx)
    source.reset_sweep(ctx)
    since = ctx.state.get("ryuugames", "modified_since")
    clock.now += 3600
    source.incremental(ctx)
    url = transport.requests[-1].url
    assert "orderby=modified" in url
    assert "modified_after=" + since.replace(":", "%3A") in url
    assert ctx.state.get("ryuugames", "modified_since") > since


def test_clean_title():
    assert clean_title("[ENG] Snow x Hime (V2.7.1) (V26.10.24) Uncensored") == (
        "Snow x Hime",
        "V2.7.1",
    )
    assert clean_title("Aniyome wa Ijippari Free Download") == (
        "Aniyome wa Ijippari",
        None,
    )
    assert clean_title("Saimin App (RJ01071738)")[0] == "Saimin App"


def test_the_fresh_check_and_a_sweep_step_use_their_lanes(tmp_path):
    transport = _transport()
    ctx, clock = make_context(tmp_path, transport)
    source = RyuugamesSource()
    assert background_step(source, ctx) is True
    clock.now += 3600
    fresh_step(source, ctx)
    # The first sweep's page (it sets the mark for later checks), then the hourly check.
    assert lanes(ctx.state, "ryuugames") == ["background", "fresh"]
