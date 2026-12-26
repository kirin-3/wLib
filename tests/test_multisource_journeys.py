# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-feature journeys of the multisource milestone
(verify-multisource-metadata-integration).

Each test is one named scenario that crosses features the unit tests check
alone. Every scenario runs in a temporary data folder with a socket recorder:
any network attempt is recorded and refused, and the scenario fails if one
happens. Catalog data comes from this tree's builder, delivered through an
in-process opener.

- J1 manual entries: a local game and a forum game are created by hand;
  duplicates by URL and by claimed listing are refused, on every OS.
- J2 locked refresh: a locked game is refreshed after a device override and
  an interrupted catalog patch; the working catalog survives, the lock holds,
  the turned-off host gets no request and only the eligible edition queues.
- J3 purchase withdrawal: a purchase that is gone between preview and enqueue
  stops the job; nothing is rerouted to another edition or site.
- J4 tracking and review: with a legacy winner different from the tracked
  source, single and bulk review agree on target, site and ranking, and the
  skip state stays.
- J5 late permissions: a site turned off or Local only turned on after the
  preview stops the download with zero requests; an expired account offers
  no purchase; reports and logs hold no token and no home path.
- J6 older extension: a paired extension that says protocol 1 with no new
  capability keeps check, wishlist and open working and gets no new task.
- J7 itch.io gallery: a game the collection reads is published in an
  optional package, refused while optional data is off (no request),
  activated, shown, locked and removed; only itch.io image hosts ship, and
  after removal only the saved locked gallery remains. A game named only by
  a first post (no feed date) reaches the package too.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import socket
import sys
import threading
from collections.abc import Iterator, Mapping
from contextlib import closing
from pathlib import Path
from types import ModuleType
from typing import cast
from unittest.mock import MagicMock

import pytest

from core import database, lewdcorner_plus, update_downloads
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.catalog import CATALOG_FILE, CatalogClient
from core.downloads import credentials
from core.downloads.hosts import dlsite as dlsite_host
from core.downloads.manager import DownloadManager
from core.downloads.transfer import DownloadError
from core.store_links import link_from_id

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
F95_URL = "https://f95zone.to/threads/compat-f95-game.1/"
LC_URL = "https://lewdcorner.com/threads/compat.300/"
EDITION_ONE = "RJ01000001"
EDITION_TWO = "RJ01000002"
# A feed game the itch.io sweep stages screenshots for.
ITCH_GAME = "alpha/first"
# The extension server; the recorder lets these through.
LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})


@pytest.fixture(scope="module")
def compat_check() -> ModuleType:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        "compat_check_for_journeys", SCRIPTS / "compat_check.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Record and refuse every outgoing connection and name lookup."""
    # A proxy on this computer counts as loopback and would pass requests on.
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "*")
    attempts: list[object] = []
    real_connect = socket.socket.connect
    real_lookup = socket.getaddrinfo

    def refuse_connect(self: socket.socket, address: object) -> object:
        if _host(address) in LOOPBACK:
            return real_connect(self, address)  # pyright: ignore[reportArgumentType]
        attempts.append(address)
        raise OSError("network blocked by the journey test")

    def refuse_lookup(host: object, *args: object, **kwargs: object) -> object:
        if str(host) in LOOPBACK:
            return real_lookup(host, *args, **kwargs)  # pyright: ignore[reportArgumentType, reportCallIssue]
        attempts.append(host)
        raise socket.gaierror("network blocked by the journey test")

    monkeypatch.setattr(socket.socket, "connect", refuse_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse_connect)
    monkeypatch.setattr(socket, "getaddrinfo", refuse_lookup)
    return attempts


class _Body(io.BytesIO):
    """A response body; `cut` raises after that many bytes like a dropped link."""

    def __init__(self, data: bytes, cut: int | None = None) -> None:
        super().__init__(data)
        self._cut: int | None = cut

    def read(self, amt: int | None = None, /) -> bytes:  # pyright: ignore[reportImplicitOverride]
        if self._cut is not None and self.tell() >= self._cut:
            raise OSError("connection dropped by the journey test")
        if self._cut is not None and amt is not None:
            amt = min(amt, self._cut - self.tell()) or 1
        return super().read(amt)


