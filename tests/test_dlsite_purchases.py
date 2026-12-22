# SPDX-License-Identifier: GPL-3.0-or-later
import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import cast, override

import pytest

from discover_catalog import make_catalog

from core import database, dlsite_import, dlsite_purchases
from core.dlsite_account import DlsiteError
from core.dlsite_purchases import PurchaseRead, PurchaseReader

FIXTURES = Path(__file__).parent / "fixtures" / "dlsite"
SALES = dlsite_purchases.SALES_URL
WORKS = dlsite_purchases.WORKS_URL
COUNT = dlsite_purchases.COUNT_URL


def _fixture_work(workno: str) -> dict[str, object]:
    works = json.loads((FIXTURES / "play_works.json").read_text(encoding="utf-8"))[
        "works"
    ]
    return next(work for work in works if work["workno"] == workno)


def _work(
    workno: str,
    work_type: str = "RPG",
    *,
    en: str | None = None,
    ja: str = "日本語",
    maker: str = "Circle",
    genres: list[int] | None = None,
) -> dict[str, object]:
    name = {"ja_JP": ja}
    if en is not None:
        name["en_US"] = en
    return {
        "workno": workno,
        "work_type": work_type,
        "site_id": "maniax",
        "age_category": "r18",
        "name": name,
        "maker": {"id": "RG1", "name": {"ja_JP": maker}},
        "work_files": {"main": f"https://img.dlsite.jp/{workno}.jpg"},
        "genre_ids": genres or [],
        "content_count": 1,
        "tags": None,
    }


class _Fetch:
    """Answers `content/*` calls like DLsite; records them."""

    def __init__(self, works: list[dict[str, object]]) -> None:
        self.works: dict[str, dict[str, object]] = {
            str(work["workno"]): work for work in works
        }
        self.calls: list[tuple[str, object]] = []
        self.fail_on: str = ""

    def __call__(
        self, url: str, *, method: str = "GET", payload: object = None
    ) -> object:
        self.calls.append((url, payload))
        if url == self.fail_on:
            raise DlsiteError("Your DLsite sign-in expired.", "expired")
        if url == COUNT:
            return json.loads((FIXTURES / "play_count.json").read_text())
        if url == SALES:
            return [
                {"workno": workno, "sales_date": "2026-01-01"} for workno in self.works
            ]
        assert url == WORKS and method == "POST"
        asked = cast(list[str], payload)
        return {
            "works": [self.works[w] for w in asked if w in self.works],
            "series": [],
        }


@pytest.fixture(autouse=True)
def _db() -> None:
    database.init_db()


def test_read_keeps_games_counts_other_works_and_pages_by_100() -> None:
    works = [_work(f"RJ{n:08d}") for n in range(150)]
    works += [_work(f"RJ9{n:07d}", "SOU") for n in range(12)]
    works.append(_fixture_work("RJ01609862"))
    fetch = _Fetch(works)
    result = dlsite_purchases.read_purchases(
        fetch=fetch, now=lambda: "2026-12-09T00:00:00Z"
    )
    assert len(result.games) == 151
    assert result.other_works == 12
    work_calls = [payload for url, payload in fetch.calls if url == WORKS]
    assert [len(cast(list[str], call)) for call in work_calls] == [100, 63]
    row = result.games["RJ01609862"]
    assert row["name_en"].startswith("Summer Witches!")
    assert row["name_ja"].startswith("なつまじょ")
    assert row["maker_name"] == "oginomesoft"
    assert row["content_count"] == 1
    assert json.loads(str(row["genre_ids"])) == [4, 8, 182, 268, 311, 431, 438, 495]
    assert row["read_at"] == "2026-12-09T00:00:00Z"


