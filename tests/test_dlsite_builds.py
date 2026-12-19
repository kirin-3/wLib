# SPDX-License-Identifier: GPL-3.0-or-later
"""The DLsite site of the build picker (design D4)."""

from __future__ import annotations

import json
from typing import cast

import pytest

from core import database, dlsite_account, update_downloads
from core.downloads import credentials
from core.downloads.hosts import dlsite as dlsite_host
from core.downloads.transfer import DownloadError
from core.store_links import parse_store_link

WORKNO = "RJ01609862"
LINK = f"https://www.dlsite.com/maniax/work/=/product_id/{WORKNO}.html"


@pytest.fixture(autouse=True)
def _db() -> None:
    database.init_db()


def _signed_in(state: str = "connected") -> None:
    credentials.put(
        {
            credentials.DLSITE_SESSION: json.dumps({"cookies": [], "user_agent": "UA"}),
            credentials.DLSITE_SESSION_STATE: state,
        }
    )


def _owned() -> None:
    database.replace_dlsite_purchases(
        [{"workno": WORKNO, "site_id": "maniax", "name_en": "Game", "content_count": 3}]
    )


_THREADS = iter(range(100, 10_000))


def _game(*, f95: bool = True, ignored: str = "[]") -> dict[str, object]:
    url = f"https://f95zone.to/threads/game.{next(_THREADS)}/" if f95 else ""
    game_id = database.add_game("Game", "", f95_url=url)
    link = parse_store_link(LINK)
    assert link is not None
    database.replace_game_links(game_id, "user", [link])
    if ignored != "[]":
        database.update_game(game_id, {"ignored_sources": ignored})
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = database.get_game_links(game_id)
    return game


def _sites(game: dict[str, object]) -> list[dict[str, object]]:
    return cast(
        list[dict[str, object]],
        update_downloads.download_sites(
            game, lc_enabled=False, lc_plus=False, states={}
        ),
    )


def test_owned_work_is_offered_without_a_version_and_never_older() -> None:
    _signed_in()
    _owned()
    game = {**_game(), "latest_site": "f95", "f95_latest_version": "1.0"}
    sites = _sites(game)
    assert [(s["site"], s["version"], s["older"]) for s in sites] == [
        ("f95", "1.0", False),
        ("dlsite", "", False),
    ]
    assert update_downloads.default_download_site(game, sites) == "f95"  # pyright: ignore[reportArgumentType]


def test_not_owned_no_session_or_turned_off_offers_no_dlsite() -> None:
    _owned()
    assert [s["site"] for s in _sites(_game())] == ["f95"], "no session"
    _signed_in()
    database.replace_dlsite_purchases([{"workno": "RJ00000001"}])
    assert [s["site"] for s in _sites(_game())] == ["f95"], "not owned"
    _owned()
    turned_off = _game(ignored=f'["dlsite:{WORKNO}"]')
    assert [s["site"] for s in _sites(turned_off)] == ["f95"], "own link turned off"
    database.update_setting("sources_off", '["dlsite"]')
    assert [s["site"] for s in _sites(_game())] == ["f95"], "site turned off"


def test_an_expired_session_is_still_offered_and_fails_with_the_sign_in_message(
    monkeypatch,
) -> None:
    _signed_in("expired")
    _owned()
    game = _game(f95=False)

    def expired(site_id: str, workno: str) -> list[str]:
        raise DownloadError(dlsite_account.EXPIRED_MESSAGE)

    monkeypatch.setattr(dlsite_host, "part_urls", expired)
    assert [s["site"] for s in _sites(game)] == ["dlsite"]
    read = update_downloads.read_site_builds(game, "dlsite")
    assert read["success"] is False
    assert read["error"] == dlsite_account.EXPIRED_MESSAGE
    assert read["code"] == "dlsite_expired"


