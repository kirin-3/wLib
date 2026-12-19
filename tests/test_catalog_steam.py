# SPDX-License-Identifier: GPL-3.0-or-later
"""The builder's Steam source over real GetItems answers in `fixtures/steam/`."""

import copy
import json
import logging
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from catalog_fakes import FakeTransport, json_response, make_context, rows
from catalog_server import __main__ as cli
from catalog_server import net
from catalog_server.config import STEAM_KEY_ENV, SiteLimits, steam_key_from_env
from catalog_server.net import Pacer, Request, Response
from catalog_server.notify import build_report
from catalog_server.runner import background_step, fresh_step, run
from catalog_server.sources import STEPS, get_sources
from catalog_server.sources.base import YIELD_PUBLISH, Yield
from catalog_server.sources.steam import (
    GET_APP_LIST_URL,
    GET_ITEMS_URL,
    GET_TAG_LIST_URL,
    SteamSource,
    first_batch,
    items_url,
    named_app_ids,
    parse_item,
)
from catalog_server.store import SOURCE_TABLES
from core.catalog_format import SOURCES

STEAM = Path(__file__).parent / "fixtures" / "steam"
KEY = "0123456789abcdef0123456789ABCDEF"


def _item(name: str) -> dict:
    data = json.loads((STEAM / f"{name}.json").read_text(encoding="utf-8"))
    return data["response"]["store_items"][0]


ADULT = _item("getitems_339800_adult")
MAINSTREAM = _item("getitems_1145360_mainstream")
DELISTED = _item("getitems_105400_delisted")
NON_GAME = _item("getitems_365670_nongame")
# A mainstream game whose only descriptor is 5 (General Mature Content).
MATURE = copy.deepcopy(MAINSTREAM)
MATURE.update(id=4000001, appid=4000001, name="Mature Game", content_descriptorids=[5])


def _items(*items: dict) -> dict[str, dict]:
    return {str(item["id"]): item for item in items}


def _asked_ids(url: str) -> list[int]:
    query = json.loads(parse_qs(urlsplit(url).query)["input_json"][0])
    return [entry["appid"] for entry in query["ids"]]


def _data_request(url: str) -> dict:
    return json.loads(parse_qs(urlsplit(url).query)["input_json"][0])["data_request"]


def _steam_transport(items: dict[str, dict], app_pages=None) -> FakeTransport:
    """GetItems answers from `items` (unknown apps as Steam answers them);
    GetAppList answers `app_pages` in order."""
    transport = FakeTransport()
    pages = list(app_pages or [])

    def get_items(request: Request):
        found = [
            items.get(
                str(app_id),
                {"id": app_id, "success": 15, "visible": False, "appid": 0},
            )
            for app_id in _asked_ids(request.url)
        ]
        return json_response({"response": {"store_items": found}})

    def app_list(request: Request):
        apps, more = pages.pop(0) if pages else ([], False)
        body: dict = {"apps": [{"appid": app_id} for app_id in apps]}
        if more:
            body["have_more_results"] = True
            body["last_appid"] = apps[-1]
        return json_response({"response": body})

    transport.route(GET_ITEMS_URL, get_items)
    transport.route(GET_APP_LIST_URL, app_list)
    transport.route(
        GET_TAG_LIST_URL,
        Response(200, (STEAM / "taglist.json").read_bytes(), {}),
    )
    return transport


def _name_in_ryuugames(ctx, *app_ids: int) -> None:
    ctx.catalog.upsert(
        "ryuu_posts",
        "post_id",
        [
            {
                "post_id": 10,
                "title": "Post",
                "raw_title": "Post",
                "steam_ids": [str(app_id) for app_id in app_ids],
                "url": "https://www.ryuugames.com/?p=10",
            }
        ],
        "2026-01-01T00:00:00Z",
    )


def _sweep(source, ctx) -> None:
    while not background_step(source, ctx):
        pass


def _app_ids(ctx) -> set[int]:
    return {
        row[0]
        for row in rows(
            ctx.catalog, "SELECT app_id FROM steam_apps WHERE removed_at IS NULL"
        )
    }


def test_the_step_and_source_are_registered():
    assert STEPS.index("steam") == STEPS.index("vndb") + 1
    assert "steam" in SOURCES and "steam" in SOURCE_TABLES
    assert isinstance(get_sources()["steam"], SteamSource)