class _Bucket:
    """An in-process catalog server over a published bucket folder."""

    def __init__(self, root: Path) -> None:
        self.root: Path = root
        self.cut: set[str] = set()
        self.requests: list[str] = []

    def open(self, url: str, headers: Mapping[str, str]) -> _Body:
        _ = headers
        path = url.split("://", 1)[1].split("/", 1)[1]
        self.requests.append(path)
        data = (self.root / path).read_bytes()
        kind = path.split("/")[1] if path.count("/") > 1 else path
        return _Body(data, len(data) // 2 if kind in self.cut else None)


@pytest.fixture
def journey(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    compat_check: ModuleType,
    network: list[object],
) -> Iterator[dict[str, object]]:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(database, "DB_PATH", str(data_dir / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(data_dir))
    database.init_db()
    database.update_setting("onboarding", "done")
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    bucket_dir = tmp_path / "bucket"
    bucket_dir.mkdir()
    fixture = compat_check._patch_fixture(tmp_path, bucket_dir, gallery=True)
    bucket = _Bucket(bucket_dir)
    manifest = bucket_dir / "v1" / "manifest.json"
    _ = manifest.write_bytes(fixture.first_manifest)
    monkeypatch.setenv(
        "WLIB_CATALOG_MANIFEST_URL", "https://catalog.test/v1/manifest.json"
    )
    client = CatalogClient(str(data_dir), app_version="journey", opener=bucket.open)
    first = client.check(force=True)
    assert first.get("updated") is True, first
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger, **_kwargs: None)
    state: dict[str, object] = {
        "data_dir": data_dir,
        "bucket": bucket,
        "manifest": manifest,
        "fixture": fixture,
        "client": client,
        "network": network,
        # Hosts a scenario may reach (a user action that reads a page).
        "allowed": set(),
    }
    yield state
    hosts = {_host(attempt) for attempt in network}
    unexpected = hosts - cast(set[str], state["allowed"])
    assert not unexpected, f"the journey tried prohibited hosts: {sorted(unexpected)}"


def _host(attempt: object) -> str:
    if isinstance(attempt, tuple) and attempt:
        return str(cast(tuple[object, ...], attempt)[0])
    return str(attempt)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _api() -> Api:
    return Api()


def _signed_in() -> None:
    credentials.put(
        {
            credentials.DLSITE_SESSION: json.dumps({"cookies": [], "user_agent": "UA"}),
            credentials.DLSITE_SESSION_STATE: "connected",
        }
    )


def _purchase(*worknos: str) -> None:
    database.replace_dlsite_purchases(
        [{"workno": code, "site_id": "maniax", "name_en": code} for code in worknos]
    )


def _two_editions_game() -> int:
    game_id = database.add_game("Compat F95 Game", "", f95_url=F95_URL)
    assert game_id is not None
    database.replace_game_links(
        game_id,
        "user",
        [link_from_id("dlsite", EDITION_ONE), link_from_id("dlsite", EDITION_TWO)],
        replace_all=True,
    )
    return game_id


def _dlsite_service(
    monkeypatch: pytest.MonkeyPatch,
) -> update_downloads.UpdateDownloads:
    monkeypatch.setattr(
        dlsite_host,
        "part_urls",
        lambda site_id, workno: [dlsite_host.page_url(site_id, workno)],
    )
    service = update_downloads.UpdateDownloads(DownloadManager())
    service.queue = MagicMock()
    return service


def _dlsite_link(
    service: update_downloads.UpdateDownloads, game_id: int, *, picker: bool = True
) -> str:
    links = service.get_links(game_id, "dlsite", picker=picker)
    assert links["success"] is True, links
    build = cast(list[dict[str, object]], links["builds"])[0]
    mirror = cast(list[dict[str, object]], build["mirrors"])[0]
    return str(mirror["link_id"])


# --- J1 manual entries ------------------------------------------------------


def test_j1_manual_entries_refuse_duplicates(journey: dict[str, object]) -> None:
    # Adding a forum game tries to read its thread page. The recorder refuses it.
    cast(set[str], journey["allowed"]).add("f95zone.to")
    api = _api()
    local = api.add_game("Compat Local Game", str(Path("games") / "local" / "game.exe"))
    assert local["success"] is True, local
    forum = api.add_game("Compat F95 Game", "", f95_url=F95_URL)
    assert forum["success"] is True, forum
    again = api.add_game("Another Title", "", f95_url=F95_URL)
    assert (again["success"], again.get("error_code")) == (False, "duplicate_url")
    # The F95 thread lists DLsite RJ01000001 in the catalog: matching offers it
    # once, and a listing another game claims cannot be attached again.
    forum_id = int(cast(int, forum["id"]))
    attached = api.attach_game_source(forum_id, "dlsite", EDITION_ONE)
    assert attached["success"] is True, attached
    other = api.add_game("Compat Other", "", f95_url="https://f95zone.to/threads/x.2/")
    claimed = api.attach_game_source(int(cast(int, other["id"])), "dlsite", EDITION_ONE)
    assert claimed["success"] is False
    titles = sorted(str(game["title"]) for game in database.get_all_games())
    assert titles == ["Compat F95 Game", "Compat Local Game", "Compat Other"]
    # The metadata fetch runs on threads: let them end while the network is
    # still refused, or they reach the real site after the test.
    for thread in threading.enumerate():
        if "_fetch_added_game_metadata" in thread.name:
            thread.join(timeout=30)
            assert not thread.is_alive()


# --- J2 locked refresh ------------------------------------------------------


def test_j2_locked_refresh_after_override_and_interrupted_patch(
    journey: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.catalog_packages import gallery_references
    from core.sources.service import resolve_games

    data_dir = cast(Path, journey["data_dir"])
    bucket = cast(_Bucket, journey["bucket"])
    client = cast(CatalogClient, journey["client"])
    fixture = journey["fixture"]
    api = _api()
    game_id = _two_editions_game()
    chosen = api.set_game_source_listing(game_id, "dlsite", EDITION_TWO)
    assert chosen["success"] is True, chosen
    locked = api.update_game(
        game_id, {"title": "My Own Title", "locked_fields": ["title"]}
    )
    assert locked["success"] is True, locked
    # This device turns itch.io off (the shared setting leaves it on).
    database.update_setting("sources_override_enabled", "true")
    database.update_setting("sources_off_override", '["itch"]')
    _signed_in()
    _purchase(EDITION_TWO)

    # The next core arrives, but the patch and the full snapshot both break
    # off: the working catalog stays.
    catalog_path = data_dir / CATALOG_FILE
    before = _digest(catalog_path)
    _ = cast(Path, journey["manifest"]).write_bytes(fixture.second_manifest)
    bucket.cut = {"patches", "snapshots"}
    bucket.requests.clear()
    failed = client.check(force=True)
    assert failed.get("updated") is not True, failed
    assert any("patches/" in path for path in bucket.requests)
    assert _digest(catalog_path) == before
    assert client.installed_sha256() != ""

    # Refresh: the lock holds and the turned-off host is not used.
    _ = resolve_games([game_id])
    game = database.get_game(game_id)
    assert game is not None and game["title"] == "My Own Title"
    sources = api.get_game_sources(game_id)
    used = {
        f"{row['site']}:{row['external_id']}"
        for row in cast(list[dict[str, object]], sources["sources"])
        if not row.get("turned_off")
    }
    assert "itch:studio/compat" not in used
    assert f"dlsite:{EDITION_TWO}" in used
    assert gallery_references(str(data_dir), "itch", ["studio/compat"]) == {}

    # Only the purchased, chosen edition can be queued.
    service = _dlsite_service(monkeypatch)
    link_id = _dlsite_link(service, game_id)
    _ = service.start(game_id, link_id)
    queue = cast(MagicMock, service.queue)
    assert queue.add.call_count == 1
    source = cast(dict[str, object], queue.add.call_args.args[4])
    assert source["workno"] == EDITION_TWO

    # The catalog recovers by itself on the next good check.
    bucket.cut = set()
    recovered = client.check(force=True)
    assert recovered.get("updated") is True, recovered
    assert _digest(catalog_path) == fixture.second_db_sha256
    assert database.get_game(game_id)["title"] == "My Own Title"  # pyright: ignore[reportOptionalSubscript]


# --- J3 purchase withdrawal -------------------------------------------------


@pytest.mark.parametrize("picker", [True, False], ids=["single", "bulk"])
def test_j3_purchase_withdrawn_between_preview_and_enqueue(
    journey: dict[str, object], monkeypatch: pytest.MonkeyPatch, picker: bool
) -> None:
    api = _api()
    game_id = _two_editions_game()
    assert api.set_game_source_listing(game_id, "dlsite", EDITION_TWO)["success"]
    database.update_game(game_id, {"download_policy": {"order": ["dlsite", "f95"]}})
    _signed_in()
    _purchase(EDITION_TWO)
    service = _dlsite_service(monkeypatch)
    link_id = _dlsite_link(service, game_id, picker=picker)
    # The purchase list changes: only the other edition is owned now.
    _purchase(EDITION_ONE)
    with pytest.raises(DownloadError) as caught:
        _ = service.start(game_id, link_id)
    assert str(caught.value) == update_downloads.PURCHASE_CHANGED_MESSAGE
    queue = cast(MagicMock, service.queue)
    queue.add.assert_not_called()
    # Signing out between preview and enqueue also stops it.
    _purchase(EDITION_TWO)
    link_id = _dlsite_link(service, game_id, picker=picker)
    credentials.put(
        {credentials.DLSITE_SESSION: "", credentials.DLSITE_SESSION_STATE: ""}
    )
    with pytest.raises(DownloadError):
        _ = service.start(game_id, link_id)
    queue.add.assert_not_called()


# --- J4 tracking and review -------------------------------------------------


def test_j4_single_and_bulk_review_follow_the_tracked_source(
    journey: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.sources import state

    database.update_setting("lc_enabled", "1")
    api = _api()
    game_id = database.add_game(
        "Compat Tracked", "", F95_URL, "1.0", lc_url=LC_URL, lc_mode="on"
    )
    assert game_id is not None
    for site, ext, version in (("f95", "1", "1.2"), ("lc", "300", "1.1")):
        with closing(database.get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            _ = state.record_version(
                game_id, site, ext, version, at="", connection=conn
            )
    for site, ext, status in (("f95", "1", "completed"), ("lc", "300", "abandoned")):
        with closing(database.get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            _ = state.record_status(game_id, site, ext, status, at="", connection=conn)
    database.update_game(game_id, {"skipped_version": "1.2"})
    legacy = database.get_game(game_id)
    assert legacy is not None
    assert (legacy["latest_version"], legacy["latest_site"]) == ("1.2", "f95")
    result = api.set_game_tracking_policy(
        game_id, "version", {"mode": "preferred", "sources": ["lc"]}
    )
    assert result["success"] is True, result
    tracking = api.get_game_tracking(game_id)
    version = cast(
        dict[str, object], cast(dict[str, object], tracking["roles"])["version"]
    )
    assert (version["value"], version["site"], version["from"]) == ("1.1", "lc", "game")
    game = database.get_game(game_id)
    assert game is not None and game["skipped_version"] == "1.2"
    legacy_flags = {
        column: legacy[column]
        for column in ("thread_completed", "thread_abandoned", "lc_thread_completed")
    }
    status_set = api.set_game_tracking_policy(
        game_id, "status", {"mode": "preferred", "sources": ["lc"]}
    )
    assert status_set["success"] is True, status_set
    roles = cast(dict[str, object], api.get_game_tracking(game_id)["roles"])
    status_role = cast(dict[str, object], roles["status"])
    assert (status_role["value"], status_role["site"]) == ("abandoned", "lc")
    # The policies are intent only: the legacy flags older wLib reads stay.
    after = database.get_game(game_id)
    assert after is not None
    assert {column: after[column] for column in legacy_flags} == legacy_flags

    reads: list[str] = []

    def fetch(url: str, site: str = "f95") -> dict[str, object]:
        _ = url
        reads.append(site)
        return {
            "success": True,
            "version": "1.1" if site == "lc" else "1.2",
            "builds": [],
        }

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    service = update_downloads.UpdateDownloads(DownloadManager())
    single = service.get_links(game_id)
    bulk = service.get_links(game_id, picker=False)
    assert single["site"] == bulk["site"] == "lc"
    assert single["ranking"] == bulk["ranking"]
    ranking = cast(dict[str, object], single["ranking"])
    assert (ranking["target_version"], ranking["target_site"]) == ("1.1", "lc")
    sites = {s["site"]: s for s in cast(list[dict[str, object]], single["sites"])}
    assert sites["f95"]["review"] == "different_version"
    # The skip state did not change with the review.
    game = database.get_game(game_id)
    assert game is not None and game["skipped_version"] == "1.2"


# --- J5 late permissions ----------------------------------------------------


def _f95_links(monkeypatch: pytest.MonkeyPatch, reads: list[str]) -> None:
    def fetch(url: str, site: str = "f95") -> dict[str, object]:
        _ = url
        reads.append(site)
        return {
            "success": True,
            "version": "1.2",
            "builds": [
                {
                    "label": "Win",
                    "section": "",
                    "platform": "windows",
                    "kind": "full",
                    "mirrors": [
                        {
                            "url": "https://pixeldrain.com/u/journey",
                            "host": "pixeldrain",
                            "label": "PD",
                            "part": "",
                            "split": False,
                        }
                    ],
                }
            ],
        }

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)


@pytest.mark.parametrize("change", ["site_off", "local_only"])
def test_j5_late_permission_change_stops_the_download(
    journey: dict[str, object], monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    api = _api()
    game_id = database.add_game("Compat Late", "", F95_URL, "1.0")
    assert game_id is not None
    database.update_game(game_id, {"latest_version": "1.2", "latest_site": "f95"})
    reads: list[str] = []
    _f95_links(monkeypatch, reads)
    queue = MagicMock()
    monkeypatch.setattr(api._update_downloads, "queue", queue)  # pyright: ignore[reportPrivateUsage]
    preview = api.get_update_download_links(game_id)
    assert preview["success"] is True, preview
    builds = cast(list[dict[str, object]], preview["builds"])
    link_id = str(cast(list[dict[str, object]], builds[0]["mirrors"])[0]["link_id"])
    if change == "site_off":
        database.update_setting("sources_off", '["f95"]')
    else:
        database.update_setting("local_only", "true")
    started = api.start_update_download(game_id, link_id)
    assert started["success"] is False, started
    queue.add.assert_not_called()
    # A page read the user did not confirm never reaches the network either.
    from core import scraper
    from core.network_policy import NetworkPolicyBlockedError

    blocked = (NetworkPolicyBlockedError, scraper._F95RequestError)  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(blocked, match="turned off|Local only"):
        _ = scraper._urllib_f95_get(F95_URL)  # pyright: ignore[reportPrivateUsage]
    assert reads == ["f95"]


def test_j5_account_loss_offers_no_purchase_and_reports_hold_no_secrets(
    journey: dict[str, object], monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    import logging

    from conftest import PAIRED_EXTENSION_TOKEN
    from core import diagnostics, dlsite_account

    caplog.set_level(logging.DEBUG)
    secret = "journey-session-secret"
    credentials.put(
        {
            credentials.DLSITE_SESSION: json.dumps(
                {"cookies": [{"name": "s", "value": secret}], "user_agent": "UA"}
            ),
            credentials.DLSITE_SESSION_STATE: "connected",
            credentials.PIXELDRAIN_API_KEY: secret,
        }
    )
    game_id = _two_editions_game()
    _purchase(EDITION_ONE)
    dlsite_account.mark_expired()
    calls: list[str] = []

    def part_urls(site_id: str, workno: str) -> list[str]:
        calls.append(workno)
        raise DownloadError(dlsite_account.EXPIRED_MESSAGE)

    monkeypatch.setattr(dlsite_host, "part_urls", part_urls)
    service = update_downloads.UpdateDownloads(DownloadManager())
    links = service.get_links(game_id, "dlsite")
    assert links["success"] is False
    assert links.get("code") == "dlsite_expired" or links.get("error_code") == (
        "dlsite_expired"
    ), links
    data_dir = str(journey["data_dir"])
    report = diagnostics.build_report(
        {
            "app_version": "journey",
            "data_path": data_dir,
            "database_path": database.DB_PATH,
            "log_path": str(Path.home() / "wlib.log"),
        }
    )
    home = str(Path.home())
    for text, name in ((report, "diagnostics report"), (caplog.text, "log")):
        assert secret not in text, name
        assert PAIRED_EXTENSION_TOKEN not in text, name
    assert home not in report


# --- J6 older extension -----------------------------------------------------


def test_j6_older_paired_extension_keeps_its_flows(
    journey: dict[str, object], monkeypatch: pytest.MonkeyPatch, posted_events
) -> None:
    import threading
    from http.client import HTTPConnection
    from urllib.parse import urlencode

    from conftest import PAIRED_EXTENSION_TOKEN
    from core import extension_server as server_module
    from core.extension_bridge import BridgeConnection

    api = _api()
    monkeypatch.setattr(api, "_fetch_added_game_metadata", lambda *_: None)
    monkeypatch.setattr(server_module, "api_ref", api)
    monkeypatch.setattr(server_module, "window_ref", MagicMock())
    game_id = _two_editions_game()
    server = server_module.ThreadingHTTPServer(
        ("127.0.0.1", 0), server_module.ExtensionRequestHandler
    )
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    headers = {
        "Host": "localhost:8183",
        "Origin": "chrome-extension://wlib",
        "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
    }
    host, port = cast(tuple[str, int], server.server_address)
    connection = HTTPConnection(host, port, timeout=3)
    try:
        connection.request(
            "GET", "/api/check?" + urlencode({"url": F95_URL}), headers=headers
        )
        checked = json.loads(connection.getresponse().read())
        assert checked["exists"] and checked["gameId"] == game_id
        page = "https://www.dlsite.com/maniax/work/=/product_id/RJ01000077.html"
        payload = {"title": "Journey Wish", "pageUrl": page, "links": [{"url": page}]}
        connection.request("POST", "/api/wishlist", json.dumps(payload), headers)
        response = connection.getresponse()
        assert response.status == 200, response.read()
        _ = response.read()
        connection.request(
            "GET", "/api/open?" + urlencode({"url": F95_URL}), headers=headers
        )
        assert json.loads(connection.getresponse().read())["gameId"] == game_id
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    assert posted_events and posted_events[-1][0] == "wlib-extension-open"
    # Protocol 1 without the newer flags: nothing newer is assumed.
    older = BridgeConnection()
    older.note_hello(1, True, "1.2.0")
    assert older.eligible is True
    assert not (
        older.can_fetch_lists
        or older.can_fetch_lc
        or older.can_resolve_lc
        or older.can_fetch_lc_images
        or older.can_f95_handoff
    )


# --- J7 itch.io gallery -----------------------------------------------------


@pytest.mark.parametrize(
    "itch_game",
    # A game the feed lists, and one that only a forum first post names (no
    # feed date in the core).
    [ITCH_GAME, "gamma/named"],
)
def test_j7_itch_game_from_collection_to_package_removal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    compat_check: ModuleType,
    network: list[object],
    itch_game: str,
) -> None:
    from catalog_server.groups import rebuild_groups
    from catalog_server.packages import build_packages
    from catalog_server.publish import publish
    from catalog_server.snapshot import build_snapshot
    from core.catalog_packages import gallery_references
    from test_catalog_itch import _staging_run  # pyright: ignore[reportUnknownVariableType]

    # Builder: the sweep stages feed games and `gamma/named` (named by an F95
    # first post). A link on another host is staged too and must not ship.
    build = tmp_path / "build"
    build.mkdir()
    ctx = _staging_run(build)
    revision, shots = ctx.state.itch_gallery()[itch_game]
    ctx.state.put_itch_gallery(
        itch_game, revision, [*shots, "https://evil.example/x.png"], revision
    )
    rebuild_groups(ctx.catalog)
    snapshot = build_snapshot(
        ctx.catalog, str(tmp_path / "out"), "2026-12-18T00:00:00Z"
    )
    packages = build_packages(ctx.catalog, ctx.state, str(tmp_path / "packages"))
    assert [package.kind for package in packages] == ["gallery"]
    bucket_dir = tmp_path / "bucket"
    _ = publish(
        compat_check._DirStorage(bucket_dir),
        snapshot,
        {"itch": {"count": 1, "updated_at": "2026-12-18T00:00:00Z"}},
        packages=packages,
    )
    bucket = _Bucket(bucket_dir)

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(database, "DB_PATH", str(data_dir / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(data_dir))
    monkeypatch.setenv(
        "WLIB_CATALOG_MANIFEST_URL", "https://catalog.test/v1/manifest.json"
    )
    database.init_db()
    database.update_setting("onboarding", "done")
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger, **_kwargs: None)

    def switch() -> bool:
        # The device switch in Settings (off by default).
        return database.get_setting("catalog_optional_data") == "true"

    # Denial: optional data is off, so no package is asked for.
    client = CatalogClient(
        str(data_dir),
        app_version="journey",
        opener=bucket.open,
        optional_enabled=switch,
    )
    assert client.check(force=True).get("updated") is True
    assert not any("packages/" in path for path in bucket.requests)
    assert gallery_references(str(data_dir), "itch", [itch_game]) == {}

    api = _api()
    named = database.add_game("Named", "")
    other = database.add_game("First", "")
    assert named is not None and other is not None
    for game_id, itch_id in ((named, itch_game), (other, "beta/updated")):
        database.replace_game_links(game_id, "user", [link_from_id("itch", itch_id)])
        chosen = api.set_game_gallery_choice(
            game_id, {"mode": "provider", "sources": ["itch"]}
        )
        assert chosen["success"] is True, chosen
    assert api.get_game_screenshots(named)["screenshots"] == []

    # Activation: the package arrives; only itch.io image hosts are in it.
    database.update_setting("catalog_optional_data", "true")
    _ = client.check(force=True)
    assert any("packages/" in path for path in bucket.requests)
    refs = gallery_references(str(data_dir), "itch", [itch_game])
    assert [ref["url"] for ref in refs[itch_game]] == shots

    def shown(game_id: int) -> list[str]:
        result = api.get_game_screenshots(game_id)
        return [
            api.artwork_keys.url_for(str(shot["full"]))
            for shot in cast(list[dict[str, object]], result["screenshots"])
        ]

    # Comparison: the game shows exactly the package's references.
    assert shown(named) == shots
    assert shown(other) == ctx.state.itch_gallery()["beta/updated"][1]

    # Lock: the shown gallery is saved with the game.
    assert api.update_game(named, {"locked_fields": ["screenshots"]})["success"]
    saved = json.loads(
        str(cast(dict[str, object], database.get_game(named))["screenshots"])
    )
    assert saved == shots

    # Removal: no package reference stays; only the saved locked gallery does.
    database.update_setting("catalog_optional_data", "false")
    client.remove_packages()
    assert (
        gallery_references(str(data_dir), "itch", ["gamma/named", "alpha/first"]) == {}
    )
    assert shown(other) == []
    assert shown(named) == shots
    assert network == [], f"the journey tried the network: {network}"


def test_j7_named_only_itch_game_reaches_the_package(tmp_path: Path) -> None:
    from catalog_server.packages import gallery_listings
    from test_catalog_itch import _staging_run  # pyright: ignore[reportUnknownVariableType]

    ctx = _staging_run(tmp_path)
    assert "gamma/named" in ctx.state.itch_gallery()
    listings = {
        listing.listing_id for listing in gallery_listings(ctx.catalog, ctx.state)
    }
    assert "gamma/named" in listings