def _run_reader(
    fetch: _Fetch, cancel_at: str = ""
) -> tuple[PurchaseReader, dict[str, object]]:
    def read(**kwargs: object) -> PurchaseRead:
        return dlsite_purchases.read_purchases(fetch=fetch, **kwargs)  # pyright: ignore[reportArgumentType]

    reader = PurchaseReader(read=read, on_stored=lambda r: {"total": len(r.games)})
    from core.downloads import credentials

    credentials.put(
        {credentials.DLSITE_SESSION: json.dumps({"cookies": [], "user_agent": "UA"})}
    )
    if cancel_at:
        original = fetch.__call__

        def cancelling(url: str, **kwargs: object) -> object:
            if url == cancel_at:
                _ = reader.cancel()
            return original(url, **kwargs)  # pyright: ignore[reportArgumentType]

        reader._read = lambda **kwargs: dlsite_purchases.read_purchases(  # pyright: ignore[reportPrivateUsage]
            fetch=cancelling,
            **kwargs,  # pyright: ignore[reportArgumentType]
        )
    started = reader.start()
    assert started["success"] is True
    reader.wait(timeout=5)
    return reader, reader.status()


def test_finished_read_replaces_and_removes_purchases() -> None:
    database.replace_dlsite_purchases(
        [{"workno": "RJ00000001"}, {"workno": "RJ55555555"}]
    )
    _, status = _run_reader(_Fetch([_work("RJ00000001"), _work("RJ00000002")]))
    assert status["state"] == "done"
    assert set(database.get_dlsite_purchases()) == {"RJ00000001", "RJ00000002"}