def test_parse_item_gives_the_row():
    row = parse_item(ADULT)
    assert row is not None
    assert row["app_id"] == 339800 and row["title"] == "HuniePop"
    assert row["developers"] == ["HuniePot"] and row["publishers"] == ["HuniePot"]
    assert row["released_at"] == "2015-01-19"
    assert row["cover_url"] == (
        "https://shared.fastly.steamstatic.com/store_item_assets/"
        + "steam/apps/339800/library_600x900.jpg?t=1736461926"
    )
    assert str(row["header_url"]).endswith("/339800/header.jpg?t=1736461926")
    assert row["rating"] == 96.0 and row["review_count"] == 23975
    assert row["descriptor_ids"] == [1, 3, 5, 4]
    assert row["tag_ids"][:2] == [6650, 12095]
    assert row["url"] == "https://store.steampowered.com/app/339800/"
    assert parse_item(DELISTED) is None and parse_item(NON_GAME) is None


def test_adult_kept_mature_dropped_named_kept(tmp_path):
    transport = _steam_transport(
        _items(ADULT, MAINSTREAM, MATURE, DELISTED, NON_GAME),
        [([339800, 1145360, 4000001, 105400, 365670], False)],
    )
    ctx, _ = make_context(tmp_path, transport)
    _name_in_ryuugames(ctx, 1145360)
    _sweep(SteamSource(KEY), ctx)
    assert _app_ids(ctx) == {339800, 1145360}


def test_without_a_key_only_named_apps_are_collected(tmp_path):
    transport = _steam_transport(_items(ADULT, MAINSTREAM))
    ctx, _ = make_context(tmp_path, transport)
    _name_in_ryuugames(ctx, 1145360)
    source = SteamSource(None)
    fresh_step(source, ctx)
    assert _app_ids(ctx) == {1145360}
    _sweep(source, ctx)
    assert _app_ids(ctx) == {1145360}
    assert not any(GET_APP_LIST_URL in request.url for request in transport.requests)


def test_named_apps_come_from_every_stating_source(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    _name_in_ryuugames(ctx, 1)
    ctx.catalog.upsert(
        "vndb_releases",
        "release_id",
        [{"release_id": "r1", "title": "R", "steam_ids": ["2"], "url": "u"}],
        "2026-01-01T00:00:00Z",
    )
    ctx.catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": 5, "title": "T", "url": "u"}],
        "2026-01-01T00:00:00Z",
    )
    _ = ctx.catalog.upsert_f95_details(
        5,
        1,
        "2026-01-01T00:00:00Z",
        {"status": "ok", "external_ids": {"steam": [{"id": "3", "url": "u"}]}},
    )
    assert named_app_ids(ctx.catalog) == {1, 2, 3}


def test_a_named_app_is_read_once_in_the_fresh_lane(tmp_path):
    transport = _steam_transport(_items(MAINSTREAM))
    ctx, _ = make_context(tmp_path, transport)
    _name_in_ryuugames(ctx, 1145360, 105400)
    source = SteamSource(None)
    fresh_step(source, ctx)
    fresh_step(source, ctx)
    reads = [
        r
        for r in transport.requests
        if GET_ITEMS_URL in r.url and "include_basic_info" in _data_request(r.url)
    ]
    # The delisted app gave nothing, and is not asked again each hour.
    assert len(reads) == 1 and _asked_ids(reads[0].url) == [105400, 1145360]
    # One second-pass read for the kept app only.
    extras = [
        r
        for r in transport.requests
        if GET_ITEMS_URL in r.url and "include_basic_info" not in _data_request(r.url)
    ]
    assert len(extras) == 1 and _asked_ids(extras[0].url) == [1145360]


def test_fresh_lane_reads_apps_changed_since_the_last_check(tmp_path):
    transport = _steam_transport(
        _items(ADULT, MAINSTREAM), [([1145360], False), ([339800], False)]
    )
    ctx, _ = make_context(tmp_path, transport)
    source = SteamSource(KEY)
    fresh_step(source, ctx)  # before the first sweep: nothing to compare with
    assert not transport.requests
    _sweep(source, ctx)
    since = ctx.state.get("steam", "modified_since")
    assert isinstance(since, int)
    fresh_step(source, ctx)
    lists = [r.url for r in transport.requests if GET_APP_LIST_URL in r.url]
    assert parse_qs(urlsplit(lists[-1]).query)["if_modified_since"] == [str(since)]
    assert _app_ids(ctx) == {339800}


