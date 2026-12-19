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


# --- Allowlisted observations (enrich-community-provider-metadata) -----------


def _posts():
    return {post["id"]: post for post in fixture_json("ryuugames_posts.json")}


def test_aliases_dates_languages_and_store_ids_from_saved_posts():
    posts = _posts()
    saimin = parse_post(posts[169623])
    assert saimin["aliases"] == [
        "Saimin App Clicker ~Kareshi Mochi One-chan wa Boku no Omocha~",
        "Hypnosis App Clicker ~My Older Sister Who Has a Boyfriend is My Toy~",
    ]
    assert saimin["released_at"] == "2023-07-16"
    # "Japanese (Official)" names the original language, not a translation.
    assert saimin["original_language"] == "Japanese"
    assert saimin["official_languages"] == [] and saimin["translation"] is None
    snow = parse_post(posts[116270])
    assert snow["aliases"] == []
    assert snow["release_text"] == "2026-10-18 (latest)"
    assert snow["released_at"] == "2026-10-18"
    assert snow["original_language"] is None
    assert snow["official_languages"] == ["Japanese", "English", "Chinese"]
    assert snow["featured_media"] == 116273
    old = parse_post(posts[24446])
    assert old["getchu_ids"] == ["370526"] and old["vndb_ids"] == ["v2480"]
    assert old["released_at"] is None and old["featured_media"] is None


@pytest.mark.parametrize(
    ("line", "aliases"),
    [
        ("Title : My Game, Other Name Here", ["Other Name Here"]),
        # A one-word part means the comma belongs to the title.
        ("Title : Yes, Master", ["Yes, Master"]),
        ("Title : –", []),
    ],
)
def test_alias_lines(line, aliases):
    post = parse_post(
        {
            "id": 1,
            "title": {"rendered": "My Game"},
            "content": {"rendered": f"<h4>INFO</h4><div>{line}</div>"},
        }
    )
    assert post["aliases"] == aliases


def test_mtl_category_is_a_machine_hint_and_the_date_text_stays():
    post = parse_post(
        {
            "id": 1,
            "title": {"rendered": "[MTL] Game"},
            "categories": [22377],
            "content": {
                "rendered": "<h4>INFO</h4><div>Language : English<br />"
                "Released date : soon (2026-02-30)</div>"
            },
        }
    )
    assert post["translation"] == "machine"
    assert post["original_language"] is None
    assert post["release_text"] == "soon (2026-02-30)"
    assert post["released_at"] is None


def test_passwords_download_links_and_body_html_are_never_stored(tmp_path):
    body = (
        '<img src="https://www.ryuugames.com/wp-content/uploads/2026/01/c.jpg" />'
        "<h4>INFO</h4><div>Title : Secret Game<br />Language : Japanese</div>"
        "<h4>DESCRIPTION</h4><p>A story.</p><p>Password: hunter2</p>"
        "<p>解凍パスワード：abc</p>"
        '<h4 class="ryuuline">LINK DOWNLOAD</h4>'
        '<a href="https://store.steampowered.com/app/999/">Steam mirror</a>'
        '<a href="https://mega.nz/file/abc#key">MEGA</a><p>Pass: ryuugames</p>'
        "<p>RJ09999999</p>"
    )
    transport = FakeTransport()
    transport.route(
        "/wp-json/wp/v2/posts",
        json_response(
            [
                {
                    "id": 5,
                    "title": {"rendered": "Secret Game"},
                    "content": {"rendered": body},
                }
            ],
            headers={"X-WP-TotalPages": "1"},
        ),
    )
    ctx, _ = make_context(tmp_path, transport)
    assert RyuugamesSource().sweep_step(ctx)
    dump = "\n".join(ctx.catalog.conn.iterdump())
    for secret in (
        "hunter2",
        "abc",
        "ryuugames'",
        "mega.nz",
        "LINK DOWNLOAD",
        "<p>",
        "<h4",
    ):
        assert secret not in dump, secret
    stored = rows(
        ctx.catalog,
        "SELECT description, steam_ids, rj_codes FROM ryuu_posts WHERE post_id = 5",
    )
    # IDs after the download heading are not the game's.
    assert stored == [("A story.", "[]", "[]")]