@pytest.mark.parametrize(
    ("urls", "label"),
    [
        ([dlsite_host.page_url("maniax", WORKNO)], "DLsite"),
        (
            [
                f"https://www.dlsite.com/maniax/download/=/number/{n}/product_id/{WORKNO}.html"
                for n in (1, 2, 3)
            ],
            "DLsite (3 files)",
        ),
    ],
)
def test_one_build_for_one_file_and_split_works(
    monkeypatch, urls: list[str], label: str
) -> None:
    _signed_in()
    _owned()
    game = _game(f95=False)
    monkeypatch.setattr(dlsite_host, "part_urls", lambda site_id, workno: urls)
    read = update_downloads.read_site_builds(game, "dlsite")
    assert read["success"] is True and read["version"] == ""
    build = cast(dict[str, object], read["builds"][0])
    assert (build["label"], build["platform"], build["kind"]) == (
        "Your DLsite purchase",
        "windows",
        "full",
    )
    mirrors = cast(list[dict[str, object]], build["mirrors"])
    assert [(m["host"], m["label"], m["split"]) for m in mirrors] == [
        ("dlsite", label, False)
    ]
    assert mirrors[0]["url"] == dlsite_host.page_url("maniax", WORKNO)


def test_not_owned_answer_is_the_not_offered_message(monkeypatch) -> None:
    _signed_in()
    _owned()
    game = _game(f95=False)

    def refused(site_id: str, workno: str) -> list[str]:
        raise DownloadError(dlsite_host.NOT_OFFERED_MESSAGE)

    monkeypatch.setattr(dlsite_host, "part_urls", refused)
    read = update_downloads.read_site_builds(game, "dlsite")
    assert read["error"] == dlsite_host.NOT_OFFERED_MESSAGE


def test_queued_job_holds_no_url_or_cookie_and_relinks_without_a_thread(
    monkeypatch,
) -> None:
    from core.downloads.manager import DownloadManager
    from core.downloads.queue import DownloadQueue
    from core.downloads.workers import HostWorker

    _signed_in()
    _owned()
    game = _game(f95=False)
    monkeypatch.setattr(
        dlsite_host,
        "part_urls",
        lambda site_id, workno: [dlsite_host.page_url(site_id, workno)],
    )
    manager = DownloadManager()
    downloads = update_downloads.UpdateDownloads(manager)
    queue = DownloadQueue([HostWorker(manager, downloads.relink)], run_thread=False)
    downloads.queue = queue
    links = downloads.get_links(cast(int, game["id"]), "dlsite")
    assert links["success"] is True, links
    mirror = cast(
        list[dict[str, object]],
        cast(list[dict[str, object]], links["builds"])[0]["mirrors"],
    )[0]
    assert mirror["in_app"] is True
    added = downloads.start(cast(int, game["id"]), str(mirror["link_id"]))
    text = json.dumps(added.source)
    assert "http" not in text and "UA" not in text
    assert (added.source["workno"], added.source["site_id"], added.source["host"]) == (
        WORKNO,
        "maniax",
        "dlsite",
    )
    resolve = downloads.relink(added)
    result = resolve(lambda _stage: None, __import__("threading").Event())
    assert result["parts"] == [dlsite_host.page_url("maniax", WORKNO)]
    queue.close()


def test_a_catalog_group_partner_follows_the_game_sources_rule(monkeypatch) -> None:
    """Values, matching and downloads use one rule for group partners (design D7)."""
    from core import game_lookup
    from core.sources.legacy_state import thread_id

    _signed_in()
    _owned()
    game_id = database.add_game(
        "Game", "", f95_url=f"https://f95zone.to/threads/game.{next(_THREADS)}/"
    )
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = []
    f95_id = thread_id(game, "f95")

    def partners(identities: object) -> dict[tuple[str, str], list[tuple[str, str]]]:
        _ = identities
        return {("f95", f95_id): [("dlsite", WORKNO)]}

    monkeypatch.setattr(game_lookup, "catalog_group_partners", partners)
    assert [s["site"] for s in _sites(game)] == ["f95", "dlsite"]
    ignored = {**game, "ignored_sources": f'["dlsite:{WORKNO}"]'}
    assert [s["site"] for s in _sites(ignored)] == ["f95"], "group source ignored"
    database.update_setting("sources_off", '["dlsite"]')
    assert [s["site"] for s in _sites(game)] == ["f95"], "site turned off"