@pytest.mark.parametrize("interruption", ["budget", "yield"])
@pytest.mark.parametrize("page_size", [1, 201])
def test_fresh_lane_resumes_after_interruption(tmp_path, interruption, page_size):
    first_page = list(range(1000, 1000 + page_size))
    final_page = [2000]
    items = [{**ADULT, "id": app_id} for app_id in first_page + final_page]
    transport = _steam_transport(_items(*items))

    def app_list(request):
        cursor = int(parse_qs(urlsplit(request.url).query).get("last_appid", ["0"])[0])
        apps = first_page if cursor == 0 else final_page
        assert cursor in (0, first_page[-1])
        return json_response(
            {
                "response": {
                    "apps": [{"appid": app_id} for app_id in apps],
                    "have_more_results": cursor == 0,
                    "last_appid": apps[-1],
                }
            }
        )

    transport.routes.insert(0, (lambda r: GET_APP_LIST_URL in r.url, app_list))
    ctx, clock = make_context(tmp_path, transport)
    since = int(clock.now) - 86400
    started = int(clock.now)
    ctx.state.put("steam", "modified_since", since)
    if interruption == "budget":
        ctx.pacer = Pacer(
            ctx.state,
            transport,
            clock=clock,
            sleep=clock.sleep,
            limits={"steam": SiteLimits(min_delay=0, budget=2, window=3600)},
        )
        error = net.BudgetExhausted
    else:

        def yield_at_checkpoint():
            raise Yield(YIELD_PUBLISH)

        ctx.on_checkpoint = yield_at_checkpoint
        error = Yield
    with pytest.raises(error):
        fresh_step(SteamSource(KEY), ctx)
    assert ctx.state.get("steam", "modified_since") == since
    sent = len(transport.requests)
    # Reopen the stores and recreate the source/context, like a daemon restart.
    ctx.catalog.close()
    ctx.state.close()
    clock.sleep(3601)
    ctx, _ = make_context(tmp_path, transport, clock=clock)
    try:
        fresh_step(SteamSource(KEY), ctx)
        resumed = parse_qs(urlsplit(transport.requests[sent].url).query)
        # A partially stored page must be retried; a complete one must be skipped.
        cursor = first_page[-1] if page_size == 1 else 0
        assert resumed.get("last_appid", ["0"]) == [str(cursor)]
        assert resumed["if_modified_since"] == [str(since)]
        assert _app_ids(ctx) == set(first_page + final_page)
        assert ctx.state.get("steam", "modified_since") == started
        assert ctx.state.get("steam", "incremental_last_appid") is None
        assert ctx.state.get("steam", "incremental_started_at") is None
        sent = len(transport.requests)
        fresh_step(SteamSource(KEY), ctx)
        next_check = parse_qs(urlsplit(transport.requests[sent].url).query)
        assert "last_appid" not in next_check
        assert next_check["if_modified_since"] == [str(started)]
    finally:
        ctx.catalog.close()
        ctx.state.close()


def test_an_app_missing_from_two_sweeps_is_marked_removed(tmp_path):
    adult = copy.deepcopy(ADULT)
    items = _items(adult)
    transport = _steam_transport(items, [([339800], False)] * 2)
    ctx, clock = make_context(tmp_path, transport)
    source = SteamSource(KEY)
    _sweep(source, ctx)
    assert _app_ids(ctx) == {339800}
    # Steam drops descriptor 3; the app is not named.
    adult["content_descriptorids"] = [5]
    for _ in range(2):
        clock.sleep(8 * 24 * 3600)
        _sweep(source, ctx)
    assert _app_ids(ctx) == set()


def test_batches_stay_under_the_url_limit():
    ids = list(range(9_000_000, 9_000_450))
    batch = first_batch(ids)
    assert len(batch) == 200 and len(items_url(batch)) <= 7500


