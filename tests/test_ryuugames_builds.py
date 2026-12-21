# SPDX-License-Identifier: GPL-3.0-or-later
"""The Ryuugames site of the build picker (design D9)."""

from __future__ import annotations

import io
import json
import logging
from email.message import Message
from pathlib import Path
from typing import cast

import pytest

from core import database, ryuugames, update_downloads
from core.api import Api
from core.downloads.manager import DownloadManager
from core.store_links import parse_store_link
from core.update_downloads import UpdateDownloads

FIXTURES = Path(__file__).parent / "fixtures" / "ryuugames"
POST = "116270"
PAGE = f"https://www.ryuugames.com/?p={POST}"


class _Answer(io.BytesIO):
    def __init__(self, body: bytes) -> None:
        super().__init__(body)
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"


@pytest.fixture
def post(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    body = json.loads((FIXTURES / "post_ryuucloud.json").read_text())
    # A bare Pixeldrain file link in the section downloads in the app.
    content = cast(dict[str, str], body["content"])
    content["rendered"] = content["rendered"].replace(
        '<div class="ryuu-sl-vip-banner">',
        '<p><a href="https://pixeldrain.com/u/AbCd1234">Pixeldrain</a></p>'
        + '<p><a href="https://ouo.io/Xyz123">MEGA</a></p><div class="ryuu-sl-vip-banner">',
        1,
    )
    monkeypatch.setattr(
        ryuugames,
        "urlopen",
        lambda request, timeout=0: _Answer(json.dumps(body).encode()),
    )
    return body


def _game(*, f95: str = "", exe: str = "") -> int:
    database.init_db()
    game_id = database.add_game("Snow x Hime", exe, f95_url=f95)
    assert game_id is not None
    link = parse_store_link(PAGE)
    assert link is not None
    database.replace_game_links(game_id, "user", [link])
    return game_id


def _api() -> Api:
    from core.downloads.queue import DownloadQueue
    from core.downloads.workers import BrowserWorker

    api = Api.__new__(Api)
    api._update_downloads = UpdateDownloads(DownloadManager())  # pyright: ignore[reportPrivateUsage]
    queue = DownloadQueue(
        [BrowserWorker()],
        run_thread=False,
        close_browser_window=api._update_downloads.close_browser_window,  # pyright: ignore[reportPrivateUsage]
    )
    api._download_queue = queue  # pyright: ignore[reportPrivateUsage]
    api._update_downloads.queue = queue  # pyright: ignore[reportPrivateUsage]
    return api


def test_site_offered_for_an_own_link_in_use_only() -> None:
    game_id = _game()
    game = {
        **cast(dict[str, object], database.get_game(game_id)),
        "links": database.get_game_links(game_id),
    }
    sites = update_downloads.download_sites(
        game, lc_enabled=False, lc_plus=False, states={}
    )
    assert [(s["site"], s["older"]) for s in sites] == [("ryuugames", False)]
    database.update_game(game_id, {"ignored_sources": f'["ryuugames:{POST}"]'})
    game = {
        **cast(dict[str, object], database.get_game(game_id)),
        "links": database.get_game_links(game_id),
    }
    assert (
        update_downloads.download_sites(
            game, lc_enabled=False, lc_plus=False, states={}
        )
        == []
    )


def test_post_builds_mirrors_and_password(post: dict[str, object]) -> None:
    api = _api()
    game_id = _game(f95="https://f95zone.to/threads/game.5/")
    links = api._update_downloads.get_links(game_id, "ryuugames")  # pyright: ignore[reportPrivateUsage]
    assert links["success"] is True, links
    build = cast(list[dict[str, object]], links["builds"])[0]
    assert (build["label"], build["platform"], build["kind"]) == (
        "Ryuugames post (V2.7.1)",
        "windows",
        "full",
    )
    mirrors = cast(list[dict[str, object]], build["mirrors"])
    by_label = {m["label"]: m for m in mirrors}
    assert by_label["Pixeldrain"]["in_app"] is True
    assert by_label["MEGA"]["in_app"] is False
    assert by_label["RyuuCloud"]["in_app"] is False
    assert by_label["MegaNZ (Server2)"]["in_app"] is False
    assert not any("url" in m for m in mirrors)
    held = api._update_downloads.links  # pyright: ignore[reportPrivateUsage]
    assert held[str(by_label["MegaNZ (Server2)"]["link_id"])].url == PAGE
    assert held[str(by_label["RyuuCloud"]["link_id"])].url.startswith(
        "http://cloud.ryuugames.com/"
    )
    assert held[str(by_label["MEGA"]["link_id"])].password == "ryuugames.com"


def test_unreachable_message(monkeypatch) -> None:
    api = _api()
    game_id = _game()
    links = api._update_downloads.get_links(game_id, "ryuugames")  # pyright: ignore[reportPrivateUsage]
    assert links["success"] is False
    assert links["error"] == ryuugames.UNREACHABLE_MESSAGE


@pytest.mark.parametrize("label", ["RyuuCloud", "MEGA", "MegaNZ (Server1)"])
def test_browser_mirrors_open_and_add_a_ryuugames_row_without_storing_links(
    post: dict[str, object], monkeypatch, caplog, capsys, label: str
) -> None:
    caplog.set_level(logging.DEBUG)
    api = _api()
    game_id = _game()
    links = api._update_downloads.get_links(game_id, "ryuugames")  # pyright: ignore[reportPrivateUsage]
    mirrors = cast(
        list[dict[str, object]],
        cast(list[dict[str, object]], links["builds"])[0]["mirrors"],
    )
    link_id = next(str(m["link_id"]) for m in mirrors if m["label"] == label)
    opened: list[str] = []
    monkeypatch.setattr(
        api,
        "open_in_browser",
        lambda url, kind="page": opened.append(url) or {"success": True},
    )
    result = api.open_update_download_in_browser(game_id, link_id)
    assert result["success"] is True, result
    expected = {
        "RyuuCloud": "http://cloud.ryuugames.com/",
        "MEGA": "https://ouo.io/",
        "MegaNZ (Server1)": PAGE,
    }[label]
    assert opened and opened[0].startswith(expected)
    job = api._download_queue.get(str(result["job_id"]))  # pyright: ignore[reportPrivateUsage]
    assert job is not None and job.kind == "browser"
    assert job.source["site"] == "ryuugames" and job.title == "Snow x Hime"
    # No mirror link reaches the database, the queue or the log.
    secrets = ("cloud.ryuugames.com", "ouo.io", "pixeldrain.com/u/AbCd1234")
    stored = b"".join(
        path.read_bytes()
        for path in Path(database.DB_PATH).parent.glob(
            Path(database.DB_PATH).name + "*"
        )
    )
    printed = capsys.readouterr()
    for secret in secrets:
        assert secret.encode() not in stored
        assert secret not in json.dumps(job.source)
        assert secret not in caplog.text and secret not in printed.out + printed.err