def test_library_marks_the_games_the_picker_offers_dlsite_for() -> None:
    """`get_games()` flags owned games so the library shows Set up and downloads."""
    from core.dlsite_import import owned_game_ids

    _owned()
    owned = cast(int, _game(f95=False)["id"])
    turned_off = cast(int, _game(ignored=f'["dlsite:{WORKNO}"]')["id"])
    assert owned_game_ids(database.get_all_games()) == set(), "no session"
    _signed_in()
    assert owned_game_ids(database.get_all_games()) == {owned}
    for game in database.get_all_games():
        offered = "dlsite" in [s["site"] for s in _sites(game)]
        assert offered is (game["id"] == owned), game["id"]
    assert turned_off != owned
    database.update_setting("sources_off", '["dlsite"]')
    assert owned_game_ids(database.get_all_games()) == set()


# --- configure-game-download-sources: exact purchase, fresh access ---------


def _picker(monkeypatch, urls: list[str] | None = None):
    from core.downloads.manager import DownloadManager
    from core.downloads.queue import DownloadQueue
    from core.downloads.workers import HostWorker

    parts = urls or [dlsite_host.page_url("maniax", WORKNO)]
    monkeypatch.setattr(dlsite_host, "part_urls", lambda site_id, workno: parts)
    manager = DownloadManager()
    downloads = update_downloads.UpdateDownloads(manager)
    queue = DownloadQueue([HostWorker(manager, downloads.relink)], run_thread=False)
    downloads.queue = queue
    return downloads, queue


def _dlsite_link(downloads, game_id: int) -> str:
    links = downloads.get_links(game_id, "dlsite")
    assert links["success"] is True, links
    build = cast(list[dict[str, object]], links["builds"])[0]
    return str(cast(list[dict[str, object]], build["mirrors"])[0]["link_id"])


def test_library_ownership_alone_offers_no_purchase() -> None:
    _signed_in()
    database.replace_dlsite_purchases([{"workno": "RJ00000001"}])
    game = _game()
    database.update_game(cast(int, game["id"]), {"ownership": "owned"})
    owned = database.get_game(cast(int, game["id"]))
    assert owned is not None
    owned["links"] = game["links"]
    assert [s["site"] for s in _sites(owned)] == ["f95"]


@pytest.mark.parametrize(
    ("lose", "message"),
    [
        (lambda: dlsite_account.forget_session(), dlsite_account.NOT_CONNECTED_MESSAGE),
        (lambda: dlsite_account.mark_expired(), dlsite_account.EXPIRED_MESSAGE),
        (
            lambda: database.replace_dlsite_purchases([{"workno": "RJ00000001"}]),
            update_downloads.PURCHASE_CHANGED_MESSAGE,
        ),
    ],
)
def test_access_is_checked_again_right_before_queueing(
    monkeypatch, lose, message
) -> None:
    _signed_in()
    _owned()
    game_id = cast(int, _game()["id"])
    downloads, queue = _picker(monkeypatch)
    link_id = _dlsite_link(downloads, game_id)
    lose()
    with pytest.raises(DownloadError) as caught:
        _ = downloads.start(game_id, link_id)
    assert str(caught.value) == message
    # Nothing is queued and no other edition or site is tried.
    assert queue.jobs() == []
    queue.close()