def test_sign_out_discards_finished_preview_and_refuses_import(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import dlsite_account
    from core.api import Api

    reader, finished = _run_reader(_Fetch([_work("RJ00000001")]))
    read_id = str(finished["read_id"])
    assert finished["state"] == "done"
    assert finished["preview"] == {"total": 1}
    assert isinstance(reader.held(read_id), PurchaseRead)

    api = Api.__new__(Api)
    api.dlsite_purchase_reader = reader
    monkeypatch.setattr(Api, "_dlsite_session_changed", lambda self: None)
    assert api.disconnect_dlsite_account() == {"success": True}
    assert dlsite_account.load_session() is None
    assert database.get_dlsite_purchases() == {}
    status = api.get_dlsite_purchase_read_status()
    assert status["state"] == "idle"
    assert status["read_id"] != read_id
    assert status["progress"] == {}
    assert "preview" not in status
    assert "error" not in status
    refused = api.import_dlsite_purchases(read_id, ["RJ00000001"])
    assert refused["success"] is False
    assert refused["error_code"] == "unknown_read"
    assert database.get_all_games() == []


def test_failed_or_cancelled_read_keeps_the_purchases() -> None:
    database.replace_dlsite_purchases([{"workno": "RJ55555555"}])
    fetch = _Fetch([_work("RJ00000001")])
    fetch.fail_on = SALES
    _, failed = _run_reader(fetch)
    assert failed["state"] == "error" and failed["error_code"] == "expired"
    assert set(database.get_dlsite_purchases()) == {"RJ55555555"}
    fetch = _Fetch([_work(f"RJ{n:08d}") for n in range(150)])
    _, cancelled = _run_reader(fetch, cancel_at=WORKS)
    assert cancelled["state"] == "cancelled"
    # Cancelled during the first works call: no further request.
    assert [url for url, _ in fetch.calls].count(WORKS) == 1
    assert set(database.get_dlsite_purchases()) == {"RJ55555555"}


def test_sign_out_during_a_read_stores_no_purchase() -> None:
    from core import dlsite_account

    database.replace_dlsite_purchases([{"workno": "RJ55555555"}])
    signed_out = False

    class _SignOut(_Fetch):
        @override
        def __call__(
            self, url: str, *, method: str = "GET", payload: object = None
        ) -> object:
            nonlocal signed_out
            answer = super().__call__(url, method=method, payload=payload)
            if url == WORKS and not signed_out:
                # The user signs out while the details are read.
                signed_out = True
                dlsite_account.disconnect()
            return answer

    _, status = _run_reader(_SignOut([_work("RJ00000001")]))
    assert status["state"] == "error" and status["error_code"] == "not_connected"
    assert database.get_dlsite_purchases() == {}


def test_read_without_session_is_refused() -> None:
    reader = PurchaseReader()
    assert reader.start()["error_code"] == "not_connected"


# --- matching, preview, import ----------------------------------------------


def _add_game(
    title: str, *, f95: str = "", links: list[str] = (), ignored: str = "[]"
) -> int:
    game_id = database.add_game(title, "", f95_url=f95)
    if links:
        from core.store_links import parse_store_link

        parsed = [parse_store_link(url) for url in links]
        database.replace_game_links(game_id, "user", [link for link in parsed if link])
    if ignored != "[]":
        database.update_game(game_id, {"ignored_sources": ignored})
    return game_id


def _catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ = (tmp_path, monkeypatch)
    _ = make_catalog(Path(database.DB_PATH).parent)
    database.update_setting("catalog_enabled", "1")


def test_preview_groups_and_matching(tmp_path, monkeypatch) -> None:
    _catalog(tmp_path, monkeypatch)
    # The catalog groups VNDB v77 with DLsite RJ01234567.
    group_game = _add_game("Group game", links=["https://vndb.org/v77"])
    own_game = _add_game(
        "Own link game",
        links=["https://www.dlsite.com/maniax/work/=/product_id/RJ00000010.html"],
        ignored='["dlsite:RJ00000010"]',
    )
    twin_a = _add_game(
        "Twin A",
        links=["https://www.dlsite.com/maniax/work/=/product_id/RJ00000020.html"],
    )
    twin_b = _add_game(
        "Twin B",
        links=["https://www.dlsite.com/maniax/work/=/product_id/RJ00000020.html"],
    )
    purchases = {
        workno: dlsite_purchases.purchase_row(_work(workno, en=f"Game {workno}"), "t")
        for workno in ("RJ01234567", "RJ00000010", "RJ00000020", "RJ00000030")
    }
    preview = dlsite_import.build_preview(purchases, 4, database.get_all_games())
    groups = cast(dict[str, list[dict[str, object]]], preview["groups"])
    assert [item["workno"] for item in groups["new"]] == ["RJ00000030"]
    assert [(item["workno"], item["game_id"]) for item in groups["link"]] == [
        ("RJ01234567", group_game)
    ]
    # A turned-off own link still matches.
    assert [(item["workno"], item["game_id"]) for item in groups["linked"]] == [
        ("RJ00000010", own_game)
    ]
    assert [item["workno"] for item in groups["ambiguous"]] == ["RJ00000020"]
    assert preview["other_works"] == 4
    _ = (twin_a, twin_b)


def test_import_adds_owned_games_and_preserves_matched_ownership(
    tmp_path, monkeypatch
) -> None:
    from core.library_backup import build_library_backup

    _catalog(tmp_path, monkeypatch)
    group_game = _add_game("Group game", links=["https://vndb.org/v77"])
    database.update_game(group_game, {"ownership": "unknown", "play_status": "Playing"})
    purchases = {
        "RJ01234567": dlsite_purchases.purchase_row(
            _work("RJ01234567", en="Linked"), "t"
        ),
        "RJ00000030": dlsite_purchases.purchase_row(
            _work("RJ00000030", en="New game"), "t"
        ),
        "RJ00000040": dlsite_purchases.purchase_row(
            _work("RJ00000040", ja="日本だけ"), "t"
        ),
    }
    database.replace_dlsite_purchases(list(purchases.values()))
    result = dlsite_import.import_purchases(
        purchases, ["RJ01234567", "RJ00000030", "RJ00000040"]
    )
    assert result["added"] == 2 and result["linked"] == 1
    assert result["linked_ids"] == [group_game]
    games = {game["title"]: game for game in database.get_all_games()}
    assert set(games) == {"Group game", "New game", "日本だけ"}
    new_game = games["New game"]
    ja_game = games["日本だけ"]
    linked_game = games["Group game"]
    assert new_game["exe_path"] == ""
    assert new_game["ownership"] == "owned"
    assert ja_game["exe_path"] == ""
    assert ja_game["ownership"] == "owned"
    # Linked existing game keeps its explicit ownership and play status.
    assert linked_game["ownership"] == "unknown"
    assert linked_game["play_status"] == "Playing"
    with closing(database.get_connection()) as conn:
        rows = conn.execute(
            "SELECT game_id, source, external_id, origin FROM game_links WHERE source = 'dlsite' ORDER BY game_id"
        ).fetchall()
    assert {(row[2], row[3]) for row in rows} == {
        ("RJ01234567", "user"),
        ("RJ00000030", "user"),
        ("RJ00000040", "user"),
    }
    # Export carries ownership and links without exporting DLsite purchase entitlements.
    backup = build_library_backup()
    assert "dlsite_purchases" not in backup
    exported = {g["metadata"]["title"]: g for g in backup["games"]}
    assert exported["New game"]["user_state"]["ownership"] == "owned"
    assert "dlsite_owned" not in exported["New game"]["user_state"]
    assert "dlsite_owned" not in exported["New game"]["metadata"]
    # Importing again adds nothing: the games now have their own links.
    again = dlsite_import.import_purchases(purchases, list(purchases))
    assert again["added"] == 0 and again["linked"] == 0


def test_japanese_only_purchase_gives_values_with_the_catalog_off(tmp_path) -> None:
    database.update_setting("catalog_enabled", "0")
    row = dlsite_purchases.purchase_row(
        _work("RJ00000050", ja="日本語のゲーム", maker="サークル"),
        "2026-12-09T00:00:00Z",
    )
    database.replace_dlsite_purchases([row])
    purchases = {"RJ00000050": row}
    result = dlsite_import.import_purchases(purchases, ["RJ00000050"])
    game_id = cast(list[int], result["added_ids"])[0]
    changed = dlsite_import.record_purchase_values(purchases, "2026-12-09T00:00:00Z")
    assert changed == [game_id]
    from core.sources.service import resolve_games

    resolve_games([game_id])
    game = database.get_game(game_id)
    assert game is not None
    assert game["title"] == "日本語のゲーム"
    assert game["developer"] == "サークル"
    assert game["cover_image_path"] == "https://img.dlsite.jp/RJ00000050.jpg"


def test_newer_catalog_value_wins_over_an_older_purchase_value() -> None:
    from core.sources.resolve import merge_source_values

    purchase = dlsite_import.purchase_values(
        dlsite_purchases.purchase_row(_work("RJ1", en="Old title"), "2026-01-01")
    )
    merged, _ = merge_source_values(
        purchase,
        "2026-01-01T00:00:00Z",
        {"title": "Catalog title"},
        "2026-02-01T00:00:00Z",
    )
    assert merged["title"] == "Catalog title"
    assert merged["developer"] == "Circle"


def test_sign_out_empties_the_purchase_list() -> None:
    from core import dlsite_account

    database.replace_dlsite_purchases([{"workno": "RJ1"}])
    dlsite_account.disconnect()
    assert database.get_dlsite_purchases() == {}


def test_purchase_table_is_device_local() -> None:
    from core import library_backup

    database.replace_dlsite_purchases(
        [{"workno": "RJ01609862", "name_en": "Secret purchase"}]
    )
    text = json.dumps(library_backup.build_sync_backup("2026-01-01T00:00:00Z", "d"))
    assert "Secret purchase" not in text
    with closing(sqlite3.connect(database.DB_PATH)) as conn:
        triggers = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'dlsite_purchases'"
            )
        ]
    assert triggers == []
    _ = threading


def test_only_new_purchases_join_the_collection_for_new_games(
    tmp_path, monkeypatch
) -> None:
    _catalog(tmp_path, monkeypatch)
    linked = _add_game("Group game", links=["https://vndb.org/v77"])
    _ = database.create_collection("Inbox")
    database.update_setting("new_game_collection", "Inbox")
    purchases = {
        workno: dlsite_purchases.purchase_row(_work(workno, en=title), "t")
        for workno, title in (("RJ01234567", "Linked"), ("RJ00000030", "New game"))
    }
    result = dlsite_import.import_purchases(purchases, list(purchases))
    assert result["added"] == 1 and result["linked_ids"] == [linked]
    games = {game["title"]: game["collections"] for game in database.get_all_games()}
    assert games == {"Group game": [], "New game": ["Inbox"]}
