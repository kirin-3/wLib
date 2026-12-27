# SPDX-License-Identifier: GPL-3.0-or-later
"""Game artwork (customize-game-artwork-and-tags): gallery choices, content
classes, duplicates, the controlled image path, the cover picker, and what
stays on the device."""

from __future__ import annotations

import io
import json
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request

import pytest

from core import artwork, database, game_lookup
from core.api import Api
from core.api_mixins import library
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.artwork import (
    CONTENT_ALL_AGES,
    CONTENT_MATURE,
    CONTENT_UNCLASSIFIED,
    ArtworkBlocked,
    ArtworkRef,
    asset_key,
    build_gallery,
    fetch_artwork,
    merge_images,
)
from core.gallery_choice import GalleryChoice, normalize_gallery_choice
from core.library_backup import (
    SECTION_METADATA,
    SUPPORTED_SECTIONS,
    build_library_backup,
)

F95_URL = "https://f95zone.to/threads/700/"
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08"
    + b"\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00"
    + b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)
STEAM = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/9/"


def _api() -> Api:
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    assert api.source_resolver.wait_idle()
    return api


@pytest.fixture
def gallery(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """An F95 game with a catalog gallery, a Steam listing and a VNDB listing."""
    database.init_db()
    game_id = database.add_game("Art", "", F95_URL, screenshots=["https://old/a.png"])
    assert game_id is not None
    state: dict[str, object] = {
        "game": game_id,
        "f95": ["https://preview.f95zone.to/2026/1/a.png"],
        "steam": [
            {"url": STEAM + "ss_1.1920x1080.jpg", "role": "screenshot"},
            {"url": STEAM + "ss_2.1920x1080.jpg", "role": "screenshot_mature"},
        ],
        "vndb": [
            {"url": "https://t.vndb.org/sf/01/1.jpg", "content": "safe"},
            {"url": "https://t.vndb.org/sf/02/2.jpg", "content": "unclassified"},
        ],
    }
    monkeypatch.setattr(
        game_lookup,
        "f95_thread_screenshots",
        lambda _thread: list(state["f95"]),  # pyright: ignore[reportArgumentType]
    )
    monkeypatch.setattr(game_lookup, "lc_thread_screenshots", lambda _thread: None)
    monkeypatch.setattr(
        library,
        "_store_gallery_ids",
        lambda _game: [("steam", "9"), ("vndb", "v9")],
    )

    def store_gallery(site, ids, roles):
        items = state.get(site) or []
        refs = [
            {**item, "provider": site, "listing_id": ids[0]}
            for item in items  # pyright: ignore[reportGeneralTypeIssues]
            if site == "vndb" or item.get("role") in roles
        ]
        return {ids[0]: refs} if refs else {}

    monkeypatch.setattr(game_lookup, "store_gallery", store_gallery)
    monkeypatch.setattr(game_lookup, "optional_gallery_available", lambda: True)
    return state


def _urls(api: Api, result: dict[str, object]) -> list[str]:
    return [
        api.artwork_keys.url_for(str(shot["full"]))
        for shot in result["screenshots"]  # pyright: ignore[reportGeneralTypeIssues]
    ]


# 1.2 / 1.3 Gallery choices, duplicates and classes


def test_duplicates_merge_into_the_fullest_copy_with_every_credit():
    images = merge_images(
        [
            ("f95", [{"url": "https://preview.f95zone.to/2026/1/a.png"}]),
            (
                "steam",
                [
                    {"url": STEAM + "ss_1.600x338.jpg", "content": CONTENT_ALL_AGES},
                    {"url": "https://other.example/x.png"},
                ],
            ),
            ("stored", [{"url": "https://attachments.f95zone.to/2026/1/a.png"}]),
            ("vndb", [{"url": STEAM + "ss_1.1920x1080.jpg"}]),
        ]
    )
    assert [image["url"] for image in images] == [
        "https://attachments.f95zone.to/2026/1/a.png",
        STEAM + "ss_1.1920x1080.jpg",
        "https://other.example/x.png",
    ]
    assert images[0]["credits"] == ["f95", "stored"]
    assert images[1]["credits"] == ["steam", "vndb"]
    # Unsure identities never merge.
    assert asset_key("https://a.example/1.png") != asset_key(
        "https://a.example/1.png?x"
    )


def test_auto_follows_the_built_in_order(gallery):
    api = _api()
    result = api.get_game_screenshots(int(str(gallery["game"])))
    assert _urls(api, result) == ["https://attachments.f95zone.to/2026/1/a.png"]
    assert result["gallery_choice"] == {"mode": "auto", "sources": []}
    # No catalog gallery: the stored list comes before the store galleries.
    gallery["f95"] = []
    result = api.get_game_screenshots(int(str(gallery["game"])))
    assert _urls(api, result) == ["https://old/a.png"]
    assert result["source"] == "library"


def test_combined_gallery_keeps_order_classes_and_credits(gallery):
    api = _api()
    game_id = int(str(gallery["game"]))
    res = api.set_game_gallery_choice(
        game_id, {"mode": "combine", "sources": ["steam", "f95", "vndb"]}
    )
    assert res["success"] is True and res["changed"] is True
    shots = res["screenshots"]
    assert [shot["source"] for shot in shots] == [
        "steam",
        "steam",
        "f95",
        "vndb",
        "vndb",
    ]
    assert [shot["content"] for shot in shots] == [
        CONTENT_ALL_AGES,
        CONTENT_MATURE,
        "",
        CONTENT_ALL_AGES,
        CONTENT_UNCLASSIFIED,
    ]
    # Store images load only through the local checked address.
    assert all(
        str(shot["thumb"]).startswith(artwork.ARTWORK_ADDRESS)
        for shot in shots
        if shot["source"] != "f95"
    )
    assert api.artwork_keys.url_for(str(shots[0]["thumb"])).endswith("ss_1.600x338.jpg")
    assert (
        api.artwork_keys.url_for(str(shots[3]["thumb"]))
        == "https://t.vndb.org/st/01/1.jpg"
    )
    # Undo puts the automatic choice back; a second Undo has expired.
    token = str(res["undo_token"])
    undone = api.undo_game_gallery_choice(token)
    assert undone["success"] is True and undone["gallery_choice_default"] is True
    assert database.get_game(game_id)["gallery_choice"] == "{}"  # pyright: ignore[reportOptionalSubscript]
    assert api.undo_game_gallery_choice(token)["error_code"] == "undo_expired"


def test_one_provider_without_its_package_keeps_core_and_personal_images(gallery):
    api = _api()
    game_id = int(str(gallery["game"]))
    assert api.update_game(
        game_id, {"user_screenshots": ["https://mine.example/p.png"]}
    )["success"]
    gallery["steam"] = []
    res = api.set_game_gallery_choice(
        game_id, {"mode": "provider", "sources": ["steam"]}
    )
    assert _urls(api, res) == [
        "https://mine.example/p.png",
        "https://attachments.f95zone.to/2026/1/a.png",
    ]
    assert res["screenshots"][0]["personal"] is True  # pyright: ignore[reportIndexIssue]


def test_invalid_gallery_choices_change_nothing(gallery):
    api = _api()
    game_id = int(str(gallery["game"]))
    for choice, code in (
        ("auto", "invalid_choice"),
        ({"mode": "all"}, "invalid_mode"),
        ({"mode": "combine", "sources": ["ryuugames"]}, "invalid_sources"),
        ({"mode": "combine", "sources": ["f95", "f95"]}, "duplicate_source"),
        ({"mode": "provider", "sources": ["f95", "lc"]}, "invalid_sources"),
        ({"mode": "combine", "sources": []}, "invalid_sources"),
    ):
        res = api.set_game_gallery_choice(game_id, choice)
        assert res["success"] is False and res["error_code"] == code
    assert database.get_game(game_id)["gallery_choice"] == ""  # pyright: ignore[reportOptionalSubscript]


# 1.4 Device-local content choices


def test_hidden_classes_never_get_an_address(gallery):
    api = _api()
    game_id = int(str(gallery["game"]))
    assert api.save_settings(
        {"artwork_show_mature": False, "artwork_show_unclassified": False}
    )["success"]
    settings = api.get_settings()
    assert settings["artwork_show_mature"] is False
    assert settings["artwork_show_unclassified"] is False
    result = api.set_game_gallery_choice(
        game_id, {"mode": "combine", "sources": ["steam", "vndb"]}
    )
    assert [shot["content"] for shot in result["screenshots"]] == [  # pyright: ignore[reportGeneralTypeIssues]
        CONTENT_ALL_AGES,
        CONTENT_ALL_AGES,
    ]
    assert result["hidden_count"] == 2
    keys = api.artwork_keys._refs.values()  # pyright: ignore[reportPrivateUsage]
    assert keys and not any("ss_2" in ref.url or "/02/2" in ref.url for ref in keys)


def _previews(result: dict[str, object]) -> dict[str, list[dict[str, str]]]:
    return {
        str(row["id"]): row["preview"]
        for row in result["gallery_sources"]  # pyright: ignore[reportGeneralTypeIssues]
    }


def test_each_source_row_previews_its_first_images(gallery):
    api = _api()
    game_id = int(str(gallery["game"]))
    gallery["steam"] = [
        {"url": STEAM + f"ss_{n}.1920x1080.jpg", "role": "screenshot"}
        for n in range(1, 7)
    ]
    result = api.get_game_screenshots(game_id)
    previews = _previews(result)
    # The F95 gallery shows; Steam is previewed though it does not show.
    assert [item["thumb"] for item in previews["f95"]] == [
        "https://preview.f95zone.to/2026/1/a.png"
    ]
    assert len(previews["steam"]) == library.GALLERY_PREVIEW_LIMIT
    steam = [api.artwork_keys.url_for(item["full"]) for item in previews["steam"]]
    assert steam == [STEAM + f"ss_{n}.1920x1080.jpg" for n in range(1, 5)]
    assert all(item["content"] == CONTENT_ALL_AGES for item in previews["steam"])
    assert [item["full"] for item in previews["stored"]] == ["https://old/a.png"]


def test_previews_follow_content_switches_and_site_switches(gallery):
    api = _api()
    game_id = int(str(gallery["game"]))
    assert api.save_settings(
        {"artwork_show_mature": False, "artwork_show_unclassified": False}
    )["success"]
    previews = _previews(api.get_game_screenshots(game_id))
    assert len(previews["steam"]) == 1 and len(previews["vndb"]) == 1
    keys = api.artwork_keys._refs.values()  # pyright: ignore[reportPrivateUsage]
    assert not any("ss_2" in ref.url or "/02/2" in ref.url for ref in keys)
    database.update_setting("sources_off", '["steam"]')
    previews = _previews(api.get_game_screenshots(game_id))
    assert previews.get("steam", []) == []


def test_a_saved_store_image_is_previewed_as_unclassified(gallery):
    del gallery
    saved = STEAM + "ss_9.1920x1080.jpg"  # Not in the gallery package.
    game_id = database.add_game(
        "Saved", "", "https://f95zone.to/threads/701/", screenshots=[saved]
    )
    assert game_id is not None
    api = _api()
    previews = _previews(api.get_game_screenshots(game_id))
    assert [item["content"] for item in previews["stored"]] == [CONTENT_UNCLASSIFIED]
    assert api.save_settings({"artwork_show_unclassified": False})["success"]
    assert _previews(api.get_game_screenshots(game_id))["stored"] == []


def test_lewdcorner_images_are_never_previewed(gallery):
    api = _api()
    lc_image = {"url": "https://lewdcorner.com/attachments/shot-png.123/"}
    filters = artwork.content_filter()
    # Each LC image is a fetch through the browser extension: no preview,
    # neither in the LC row nor when the saved list holds an LC address.
    assert api._gallery_preview("lc", [lc_image], {}, filters, set()) == []  # pyright: ignore[reportPrivateUsage]
    stored = [lc_image, {"url": "https://old/a.png"}]
    assert [
        item["full"]
        for item in api._gallery_preview("stored", stored, {}, filters, set())  # pyright: ignore[reportPrivateUsage]
    ] == ["https://old/a.png"]


def test_only_restricted_images_show_a_placeholder(gallery):
    api = _api()
    game_id = int(str(gallery["game"]))
    gallery["steam"] = [
        {"url": STEAM + "ss_2.1920x1080.jpg", "role": "screenshot_mature"}
    ]
    _ = api.set_game_gallery_choice(game_id, {"mode": "provider", "sources": ["steam"]})
    assert api.save_settings({"artwork_show_mature": False})["success"]
    result = api.get_game_screenshots(game_id)
    assert result["screenshots"] == [] and result["restricted"] is True


def test_a_locked_gallery_follows_the_switches_and_keeps_its_selection(gallery):
    api = _api()
    game_id = int(str(gallery["game"]))
    _ = api.set_game_gallery_choice(game_id, {"mode": "provider", "sources": ["steam"]})
    assert api.update_game(game_id, {"locked_fields": ["screenshots"]})["success"]
    saved = json.loads(str(database.get_game(game_id)["screenshots"]))  # pyright: ignore[reportOptionalSubscript]
    assert saved == [STEAM + "ss_1.1920x1080.jpg", STEAM + "ss_2.1920x1080.jpg"]
    assert api.save_settings({"artwork_show_mature": False})["success"]
    shown = _urls(api, api.get_game_screenshots(game_id))
    assert shown == [STEAM + "ss_1.1920x1080.jpg"]
    # Without the package the saved store images are unclassified, not all-ages.
    gallery["steam"] = []
    assert api.save_settings({"artwork_show_unclassified": False})["success"]
    assert api.get_game_screenshots(game_id)["screenshots"] == []
    # Undo of a switch shows the saved selection again.
    assert api.save_settings(
        {"artwork_show_mature": True, "artwork_show_unclassified": True}
    )["success"]
    assert len(api.get_game_screenshots(game_id)["screenshots"]) == 2  # pyright: ignore[reportArgumentType]
    assert json.loads(str(database.get_game(game_id)["screenshots"])) == saved  # pyright: ignore[reportOptionalSubscript]


# 1.2 The controlled image path, with request spies


class _Spy:
    def __init__(self, answers: dict[str, object]) -> None:
        self.answers: dict[str, object] = answers
        self.urls: list[str] = []

    def __call__(self, request: Request, _provider: str) -> object:
        self.urls.append(request.full_url)
        answer = self.answers.get(request.full_url)
        if isinstance(answer, Exception):
            raise answer
        response = io.BytesIO(answer if isinstance(answer, bytes) else PNG)
        response.geturl = lambda: request.full_url  # pyright: ignore[reportAttributeAccessIssue]
        return response


@pytest.fixture
def policy() -> None:
    database.init_db()
    from core.source_choices import forget_policy

    forget_policy()


def test_fetch_serves_an_allowed_image(policy):
    spy = _Spy({})
    ref = ArtworkRef(STEAM + "ss_1.jpg", "steam", CONTENT_ALL_AGES)
    data, content_type = fetch_artwork(ref, opener=spy)
    assert data == PNG and content_type == "image/png" and spy.urls == [ref.url]


@pytest.mark.parametrize(
    ("ref", "setup", "code"),
    [
        (
            ArtworkRef("https://evil.example/a.png", "steam", ""),
            {},
            "blocked_destination",
        ),
        (
            ArtworkRef(STEAM + "a.jpg", "steam", CONTENT_UNCLASSIFIED),
            {"artwork_show_unclassified": "false"},
            "content_hidden",
        ),
        (
            ArtworkRef(STEAM + "a.jpg", "steam", CONTENT_MATURE),
            {"artwork_show_mature": "false"},
            "content_hidden",
        ),
        (
            ArtworkRef(STEAM + "a.jpg", "steam", ""),
            {"local_only": "true"},
            "local_only",
        ),
        (
            ArtworkRef(STEAM + "a.jpg", "steam", ""),
            {"sources_off": '["steam"]'},
            "provider_disabled",
        ),
    ],
)
def test_blocked_images_send_no_request(policy, ref, setup, code):
    from core.source_choices import forget_policy

    for key, value in setup.items():
        database.update_setting(key, value)
    forget_policy()
    spy = _Spy({})
    with pytest.raises(ArtworkBlocked) as caught:
        _ = fetch_artwork(ref, opener=spy)
    assert caught.value.code == code
    assert spy.urls == []


def test_a_redirect_to_another_host_is_refused(policy):
    handler = artwork._CheckedRedirects("steam")  # pyright: ignore[reportPrivateUsage]
    request = Request(STEAM + "a.jpg")
    with pytest.raises(URLError):
        _ = handler.redirect_request(
            request, None, 302, "Found", {}, "https://evil.example/x.png"
        )
    allowed = handler.redirect_request(
        request, None, 302, "Found", {}, "https://cdn.akamai.steamstatic.com/b.jpg"
    )
    assert allowed is not None and allowed.full_url.endswith("/b.jpg")


def test_content_switch_is_rechecked_before_redirect(policy):
    handler = artwork._CheckedRedirects("steam", CONTENT_MATURE)  # pyright: ignore[reportPrivateUsage]
    database.update_setting("artwork_show_mature", "false")
    with pytest.raises(ArtworkBlocked) as caught:
        _ = handler.redirect_request(
            Request(STEAM + "a.jpg"), None, 302, "Found", {}, STEAM + "b.jpg"
        )
    assert caught.value.code == "content_hidden"


def test_a_final_address_on_another_host_is_suppressed(policy):
    ref = ArtworkRef(STEAM + "a.jpg", "steam", "")

    def opener(request: Request, _provider: str) -> object:
        response = io.BytesIO(PNG)
        response.geturl = lambda: "https://evil.example/x.png"  # pyright: ignore[reportAttributeAccessIssue]
        return response

    with pytest.raises(ArtworkBlocked):
        _ = fetch_artwork(ref, opener=opener)


def test_a_site_turned_off_during_the_request_suppresses_the_answer(policy):
    from core.source_choices import forget_policy

    ref = ArtworkRef(STEAM + "a.jpg", "steam", "")

    def opener(request: Request, _provider: str) -> object:
        database.update_setting("sources_off", '["steam"]')
        forget_policy()
        return io.BytesIO(PNG)

    with pytest.raises(ArtworkBlocked) as caught:
        _ = fetch_artwork(ref, opener=opener)
    assert caught.value.code == "provider_disabled"


def test_cached_copies_follow_a_later_switch(policy):
    from core.artwork import ArtworkCache, check_artwork_allowed

    ref = ArtworkRef(STEAM + "a.jpg", "steam", CONTENT_MATURE)
    cache = ArtworkCache()
    cache.put(ref.url, PNG, "image/png")
    check_artwork_allowed(ref)
    database.update_setting("artwork_show_mature", "false")
    with pytest.raises(ArtworkBlocked):
        check_artwork_allowed(ref)


def test_the_local_route_serves_only_handed_out_keys(policy, monkeypatch):
    from core import extension_server

    api = _api()
    key = api.artwork_keys.add(STEAM + "a.jpg", "steam", "")
    assert api.artwork_keys.get("0" * 32) is None
    assert api.artwork_keys.get("../wlib.db") is None
    calls: list[str] = []

    def fake_fetch(ref):
        calls.append(ref.url)
        return PNG, "image/png"

    monkeypatch.setattr(artwork, "fetch_artwork", fake_fetch)
    monkeypatch.setattr(extension_server, "api_ref", api)
    sent: list[tuple[str, object]] = []

    class Handler:
        wfile = io.BytesIO()

        def send_error(self, code: int) -> None:
            sent.append(("error", code))

        def send_response(self, code: int) -> None:
            sent.append(("status", code))

        def send_header(self, name: str, value: str) -> None:
            sent.append((name, value))

        def end_headers(self) -> None:
            pass

    handler = Handler()
    serve = extension_server.ExtensionRequestHandler._serve_artwork  # pyright: ignore[reportPrivateUsage]
    serve(handler, key)  # pyright: ignore[reportArgumentType]
    serve(handler, key)  # pyright: ignore[reportArgumentType]
    assert ("status", 200) in sent and ("Cache-Control", "no-store") in sent
    assert calls == [STEAM + "a.jpg"]  # the second answer came from memory
    # Changing the switch during a cache hit suppresses the response too.
    mature = api.artwork_keys.add(STEAM + "a.jpg", "steam", CONTENT_MATURE)
    cached = api.artwork_cache.get

    def change_policy(url: str):
        database.update_setting("artwork_show_mature", "false")
        return cached(url)

    monkeypatch.setattr(api.artwork_cache, "get", change_policy)
    sent.clear()
    serve(handler, mature)  # pyright: ignore[reportArgumentType]
    assert sent == [("error", 404)]
    database.update_setting("sources_off", '["steam"]')
    from core.source_choices import forget_policy

    forget_policy()
    sent.clear()
    serve(handler, key)  # pyright: ignore[reportArgumentType]
    assert sent == [("error", 404)]
    serve(handler, "f" * 32)  # pyright: ignore[reportArgumentType]
    assert calls == [STEAM + "a.jpg"]


# 1.1 / 1.3 The cover picker


@pytest.fixture
def covers(monkeypatch: pytest.MonkeyPatch, gallery) -> dict[str, object]:
    from core.sources import service
    from core.sources.base import SourceRef

    refs = [
        SourceRef("f95", "700", "own"),
        SourceRef("steam", "9", "own"),
        SourceRef("vndb", "v9", "own"),
    ]

    class Detail:
        sources = refs
        fallback = ()

    monkeypatch.setattr(
        "core.api_mixins.artwork.sources_for_games_detailed",
        lambda games: {int(str(games[0]["id"])): Detail()},
    )
    values = {
        "f95": {"cover_image_path": "https://attachments.f95zone.to/c.png"},
        "steam": {"cover_image_path": STEAM + "library_600x900.jpg"},
        "vndb": {"cover_image_path": "https://t.vndb.org/cv/01/1.jpg"},
    }
    monkeypatch.setattr(
        game_lookup,
        "catalog_listing_observations",
        lambda ids: (
            {
                ("vndb", "v9"): {
                    "cover": {"content": "sexual", "width": 256, "height": 400}
                }
            }
            if ("vndb", "v9") in ids
            else {}
        ),
    )
    monkeypatch.setattr(
        service, "effective_source_state", lambda game, active: (values, {})
    )
    gallery["steam"] = [
        {"url": STEAM + "header.jpg", "role": "header"},
        {"url": STEAM + "library_hero.jpg", "role": "library_hero"},
    ]
    return {"game": gallery["game"]}


def test_candidates_carry_source_role_size_and_class(covers):
    api = _api()
    game_id = int(str(covers["game"]))
    result = api.get_game_cover_candidates(game_id)
    assert result["success"] is True
    rows = {str(item["choice"]): item for item in result["candidates"]}  # pyright: ignore[reportGeneralTypeIssues]
    assert set(rows) == {
        "f95",
        "steam:9",
        "steam:9@header",
        "steam:9@library_hero",
        "vndb:v9",
    }
    assert rows["vndb:v9"]["content"] == CONTENT_MATURE
    assert (rows["vndb:v9"]["width"], rows["vndb:v9"]["height"]) == (256, 400)
    assert rows["steam:9@header"]["role_label"] == "Header"
    assert str(rows["steam:9@header"]["url"]).startswith(artwork.ARTWORK_ADDRESS)
    assert result["local_cover"] is False and result["locked"] is False
    # A hidden class is left out and counted.
    assert api.save_settings({"artwork_show_mature": False})["success"]
    hidden = api.get_game_cover_candidates(game_id)
    assert hidden["hidden_count"] == 1
    assert "vndb:v9" not in {item["choice"] for item in hidden["candidates"]}  # pyright: ignore[reportGeneralTypeIssues]


def test_a_cover_choice_names_an_asset_role():
    from core.metadata_preferences import choice_role, normalize_choice, split_choice

    assert (
        normalize_choice("cover_image_path", "steam:9@library_hero")
        == "steam:9@library_hero"
    )
    assert split_choice("steam:9@library_hero") == ("steam", "9")
    assert choice_role("steam:9@library_hero") == "library_hero"
    # Roles exist only for covers, store listings and known roles.
    assert normalize_choice("title", "steam:9@header") == ""
    assert normalize_choice("cover_image_path", "steam:9@banner") == ""
    assert normalize_choice("cover_image_path", "f95@header") == ""
    assert normalize_choice("cover_image_path", "steam@header") == ""
    # Backups and sync carry the role in the portable choice column.
    from core.metadata_preferences import normalize_field_choices

    stored = '{"cover_image_path": "steam:9@library_hero", "title": "steam:9@header"}'
    assert normalize_field_choices(stored) == {
        "cover_image_path": "steam:9@library_hero"
    }


def test_the_selector_uses_the_chosen_asset(gallery):
    from core.sources.base import SourceRef
    from core.sources.resolve import with_cover_asset

    game = {"metadata_field_choices": '{"cover_image_path": "steam:9@header"}'}
    gallery["steam"] = [{"url": STEAM + "header.jpg", "role": "header"}]
    values = {"steam": {"cover_image_path": STEAM + "capsule.jpg"}}
    sources = [SourceRef("steam", "9", "own")]
    assert with_cover_asset(game, sources, values)["steam"]["cover_image_path"] == (  # pyright: ignore[reportArgumentType]
        STEAM + "header.jpg"
    )
    # Without the package the listing gives its own cover.
    gallery["steam"] = []
    assert with_cover_asset(game, sources, values) is values  # pyright: ignore[reportArgumentType]


def test_a_local_cover_stays_in_front_and_its_removal_shows_the_choice(
    covers, tmp_path: Path
):
    api = _api()
    game_id = int(str(covers["game"]))
    api.library_sync.server_available = True
    picture = tmp_path / "local.png"
    picture.write_bytes(PNG)
    assert api.set_game_cover_file(game_id, str(picture))["success"]
    assert api.update_game(game_id, {"cover_image_path": STEAM + "header.jpg"})[
        "success"
    ]
    result = api.get_game_cover_candidates(game_id)
    assert result["local_cover"] is True and result["local_cover_missing"] is False
    # The local file is device-only: no backup names it.
    backup = json.dumps(build_library_backup({"sections": list(SUPPORTED_SECTIONS)}))
    assert "local.png" not in backup and str(tmp_path) not in backup
    assert "cover_local" not in backup and "127.0.0.1" not in backup
    # A missing file falls back to the remote cover.
    from core.game_covers import cover_file

    name = database.get_game(game_id)["cover_local"]  # pyright: ignore[reportOptionalSubscript]
    found = cover_file(name)
    assert found is not None
    found[0].unlink()
    missing = api.get_game_cover_candidates(game_id)
    assert missing["local_cover"] is False and missing["local_cover_missing"] is True
    assert api.clear_game_cover(game_id)["success"]
    cleared = api.get_game_cover_candidates(game_id)
    assert (
        cleared["local_cover"] is False and cleared["current"] == STEAM + "header.jpg"
    )


def test_a_hidden_vndb_cover_never_shows_from_the_list_or_cache(covers, monkeypatch):
    from core.field_evidence import FieldOrigin

    api = _api()
    game_id = int(str(covers["game"]))
    url = "https://t.vndb.org/cv/01/1.jpg"
    assert api.update_game(game_id, {"cover_image_path": url})["success"]
    _ = database.record_field_origins(
        game_id,
        {
            "cover_image_path": FieldOrigin(
                "cover_image_path", "vndb", "v9", "", "2026-12-01", "selected", url
            )
        },
    )

    def record() -> dict[str, object]:
        return next(g for g in api.get_games() if g["id"] == game_id)

    assert record()["cover_image_path"] == url
    assert api.save_settings({"artwork_show_mature": False})["success"]
    hidden = record()
    assert hidden["cover_image_path"] == "" and hidden["cover_restricted"] is True
    assert "cover_cache_url" not in hidden
    requests: list[str] = []
    monkeypatch.setattr(artwork, "fetch_artwork", lambda ref: requests.append(ref.url))
    monkeypatch.setattr(
        "core.scraper.f95_get_bytes", lambda url, *args: requests.append(url)
    )
    api.cover_cache._fill()  # pyright: ignore[reportPrivateUsage]
    assert url not in requests
    # The synced value stays; the next device with other switches shows it.
    assert database.get_game(game_id)["cover_image_path"] == url  # pyright: ignore[reportOptionalSubscript]


def test_browsing_a_locked_cover_changes_nothing(covers):
    api = _api()
    game_id = int(str(covers["game"]))
    assert api.update_game(game_id, {"locked_fields": ["cover_image_path"]})["success"]
    before = database.get_game(game_id)
    result = api.get_game_cover_candidates(game_id)
    assert result["locked"] is True
    assert database.get_game(game_id) == before
    refused = api.set_game_field_choice(game_id, "cover_image_path", "steam:9@header")
    assert refused["error_code"] == "field_locked"


# 1.5 Backup, sync and what stays local


def test_gallery_choice_round_trips_and_device_choices_stay_local(
    gallery, tmp_path: Path
):
    api = _api()
    game_id = int(str(gallery["game"]))
    _ = api.set_game_gallery_choice(
        game_id, {"mode": "combine", "sources": ["vndb", "f95"]}
    )
    assert api.save_settings({"artwork_show_mature": False})["success"]
    _ = api.get_game_screenshots(game_id)
    exported = api.export_library_backup(destination_path=str(tmp_path / "b.json"))
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    metadata = backup["games"][0]["metadata"]
    assert metadata["gallery_choice"] == {"mode": "combine", "sources": ["vndb", "f95"]}
    text = path.read_text(encoding="utf-8")
    # Session addresses, store URLs from the package and device switches stay here.
    assert artwork.ARTWORK_ADDRESS not in text and "artwork_show_mature" not in text
    assert "t.vndb.org" not in text

    # An older file without the key keeps the local choice.
    del metadata["gallery_choice"]
    path.write_text(json.dumps(backup), encoding="utf-8")
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    stored = database.get_game(game_id)["gallery_choice"]  # pyright: ignore[reportOptionalSubscript]
    assert normalize_gallery_choice(stored) == GalleryChoice("combine", ("vndb", "f95"))
    # An explicit reset travels.
    metadata["gallery_choice"] = {}
    path.write_text(json.dumps(backup), encoding="utf-8")
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert database.get_game(game_id)["gallery_choice"] == "{}"  # pyright: ignore[reportOptionalSubscript]


def test_gallery_choice_syncs_with_the_library(gallery):
    from core.database import SYNC_GAME_COLUMNS

    assert "gallery_choice" in SYNC_GAME_COLUMNS
    assert "artwork_show_mature" not in database.GENERAL_SETTINGS_KEYS
    assert "artwork_show_unclassified" not in database.GENERAL_SETTINGS_KEYS


def test_build_gallery_never_reads_device_switches(gallery):
    choice = GalleryChoice("combine", ("steam",))
    available = {"steam": [{"url": STEAM + "ss_2.jpg", "content": CONTENT_MATURE}]}
    database.update_setting("artwork_show_mature", "false")
    assert [image["url"] for image in build_gallery(choice, available)] == [
        STEAM + "ss_2.jpg"
    ]


def test_two_devices_share_the_choice_and_keep_their_own_switches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from tests.test_source_tags_storage import (
        _manager,  # pyright: ignore[reportPrivateUsage]
        _MemoryLocation,  # pyright: ignore[reportPrivateUsage]
    )

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "device-a.db"))
    database.init_db()
    location = _MemoryLocation()
    game_id = database.add_game("Synced art", "/games/a.exe", F95_URL)
    assert game_id is not None
    api = _api()
    result = api.set_game_gallery_choice(
        game_id, {"mode": "combine", "sources": ["steam", "f95"]}
    )
    cover = '{"cover_image_path":"steam:9@library_hero"}'
    _ = database.update_game(game_id, {"metadata_field_choices": cover})
    database.update_setting("artwork_show_mature", "false")
    assert _manager(location).run()["state"] == "idle"
    assert location.data is not None
    pushed = json.loads(location.data)
    metadata = pushed["games"][0]["metadata"]
    assert metadata["gallery_choice"] == {
        "mode": "combine",
        "sources": ["steam", "f95"],
    }
    assert "artwork_show_mature" not in json.dumps(pushed)

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "device-b.db"))
    database.init_db()
    database.update_setting("artwork_show_mature", "true")
    assert _manager(location).run()["state"] == "idle"
    game = database.get_all_games()[0]
    assert game["gallery_choice"] == {"mode": "combine", "sources": ["steam", "f95"]}
    assert game["metadata_field_choices"] == {
        "cover_image_path": "steam:9@library_hero"
    }
    # Undo on A must send an explicit reset to B.
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "device-a.db"))
    assert api.undo_game_gallery_choice(result["undo_token"])["success"]
    assert _manager(location).run()["state"] == "idle"
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "device-b.db"))
    assert _manager(location).run()["state"] == "idle"
    assert database.get_all_games()[0]["gallery_choice"] == {
        "mode": "auto",
        "sources": [],
    }
    # Device B keeps its own switch.
    assert database.get_setting("artwork_show_mature") == "true"