# --- Featured images ---------------------------------------------------------


def _media(post_id, media_id, url=None, media_type="image"):
    return {
        "id": media_id,
        "post": post_id,
        "media_type": media_type,
        "source_url": url
        or f"https://www.ryuugames.com/wp-content/uploads/2026/01/{media_id}.jpg",
    }


def _store_posts(ctx, posts):
    ctx.catalog.upsert(
        "ryuu_posts",
        "post_id",
        [
            {
                "post_id": post_id,
                "title": f"P{post_id}",
                "raw_title": f"P{post_id}",
                "url": "u",
                "cover_url": cover,
                "featured_media": media,
            }
            for post_id, media, cover in posts
        ],
        "2026-01-01T00:00:00Z",
    )


def _covers(ctx):
    return {
        row[0]: row[1:]
        for row in rows(
            ctx.catalog,
            "SELECT post_id, cover_url, featured_cover_url, featured_checked FROM ryuu_posts",
        )
    }


def test_featured_images_fill_only_missing_covers(tmp_path):
    transport = FakeTransport()
    transport.route(
        "/wp-json/wp/v2/media",
        json_response(
            [
                _media(1, 11),
                # Attached to another post: not this post's image.
                _media(99, 12),
                # Not an image.
                _media(3, 13, media_type="file"),
                # Off the upload path, or another host.
                _media(4, 14, "https://cdn.example.com/x.jpg"),
                _media(5, 15, "https://www.ryuugames.com/download/x.jpg"),
            ]
        ),
    )
    ctx, _ = make_context(tmp_path, transport)
    _store_posts(
        ctx,
        [
            (1, 11, None),
            (2, 12, None),
            (3, 13, None),
            (4, 14, None),
            (5, 15, None),
            (6, 16, "https://www.ryuugames.com/wp-content/uploads/body.jpg"),
            (7, None, None),
        ],
    )
    assert RyuugamesSource().fill_featured_covers(ctx) == 1
    assert len(transport.requests) == 1
    assert "include=11,12,13,14,15&per_page=5" in transport.requests[0].url
    covers = _covers(ctx)
    assert covers[1][1] == "https://www.ryuugames.com/wp-content/uploads/2026/01/11.jpg"
    for post_id in (2, 3, 4, 5):
        assert covers[post_id][1] is None and covers[post_id][2] == post_id + 10
    # A body cover is kept and never looked up; a post without an ID is skipped.
    assert covers[6] == (
        "https://www.ryuugames.com/wp-content/uploads/body.jpg",
        None,
        None,
    )
    assert covers[7] == (None, None, None)
    # Checked IDs are not asked again.
    transport.requests.clear()
    assert RyuugamesSource().fill_featured_covers(ctx) == 0
    assert transport.requests == []


def test_featured_lookup_is_bounded_and_an_interruption_stores_nothing(tmp_path):
    calls = []

    def answer(request):
        calls.append(request.url)
        if len(calls) == 2:
            raise OSError("connection reset")
        ids = [
            int(v)
            for v in re.search(r"include=([\d,]+)", request.url).group(1).split(",")
        ]
        return json_response([_media(media_id - 1000, media_id) for media_id in ids])

    ctx, _ = make_context(tmp_path, answer)
    _store_posts(ctx, [(post_id, post_id + 1000, None) for post_id in range(1, 121)])
    source = RyuugamesSource()
    with pytest.raises(OSError):
        source.fill_featured_covers(ctx, batches=3)
    covers = _covers(ctx)
    # The first batch (the newest 50 posts) was stored, the second was not.
    assert sum(1 for value in covers.values() if value[1]) == 50
    assert all(covers[post_id][2] is None for post_id in range(1, 71))
    calls.clear()
    assert source.fill_featured_covers(ctx, batches=1) == 50
    assert len(calls) == 1