def test_files_no_longer_offered_stop_the_queueing(monkeypatch) -> None:
    _signed_in()
    _owned()
    game_id = cast(int, _game(f95=False)["id"])
    downloads, queue = _picker(monkeypatch)
    link_id = _dlsite_link(downloads, game_id)

    def refused(site_id: str, workno: str) -> list[str]:
        raise DownloadError(dlsite_host.NOT_OFFERED_MESSAGE)

    monkeypatch.setattr(dlsite_host, "part_urls", refused)
    with pytest.raises(DownloadError, match="did not offer"):
        _ = downloads.start(game_id, link_id)
    assert queue.jobs() == []
    queue.close()


def test_a_confirmed_multi_file_purchase_queues_one_job(monkeypatch) -> None:
    _signed_in()
    _owned()
    game_id = cast(int, _game(f95=False)["id"])
    urls = [
        f"https://www.dlsite.com/maniax/download/=/number/{n}/product_id/{WORKNO}.html"
        for n in (1, 2, 3)
    ]
    downloads, queue = _picker(monkeypatch, urls)
    job = downloads.start(game_id, _dlsite_link(downloads, game_id))
    assert [item.id for item in queue.jobs()] == [job.id]
    result = downloads.relink(job)(lambda _stage: None, __import__("threading").Event())
    assert result["parts"] == urls
    queue.close()


def test_a_related_edition_and_an_unversioned_purchase_need_review(
    monkeypatch,
) -> None:
    from core import game_lookup
    from core.sources.legacy_state import thread_id

    _signed_in()
    _owned()
    database.update_setting("download_policy", '{"prefer_purchases":true}')
    # A translated F95 game whose catalog group lists the Japanese DLsite work.
    game_id = database.add_game(
        "Game", "", f95_url=f"https://f95zone.to/threads/game.{next(_THREADS)}/"
    )
    stored = database.get_game(game_id)
    assert stored is not None
    f95_id = thread_id(stored, "f95")
    monkeypatch.setattr(
        game_lookup,
        "catalog_group_partners",
        lambda _ids: {("f95", f95_id): [("dlsite", WORKNO)]},
    )
    monkeypatch.setattr(
        update_downloads.scraper,
        "fetch_thread_download_links",
        lambda url: {"success": False, "error": "not read in this test"},
    )
    downloads, queue = _picker(monkeypatch)
    links = downloads.get_links(game_id)
    sites = {s["site"]: s for s in cast(list[dict[str, object]], links["sites"])}
    assert sites["dlsite"]["purchase"] == "related"
    assert sites["dlsite"]["review"] == "edition_uncertain"
    assert links["site"] == "f95", "a related purchase is never preferred"

    # The game's own link: exact, but no version for a specific update.
    own = _game()
    database.update_game(
        cast(int, own["id"]),
        {"latest_version": "1.2", "latest_site": "f95", "f95_latest_version": "1.2"},
    )
    links = downloads.get_links(cast(int, own["id"]))
    sites = {s["site"]: s for s in cast(list[dict[str, object]], links["sites"])}
    assert sites["dlsite"]["purchase"] == "exact"
    assert sites["dlsite"]["review"] == "unknown_version"
    assert links["site"] == "f95"
    assert "Your DLsite purchase is not chosen" in str(
        cast(dict[str, object], links["ranking"])["fallback"]
    )
    # A first download without a tracked version takes the verified purchase.
    first = _game()
    links = downloads.get_links(cast(int, first["id"]))
    assert links["site"] == "dlsite"
    assert cast(dict[str, object], links["ranking"])["reason_code"] == "purchase"
    queue.close()


def test_expired_purchase_cannot_outrank_an_available_forum(monkeypatch):
    _signed_in("expired")
    _owned()
    game = _game()
    database.update_setting(
        "download_policy", '{"prefer_purchases":true,"order":["dlsite"]}'
    )
    downloads, queue = _picker(monkeypatch)
    monkeypatch.setattr(
        update_downloads.scraper,
        "fetch_thread_download_links",
        lambda *args, **kwargs: {"success": True, "builds": []},
    )
    links = downloads.get_links(int(str(game["id"])))
    assert links["site"] == "f95"
    assert "expired" in links["ranking"]["fallback"]
    queue.close()