def test_locked_combined_gallery_round_trip_excludes_signed_images(policy):
    from core.library_backup import (
        build_library_backup,
        _normalized_fields,
        METADATA_FIELDS,
    )

    urls = [STEAM + f"shot{i}.jpg?t=1" for i in range(36)]
    signed = STEAM + "private.jpg?X-Amz-Signature=secret"
    gid = database.add_game("Combined", "", F95_URL, screenshots=[*urls, signed])
    assert gid is not None
    _ = database.update_game(
        gid, {"locked_fields": ["screenshots"], "cover_image_path": signed}
    )
    backup = build_library_backup()
    assert "secret" not in json.dumps(backup)
    metadata = json.loads(json.dumps(backup))["games"][0]["metadata"]
    fields = _normalized_fields(metadata, METADATA_FIELDS)
    assert json.loads(str(fields["screenshots"])) == urls


def test_unknown_store_ratings_are_not_all_ages(policy):
    for site in ("itch", "dlsite", "vndb"):
        assert (
            artwork.reference_content(site, {"content": "unexpected"})
            == CONTENT_UNCLASSIFIED
        )
    api = _api()
    assert api.save_settings({"artwork_show_unclassified": False})["success"]
    assert not api.save_settings({"artwork_show_unclassified": "bad"})["success"]
    assert api.get_settings()["artwork_show_unclassified"] is False