def test_an_unusable_featured_image_keeps_the_earlier_one(tmp_path):
    good = "https://www.ryuugames.com/wp-content/uploads/2026/01/old.jpg"
    transport = FakeTransport()
    transport.route(
        "/wp-json/wp/v2/media",
        json_response([_media(1, 22, "https://evil.example/cover.jpg")]),
    )
    ctx, _ = make_context(tmp_path, transport)
    _store_posts(ctx, [(1, 22, None)])
    ctx.catalog.conn.execute(
        "UPDATE ryuu_posts SET featured_cover_url = ?, featured_checked = 21", (good,)
    )
    RyuugamesSource().fill_featured_covers(ctx)
    assert _covers(ctx)[1] == (None, good, 22)


def test_a_reread_keeps_the_featured_cover(tmp_path):
    ctx, _ = make_context(tmp_path, _transport())
    source = RyuugamesSource()
    source.sweep_step(ctx)
    url = "https://www.ryuugames.com/wp-content/uploads/x.jpg"
    ctx.catalog.conn.execute(
        "UPDATE ryuu_posts SET featured_cover_url = ?, featured_checked = 1", (url,)
    )
    ctx.catalog.conn.commit()
    source.sweep_step(ctx)
    assert {
        row[0] for row in rows(ctx.catalog, "SELECT featured_cover_url FROM ryuu_posts")
    } == {url}


def test_untrusted_info_and_nested_download_sections_are_excluded():
    row = parse_post(
        {
            "id": 1,
            "title": {"rendered": "Game"},
            "content": {
                "rendered": "<h4>INFO</h4><p>Title: Alias Name, Password: secret</p>"
                "<p>Original title: https://invalid.example/file</p>"
                "<p>Developer: Studio</p><p>Language: English</p>"
                "<h4>DESCRIPTION</h4><p>A story.</p><p>https://invalid.example/archive</p>"
                "<h3><strong>LINK DOWNLOAD</strong></h3><p>RJ01234567</p>"
            },
        }
    )
    assert row["aliases"] == [] and row["original_title"] is None
    assert row["developer"] == "Studio" and row["description"] == "A story."
    assert row["rj_codes"] == []
    assert "secret" not in str(row) and "invalid.example" not in str(row)


def test_shared_featured_media_is_assigned_only_to_its_owner(tmp_path):
    transport = FakeTransport()
    transport.route("/wp-json/wp/v2/media", json_response([_media(2, 11)]))
    ctx, _ = make_context(tmp_path, transport)
    _store_posts(ctx, [(1, 11, None), (2, 11, None)])
    assert RyuugamesSource().fill_featured_covers(ctx) == 1
    assert _covers(ctx)[1][1] is None and _covers(ctx)[2][1]


def test_screenshots_and_unrelated_domains_do_not_supply_cover_or_store_ids():
    post = parse_post(
        {
            "id": 7,
            "content": {
                "rendered": '<h4>DESCRIPTION</h4><p>Example</p><img src="https://www.ryuugames.com/wp-content/uploads/screenshot.jpg">'
                '<a href="https://notgetchu.com/soft.phtml?id=123">Link</a>'
                "<p>https://notvndb.org/v123</p><p>https://otherstore.steampowered.com/app/321/</p>"
            },
        }
    )
    assert post["cover_url"] is None
    assert not (post["getchu_ids"] or post["vndb_ids"] or post["steam_ids"])


def test_a_reread_without_a_lead_image_preserves_the_previous_cover(tmp_path):
    ctx, _ = make_context(tmp_path, _transport())
    cover = "https://www.ryuugames.com/wp-content/uploads/old.jpg"
    _store_posts(ctx, [(1, 12, cover)])
    _store_posts(ctx, [(1, 13, None)])
    assert _covers(ctx)[1][0] == cover
    assert ctx.catalog.ryuu_featured_queue(10) == []
    replacement = cover.replace("old.jpg", "new.jpg")
    _store_posts(ctx, [(1, 14, replacement)])
    assert _covers(ctx)[1][0] == replacement