def test_a_bad_key_value_gives_an_error_without_the_value(monkeypatch):
    secret = "not-a-key-but-secret-text-123456"
    monkeypatch.setenv(STEAM_KEY_ENV, secret)
    with pytest.raises(ValueError) as error:
        _ = steam_key_from_env()
    assert secret not in str(error.value)
    monkeypatch.setenv(STEAM_KEY_ENV, f"  {KEY}\n")
    assert steam_key_from_env() == KEY
    monkeypatch.setenv(STEAM_KEY_ENV, "")
    assert steam_key_from_env() is None


def test_a_run_with_a_key_never_logs_or_reports_it(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    transport = _steam_transport(_items(ADULT))
    # GetAppList fails: its URL (with the key) is in the error.
    transport.routes.insert(
        0, (lambda r: GET_APP_LIST_URL in r.url, lambda r: json_response({}, 500))
    )
    ctx, clock = make_context(tmp_path, transport)
    result = run(
        ctx.catalog,
        ctx.state,
        ctx.pacer,
        {"steam": SteamSource(KEY)},
        ["steam"],
        storage=None,
        work_dir=str(tmp_path),
        now=clock.iso,
    )
    assert any(KEY in r.url for r in transport.requests)
    outcome = result.sources["steam"]
    assert outcome.status == "error" and "HTTP 500" in (outcome.detail or "")
    report = build_report(result, sources=frozenset(SOURCE_TABLES), skipped={})
    texts = [
        caplog.text,
        json.dumps(report),
        json.dumps(ctx.state.recent_runs()),
        repr(SteamSource(KEY)),
        "\n".join(
            str(row)
            for row in ctx.state.conn.execute("SELECT * FROM request_log").fetchall()
        ),
    ]
    for text in texts:
        assert KEY not in text


def test_a_network_error_never_shows_the_query(monkeypatch):
    def offline(*_args, **_kwargs):
        raise URLError("down")

    monkeypatch.setattr(net, "urlopen", offline)
    with pytest.raises(ConnectionError) as error:
        _ = net.urllib_transport(
            Request("GET", f"{GET_APP_LIST_URL}?key={KEY}&max_results=1")
        )
    assert KEY not in str(error.value) and GET_APP_LIST_URL in str(error.value)


def test_check_steam_key(monkeypatch, tmp_path, capsys, caplog):
    monkeypatch.setenv(STEAM_KEY_ENV, KEY)
    transport = FakeTransport()
    transport.route(
        GET_APP_LIST_URL,
        json_response(
            {"response": {"apps": [{"appid": 10}], "have_more_results": True}}
        ),
    )
    code = cli.main(
        ["--data-dir", str(tmp_path), "check-steam-key"], transport=transport
    )
    out = capsys.readouterr().out
    assert code == 0 and out.strip() == "Steam key works"
    assert parse_qs(urlsplit(transport.requests[0].url).query)["max_results"] == ["1"]

    refused = FakeTransport()
    refused.route(GET_APP_LIST_URL, json_response({}, 403))
    code = cli.main(["--data-dir", str(tmp_path), "check-steam-key"], transport=refused)
    assert code == 1 and "HTTP 403" in caplog.text
    assert KEY not in caplog.text + capsys.readouterr().out

    monkeypatch.delenv(STEAM_KEY_ENV)
    assert cli.main(["--data-dir", str(tmp_path), "check-steam-key"]) == 2


def test_the_sweep_stores_steam_tag_names(tmp_path):
    transport = _steam_transport({})
    ctx, _ = make_context(tmp_path, transport)
    _sweep(SteamSource(None), ctx)
    names = ctx.state.steam_tag_names()
    assert names["12095"] == "Sexual Content" and len(names) == 446
    assert sum(GET_TAG_LIST_URL in r.url for r in transport.requests) == 1


def test_newer_apps_with_hashed_asset_names_keep_their_cover():
    row = parse_item({**ADULT, "assets": NON_GAME["assets"]})
    assert row is not None
    assert str(row["cover_url"]).endswith(
        "/365670/e1aa69f72c34256032b974c9bcd8ce0536dbb5d9/library_capsule.jpg"
        + "?t=1794327213"
    )
    assert str(row["header_url"]).endswith(
        "/fbedd6412dcde3dc204536a601d7145576808888/header.jpg?t=1794327213"
    )


@pytest.mark.parametrize("url", [GET_ITEMS_URL, GET_APP_LIST_URL])
def test_a_refused_answer_pauses_steam_for_6_hours(tmp_path, url):
    transport = _steam_transport(_items(ADULT), [([339800], False)])
    transport.routes.insert(
        0, (lambda r, u=url: u in r.url, lambda r: Response(403, b"", {}))
    )
    ctx, clock = make_context(tmp_path, transport)
    _name_in_ryuugames(ctx, 339800)
    if url == GET_APP_LIST_URL:
        ctx.state.put("steam", "modified_since", 1)
        ctx.state.put("steam", "named_read", [339800])
    source = SteamSource(KEY)
    with pytest.raises(net.RateLimited):
        fresh_step(source, ctx)
    sent = len(transport.requests)
    with pytest.raises(net.RateLimited):
        fresh_step(source, ctx)
    assert len(transport.requests) == sent
    clock.sleep(6 * 3600 + 1)
    transport.routes.pop(0)
    fresh_step(source, ctx)
    assert len(transport.requests) > sent


# --- Store facts (enrich-store-provider-metadata) ---------------------------

ADULT_EXTRAS = _item("getitems_339800_extras")
MAINSTREAM_EXTRAS = _item("getitems_1145360_extras")


def _two_pass_transport(
    items: dict[str, dict], extras: dict[str, dict], app_pages=None
) -> FakeTransport:
    """First-pass answers from `items`, second-pass answers from `extras`."""
    transport = _steam_transport(items, app_pages)

    def get_extras(request: Request):
        found = [
            extras.get(str(app_id), {"id": app_id, "success": 15, "visible": False})
            for app_id in _asked_ids(request.url)
        ]
        return json_response({"response": {"store_items": found}})

    transport.routes.insert(
        0,
        (
            lambda r: (
                GET_ITEMS_URL in r.url
                and "include_basic_info" not in _data_request(r.url)
            ),
            get_extras,
        ),
    )
    return transport


def test_the_first_pass_keeps_review_scale_franchises_and_release():
    row = parse_item(ADULT)
    assert row is not None
    assert row["review_score"] == 9
    assert row["review_label"] == "Overwhelmingly Positive"
    assert row["franchises"] == ["HuniePop"]
    assert row["asset_revision"] == "1736461926"
    assert row["release_precision"] == "day"
    assert row["coming_soon"] == 0 and row["release_planned"] is None
    # Publisher and developer stay apart.
    assert row["publishers"] == ["HuniePot"] and row["developers"] == ["HuniePot"]
    # The inclusion inputs are unchanged.
    assert row["descriptor_ids"] == [1, 3, 5, 4]


@pytest.mark.parametrize(
    ("release", "expected"),
    [
        # A full planned date is shown and kept.
        (
            {
                "steam_release_date": 1982818800,
                "is_coming_soon": True,
                "coming_soon_display": "date_full",
            },
            {
                "released_at": "2032-10-31",
                "release_precision": "day",
                "release_planned": None,
            },
        ),
        # Month precision: no day is published.
        (
            {
                "steam_release_date": 1982818800,
                "is_coming_soon": True,
                "coming_soon_display": "date_month",
            },
            {
                "released_at": None,
                "release_precision": "month",
                "release_planned": "2032-10",
            },
        ),
        (
            {
                "steam_release_date": 1982818800,
                "is_coming_soon": True,
                "coming_soon_display": "date_quarter",
            },
            {
                "released_at": None,
                "release_precision": "quarter",
                "release_planned": "2032-Q4",
            },
        ),
        # A placeholder far in the future with a text display: no date at all.
        (
            {
                "steam_release_date": 4262658632,
                "is_coming_soon": True,
                "coming_soon_display": "text_comingsoon",
            },
            {
                "released_at": None,
                "release_precision": None,
                "coming_soon_text": "Coming soon",
            },
        ),
        # A store message without a date survives.
        (
            {"is_coming_soon": True, "custom_release_date_message": "When it's done"},
            {
                "released_at": None,
                "release_precision": None,
                "coming_soon_text": "When it's done",
            },
        ),
        (
            {"is_coming_soon": True},
            {"released_at": None, "coming_soon_text": "Coming soon"},
        ),
        # The original release and early access are their own facts.
        (
            {
                "steam_release_date": 1600353507,
                "original_steam_release_date": 1575997560,
            },
            {
                "released_at": "2020-09-17",
                "original_released_at": "2019-12-10",
                "early_access": 0,
            },
        ),
        (
            {"steam_release_date": 1742853611, "is_early_access": True},
            {"released_at": "2025-03-24", "early_access": 1},
        ),
    ],
)
def test_release_precision_and_coming_soon(release, expected):
    item = copy.deepcopy(ADULT)
    item["release"] = release
    row = parse_item(item)
    assert row is not None
    for key, value in expected.items():
        assert row[key] == value, key


def test_typed_language_roles_and_platforms():
    from catalog_server.sources.steam import parse_extras, parse_languages

    extras = parse_extras(MAINSTREAM_EXTRAS)
    assert extras is not None
    languages = {entry["language"]: entry for entry in extras["languages"]}
    assert languages["English"] == {
        "language": "English",
        "interface": True,
        "audio": True,
        "subtitles": True,
    }
    # French is listed for interface and subtitles only: never full audio.
    assert languages["French"]["audio"] is False
    assert languages["French"]["subtitles"] is True
    assert "Portuguese - Brazil" in languages
    assert extras["platforms"] == ["windows", "mac"]
    # A subtitle-only language and an unknown ELanguage number.
    assert parse_languages(
        [
            {
                "elanguage": 10,
                "supported": False,
                "full_audio": False,
                "subtitles": True,
            },
            {"elanguage": 999, "supported": True},
        ]
    ) == [
        {"language": "Japanese", "interface": False, "audio": False, "subtitles": True}
    ]


def test_artwork_roles_and_content_classes():
    from catalog_server.sources.steam import gallery_assets

    assets = gallery_assets(ADULT_EXTRAS)
    roles = [role for role, _url in assets]
    assert roles[:7] == [
        "header",
        "main_capsule",
        "small_capsule",
        "hero_capsule",
        "library_capsule",
        "library_capsule_2x",
        "library_hero",
    ]
    shots = [(role, url) for role, url in assets if role.startswith("screenshot")]
    # Steam's order across both classes, each class under its own role.
    assert [role for role, _url in shots][:5] == [
        "screenshot",
        "screenshot",
        "screenshot",
        "screenshot_mature",
        "screenshot",
    ]
    assert sum(role == "screenshot_mature" for role, _url in shots) == 4
    assert all(
        url.startswith(
            "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/339800/"
        )
        for _role, url in assets
    )


def test_the_second_pass_reads_only_kept_apps_in_full_batches(tmp_path):
    rejected = [
        {**MAINSTREAM, "id": app_id, "appid": app_id} for app_id in range(5000, 5450)
    ]
    kept = [{**ADULT, "id": app_id, "appid": app_id} for app_id in range(9000, 9250)]
    extras = [
        json.loads(json.dumps(ADULT_EXTRAS).replace("339800", str(app_id)))
        for app_id in range(9000, 9250)
    ]
    listed = [item["id"] for item in rejected + kept]
    transport = _two_pass_transport(
        _items(*rejected, *kept), _items(*extras), [(listed, False)]
    )
    ctx, _ = make_context(tmp_path, transport)
    _sweep(SteamSource(KEY), ctx)
    reads = [r for r in transport.requests if GET_ITEMS_URL in r.url]
    first = [r for r in reads if "include_basic_info" in _data_request(r.url)]
    second = [r for r in reads if "include_basic_info" not in _data_request(r.url)]
    # 700 listed apps: four first-pass batches; 250 kept apps: two second-pass
    # batches (200, then the rest at the end), never a rejected app.
    assert len(first) == 4
    assert [len(_asked_ids(r.url)) for r in second] == [200, 50]
    asked = {app_id for r in second for app_id in _asked_ids(r.url)}
    assert asked == set(range(9000, 9250))
    assert all(len(r.url) <= 7500 for r in reads)
    stored = rows(
        ctx.catalog,
        "SELECT languages, platforms, extras_checked_at FROM steam_apps WHERE app_id = 9000",
    )
    assert json.loads(stored[0][0])[0]["language"] == "English"
    assert json.loads(stored[0][1]) == ["windows", "mac", "linux"]
    assert stored[0][2] is not None
    revision, assets = ctx.state.provider_gallery("steam")["9000"]
    assert revision == "1736461926" and assets
    assert ctx.state.get("steam", "extras_queue") is None


def test_extra_requests_count_against_the_same_budget(tmp_path):
    kept = [{**ADULT, "id": app_id, "appid": app_id} for app_id in range(9000, 9003)]
    transport = _two_pass_transport(_items(*kept), {}, [([9000, 9001, 9002], False)])
    ctx, clock = make_context(tmp_path, transport)
    ctx.pacer = Pacer(
        ctx.state,
        transport,
        clock=clock,
        sleep=clock.sleep,
        limits={"steam": SiteLimits(min_delay=0, budget=3, window=3600)},
    )
    source = SteamSource(KEY)
    with pytest.raises(net.BudgetExhausted):
        _sweep(source, ctx)
    # Tag list, app list and the first pass used the budget; the kept apps
    # wait in the queue for the second pass.
    assert ctx.state.get("steam", "extras_queue") == [9000, 9001, 9002]
    assert len(transport.requests) == 3


def test_wider_requests_split_without_skipping_ids():
    from catalog_server.sources.steam import EXTRAS_REQUEST

    ids = list(range(9_000_000, 9_000_450))
    wide = {**EXTRAS_REQUEST, "include_basic_info": True, "include_reviews": True}
    seen: list[int] = []
    queue = ids
    while queue:
        batch = first_batch(queue, wide)
        assert batch and len(items_url(batch, wide)) <= 7500
        seen.extend(batch)
        queue = queue[len(batch) :]
    assert seen == ids
    # A tighter URL limit splits into more requests, still without gaps.
    from catalog_server.sources import steam

    old = steam.MAX_URL_CHARS
    try:
        steam.MAX_URL_CHARS = 2000
        assert len(first_batch(ids, wide)) < 200
    finally:
        steam.MAX_URL_CHARS = old


def test_an_older_snapshot_cover_still_comes_from_the_capsule():
    row = parse_item(ADULT)
    assert row is not None
    assert str(row["cover_url"]).endswith("library_600x900.jpg?t=1736461926")


def test_the_request_measurement_counts_every_returned_app():
    """The bench tool counts bytes of rejected apps too, per mode."""
    from catalog_server.tools.bench_steam_requests import measure

    adult = {**ADULT_EXTRAS, **ADULT}
    answers = {
        "first_pass": [ADULT, MAINSTREAM, NON_GAME],
        "first_pass_wider": [adult, MAINSTREAM_EXTRAS, NON_GAME],
        "second_pass": [ADULT_EXTRAS],
    }

    def fetch(url: str) -> bytes:
        request = _data_request(url)
        if "include_basic_info" not in request:
            items = answers["second_pass"]
        elif "include_screenshots" in request:
            items = answers["first_pass_wider"]
        else:
            items = answers["first_pass"]
        return json.dumps({"response": {"store_items": items}}).encode()

    report = measure(fetch, {"general": [1145360, 365670, 339800]})
    first = report["general/first_pass"]
    wider = report["general/first_pass_wider"]
    assert first["requests"] == wider["requests"] == 1
    assert first["items"] == 3 and first["adult"] == 1
    # The wider request costs bytes for the rejected apps as well.
    assert wider["bytes"] > first["bytes"]
    assert wider["url_chars"] > first["url_chars"]


def test_gallery_preserves_mature_class_and_rejects_another_app():
    from catalog_server.sources.steam import gallery_assets

    item = copy.deepcopy(ADULT_EXTRAS)
    shots = item["screenshots"]
    shared = shots["all_ages_screenshots"][0]
    shots["mature_content_screenshots"].append(shared)
    assert [
        (role, url)
        for role, url in gallery_assets(item)
        if url.endswith(shared["filename"])
    ][0][0] == "screenshot_mature"
    assert gallery_assets({**item, "id": 100}) == []


def test_partial_refresh_keeps_known_steam_facts(tmp_path):
    items = _items(ADULT)
    ctx, _ = make_context(tmp_path, _steam_transport(items, [([339800], False)]))
    source = SteamSource(KEY)
    source._read(ctx, [339800], set())
    query = "SELECT publishers, rating, review_count, asset_revision, released_at FROM steam_apps"
    before = rows(ctx.catalog, query)
    items["339800"] = {
        k: v
        for k, v in ADULT.items()
        if k not in {"basic_info", "reviews", "assets", "release"}
    }
    source._read(ctx, [339800], set())
    assert before and rows(ctx.catalog, query) == before