# The user's own files and links in the gallery (add-custom-screenshots)


def _own_items(result: dict[str, object]) -> list[object]:
    return [
        shot.get("item")
        for shot in result["screenshots"]  # pyright: ignore[reportGeneralTypeIssues]
    ]


def test_own_files_and_links_come_first_with_item_ids(gallery):
    from core.user_screenshots import add_images

    api = _api()
    api.library_sync.server_available = True
    game_id = int(str(gallery["game"]))
    link = "https://mine.example/p.png"
    database.update_game(game_id, {"user_screenshots": [link]})
    [item] = add_images(game_id, [("shot", PNG)]).added
    result = api.get_game_screenshots(game_id)
    assert _own_items(result) == [link, item, None]
    shots = result["screenshots"]
    assert isinstance(shots, list)
    assert shots[1]["full"] == (
        f"http://127.0.0.1:8183/user-screenshots/{game_id}/{item[5:]}"
    )
    assert [shot["personal"] for shot in shots] == [True, True, False]

    # A locked gallery, Local only, sites off and the content choices keep them.
    assert api.update_game(game_id, {"locked_fields": ["screenshots"]})["success"]
    assert _own_items(api.get_game_screenshots(game_id))[:2] == [link, item]
    database.update_setting("local_only", "true")
    assert item in _own_items(api.get_game_screenshots(game_id))
    database.update_setting("local_only", "false")
    database.update_setting(
        "sources_off", json.dumps(["f95", "lc", "steam", "vndb", "itch", "dlsite"])
    )
    assert _own_items(api.get_game_screenshots(game_id)) == [link, item]
    # Files need the server on port 8183, like local covers.
    api.library_sync.server_available = False
    assert _own_items(api.get_game_screenshots(game_id)) == [link]


def test_own_files_outlive_a_refresh_and_an_unlinked_thread(gallery):
    from core.user_screenshots import add_images

    api = _api()
    api.library_sync.server_available = True
    game_id = int(str(gallery["game"]))
    added = add_images(game_id, [(str(index), PNG) for index in range(3)]).added
    gallery["f95"] = ["https://preview.f95zone.to/2026/2/new.png"]
    assert _own_items(api.get_game_screenshots(game_id)) == [*added, None]
    gallery["f95"] = []
    assert api.update_game(game_id, {"f95_url": ""})["success"]
    assert _own_items(api.get_game_screenshots(game_id))[:3] == added


def test_a_game_without_a_thread_shows_its_own_files(gallery):
    from core.user_screenshots import add_images

    api = _api()
    api.library_sync.server_available = True
    bare = database.add_game("Bare", "")
    assert bare is not None
    assert api.get_game_screenshots(bare)["success"]
    added = add_images(bare, [("shot", PNG)]).added
    assert _own_items(api.get_game_screenshots(bare))[:1] == added
