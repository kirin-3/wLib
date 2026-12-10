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
    reads = [r for r in transport.requests if GET_ITEMS_URL in r.url]
    # The delisted app gave nothing, and is not asked again each hour.
    assert len(reads) == 1 and _asked_ids(reads[0].url) == [105400, 1145360]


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
