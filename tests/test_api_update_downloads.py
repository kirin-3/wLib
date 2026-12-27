# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from core import database, update_downloads
from core.api import Api
from core.downloads.manager import DownloadManager
from core.update_downloads import UpdateDownloads


def test_opaque_links_refresh_and_browser(monkeypatch):
    version = [0]
    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/"},
    )

    def fetch(_):
        version[0] += 1
        return {
            "success": True,
            "version": "v1",
            "builds": [
                {
                    "label": "Win",
                    "section": "",
                    "platform": "windows",
                    "kind": "full",
                    "mirrors": [
                        {
                            "url": f"https://f95zone.to/dl/1/?u=fake{version[0]}",
                            "host": "mega",
                            "label": "MEGA",
                            "part": "",
                            "split": False,
                        }
                    ],
                }
            ],
        }

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    service = UpdateDownloads(DownloadManager())
    response = service.get_links(1)
    assert "/dl/" not in str(response)
    identifier = response["builds"][0]["mirrors"][0]["link_id"]
    assert service.browser_link(1, identifier).endswith("fake1")
    service.links[identifier].created -= 301
    assert service.browser_link(1, identifier).endswith("fake2")
    assert not service.links[identifier].url
    assert version[0] == 2
    api = Api.__new__(Api)
    api._update_downloads = service
    monkeypatch.setattr(api, "get_running_games", lambda: [1])
    assert not api.start_update_download(1, identifier)["success"]
    assert not api.open_update_download_in_browser(2, identifier)["success"]
    api.close_update_download_links(1)
    assert not service.links


def test_archive_inspection_identifies_staging(tmp_path, monkeypatch):
    from core.database import init_db
    from core.downloads.manager import manager

    init_db()
    stage = tmp_path / "downloads"
    stage.mkdir()
    inside = stage / "update.zip"
    outside = tmp_path / "external.zip"
    inside.write_bytes(b"PK\x03\x04")
    outside.write_bytes(b"PK\x03\x04")
    monkeypatch.setattr("core.downloads.roots.default_root", lambda: stage)
    api = Api.__new__(Api)
    api._update_downloads = UpdateDownloads(manager)
    assert api.inspect_archive(str(inside))["downloaded_by_wlib"] is True
    assert api.inspect_archive(str(outside))["downloaded_by_wlib"] is False
    manager.release(str(inside))


def test_browser_archive_keeps_delete_off_in_staging(
    tmp_path, monkeypatch, browser_download_api
):
    from core.archive_install import browser_archive_source, read_download_archive

    api, game_id, _, _ = browser_download_api
    stage = tmp_path / "downloads"
    stage.mkdir()
    path = stage / "Wanted.zip"
    path.write_bytes(b"PK\x03\x04")
    monkeypatch.setattr("core.downloads.roots.default_root", lambda: stage)
    job = api._download_queue.add("browser", game_id, "Wanted", "1.0", {})
    archive = read_download_archive(str(path))
    assert archive is not None
    api._download_queue.refresh_browser_rows(
        {job.id: browser_archive_source(job.source, archive)}
    )

    info = api.inspect_archive(str(path), game_id)
    assert info["browser_file"] is True
    assert info["downloaded_by_wlib"] is False


def _saved_job(host="pixeldrain", label="Win"):
    from core.downloads.queue import QueueJob

    return QueueJob(
        id="saved",
        kind="host",
        game_id=1,
        state="queued",
        source={
            "label": label,
            "section": "",
            "platform": "windows",
            "host": host,
            "part": "",
        },
    )


def _thread(mirrors):
    return {
        "success": True,
        "version": "v2",
        "builds": [
            {
                "label": "Win",
                "section": "",
                "platform": "windows",
                "kind": "full",
                "mirrors": mirrors,
            }
        ],
    }


@pytest.fixture
def browser_download_api(monkeypatch):
    from core.downloads.queue import DownloadQueue
    from core.downloads.workers import BrowserWorker

    database.init_db()
    api = Api.__new__(Api)
    api._update_downloads = UpdateDownloads(DownloadManager())
    queue = DownloadQueue(
        [BrowserWorker()],
        run_thread=False,
        close_browser_window=api._update_downloads.close_browser_window,
    )
    api._download_queue = queue
    api._update_downloads.queue = queue
    game_id = database.add_game(
        "Wanted", "", version="", f95_url="https://f95zone.to/threads/1/"
    )
    assert game_id is not None
    response = _thread(
        [
            {
                "url": "https://gofile.io/d/demo",
                "host": "gofile",
                "label": "Gofile",
                "part": "",
                "split": False,
            }
        ]
    )
    response["archive_password"] = "test-password"
    monkeypatch.setattr(
        update_downloads.scraper, "fetch_thread_download_links", lambda _: response
    )
    links = api._update_downloads.get_links(game_id)
    link_id = links["builds"][0]["mirrors"][0]["link_id"]
    return api, game_id, link_id, response


@pytest.mark.parametrize("case", ["wishlist", "installed", "duplicate", "failed_open"])
def test_open_browser_tracks_wishlist_only_after_open(
    monkeypatch, browser_download_api, case
):
    api, game_id, link_id, _ = browser_download_api
    if case == "installed":
        database.update_game(game_id, {"exe_path": "/games/Wanted/game.exe"})
    if case == "duplicate":
        api._download_queue.add("browser", game_id, "Wanted", "", {})
    opened = []

    def open_url(url, kind="page"):
        opened.append(url)
        return (
            {"success": False, "error": "Browser unavailable"}
            if case == "failed_open"
            else {"success": True}
        )

    monkeypatch.setattr(api, "open_in_browser", open_url)
    result = api.open_update_download_in_browser(game_id, link_id)
    assert opened == ["https://gofile.io/d/demo"]
    assert result["success"] is (case in ("wishlist", "installed"))
    if result["success"]:
        # The partial refresh names the game (record equality: test_changed_game_ids.py).
        assert result["changed_game_ids"] == [game_id]
    else:
        assert "changed_game_ids" not in result
    if case == "wishlist":
        job = api._download_queue.get(result["job_id"])
        assert job.kind == "browser" and job.version == "v2"
        assert job.source["archive_password"] == "test-password"
        assert job.source["host"] == "gofile"
        assert "url" not in job.source
        assert database.get_game(game_id)["latest_version"] == "v2"
    else:
        assert "job_id" not in result
        assert database.get_game(game_id)["latest_version"] != "v2"
        assert len(api._download_queue.jobs()) == (1 if case == "duplicate" else 0)
        if case == "duplicate":
            assert "already in the downloads" in result["error"]


def test_open_browser_from_choose_another_replaces_the_row(
    monkeypatch, browser_download_api
):
    api, game_id, link_id, _ = browser_download_api
    old = api._download_queue.add("browser", game_id, "Wanted", "v1", {})
    monkeypatch.setattr(
        api, "open_in_browser", lambda _url, kind="page": {"success": True}
    )

    result = api.open_update_download_in_browser(game_id, link_id, old.id)

    assert result["success"] is True
    assert [job.id for job in api._download_queue.jobs()] == [result["job_id"]]
    assert api._download_queue.get(old.id) is None


@pytest.mark.parametrize("mode", ["no_extension", "refused", "accepted"])
def test_f95_browser_window_uses_extension_or_falls_back_once(
    monkeypatch, browser_download_api, mode
):
    import json

    bridge = update_downloads.extension_bridge
    api, game_id, _, response = browser_download_api
    url = "https://f95zone.to/dl/1/?u=gofile"
    response["builds"][0]["mirrors"][0]["url"] = url
    links = api._update_downloads.get_links(game_id)
    link_id = links["builds"][0]["mirrors"][0]["link_id"]
    sent, opened = [], []

    def send(payload):
        request = json.loads(payload)
        sent.append(request)
        if request["type"] == "open_download":
            bridge._handle_message(
                conn,
                {
                    "type": "open_download_result",
                    "id": request["id"],
                    "ok": mode == "accepted",
                },
            )

    conn = bridge.BridgeConnection(send)
    if mode != "no_extension":
        bridge._register_connection(conn)
        conn.note_hello(2, True, f95_user_handoff=True)
    monkeypatch.setattr(
        api,
        "open_in_browser",
        lambda link, kind="page": opened.append(link) or {"success": True},
    )
    try:
        result = api.open_update_download_in_browser(game_id, link_id)
        assert result["success"]
        assert opened == ([] if mode == "accepted" else [url])
        assert [message["url"] for message in sent] == (
            [] if mode == "no_extension" else [url]
        )
        if mode == "accepted":
            assert (
                api._update_downloads._browser_windows[result["job_id"]]
                == sent[0]["id"]
            )
            response["builds"][0]["mirrors"][0]["url"] = url + "2"
            assert api.reopen_browser_download(result["job_id"])["success"]
            assert opened == []
            assert sent[1]["url"] == url + "2"
            assert sent[2] == {"type": "close_download", "id": sent[0]["id"]}
    finally:
        if mode != "no_extension":
            bridge._remove_connection(conn)


@pytest.mark.parametrize("mode", ["older_extension", "accepted", "refused"])
def test_non_f95_mirror_uses_can_open_downloads_and_closes_when_ready(
    monkeypatch, browser_download_api, tmp_path, mode
):
    import json
    import os
    import time

    bridge = update_downloads.extension_bridge
    api, game_id, _, response = browser_download_api
    url = "https://lewdcorner.com/masked/out?t=demo"
    response["builds"][0]["mirrors"][0]["url"] = url
    links = api._update_downloads.get_links(game_id)
    link_id = links["builds"][0]["mirrors"][0]["link_id"]
    sent: list[dict[str, object]] = []
    opened: list[tuple[str, object]] = []

    def send(payload):
        request = json.loads(payload)
        sent.append(request)
        if request["type"] == "open_download":
            bridge._handle_message(
                conn,
                {
                    "type": "open_download_result",
                    "id": request["id"],
                    "ok": mode == "accepted",
                },
            )

    conn = bridge.BridgeConnection(send)
    bridge._register_connection(conn)
    conn.note_hello(
        2,
        True,
        f95_user_handoff=True,
        can_open_downloads=(mode != "older_extension"),
    )
    monkeypatch.setattr(
        api,
        "open_in_browser",
        lambda link, kind="page": opened.append((link, kind)) or {"success": True},
    )
    try:
        database.update_setting("downloads_folder", str(tmp_path))
        result = api.open_update_download_in_browser(game_id, link_id)
        assert result["success"] is True
        if mode == "older_extension":
            assert sent == []
            assert opened == [(url, "download")]
        elif mode == "refused":
            assert [m["url"] for m in sent] == [url]
            assert opened == [(url, "download")]
        else:
            assert [m["url"] for m in sent] == [url]
            assert opened == []
            open_id = sent[0]["id"]
            assert api._update_downloads._browser_windows[result["job_id"]] == open_id
            # When the browser row finds its archive and becomes ready, wLib closes the window
            archive = tmp_path / "Wanted-v2.zip"
            archive.write_bytes(b"archive")
            old = time.time() - 25
            os.utime(archive, (old, old))
            api.find_download_offers()
            row = api._download_queue.get(result["job_id"])
            assert row is not None and row.state == "ready"
            assert {"type": "close_download", "id": open_id} in sent
    finally:
        bridge._remove_connection(conn)


def test_find_download_offers_checks_three_browser_rows_in_one_folder_read(
    monkeypatch, browser_download_api, tmp_path
):
    import os
    import time

    api, _, _, _ = browser_download_api
    database.update_setting("downloads_folder", str(tmp_path))
    titles = ["Wanted", "Another Game", "Third Game"]
    rows = []
    for index, title in enumerate(titles, start=1):
        rows.append(api._download_queue.add("browser", index, title, "1.0", {}))
        archive = tmp_path / f"{title}-1.0-pc.zip"
        archive.write_bytes(b"archive")
        old = time.time() - 25
        os.utime(archive, (old, old))
    # The same archive would also match another installed game's update.
    installed_id = database.add_game("Wanted", "/games/old.exe", version="0.9")
    database.update_game(installed_id, {"latest_version": "1.0"})
    reads = []
    listdir = os.listdir

    def count_reads(path):
        if path == str(tmp_path):
            reads.append(path)
        return listdir(path)

    monkeypatch.setattr(os, "listdir", count_reads)
    assert api.find_download_offers() == {"success": True, "offers": []}
    assert reads == [str(tmp_path)]
    assert [row.state for row in rows] == ["ready"] * 3


@pytest.mark.parametrize("event", ["ready", "remove", "replace", "installed_offer"])
def test_kept_f95_window_closes_at_end_of_pickup(
    monkeypatch, browser_download_api, tmp_path, event
):
    import os
    import time

    api, game_id, _, response = browser_download_api
    if event == "installed_offer":
        database.update_game(
            game_id,
            {
                "exe_path": "/games/Wanted/game.exe",
                "version": "1.0",
                "latest_version": "v2",
            },
        )
    url = "https://f95zone.to/dl/1/?u=gofile"
    response["builds"][0]["mirrors"][0]["url"] = url
    links = api._update_downloads.get_links(game_id)
    link_id = links["builds"][0]["mirrors"][0]["link_id"]
    bridge = update_downloads.extension_bridge
    closed = []
    opens = iter(["old-window", "new-window"])
    monkeypatch.setattr(bridge, "open_download", lambda _: next(opens))
    monkeypatch.setattr(bridge, "close_download", closed.append)
    api._update_downloads.close_browser_window("missing")
    assert closed == []
    result = api.open_update_download_in_browser(game_id, link_id)
    assert result["success"]
    if event == "remove":
        assert api.remove_download(result["job_id"])["success"]
    elif event == "replace":
        replacement = api.open_update_download_in_browser(
            game_id, link_id, result["job_id"]
        )
        assert replacement["success"] and replacement["job_id"] != result["job_id"]
        assert api._update_downloads._browser_windows == {
            replacement["job_id"]: "new-window"
        }
    else:
        database.update_setting("downloads_folder", str(tmp_path))
        archive = tmp_path / "Wanted-2.0-pc.zip"
        archive.write_bytes(b"PK\x03\x04")
        complete = time.time() - 20
        os.utime(archive, (complete, complete))
        offers = api.find_download_offers()
        if event == "installed_offer":
            assert "job_id" not in result
            assert offers["offers"][0]["game_id"] == game_id
        else:
            assert offers == {"success": True, "offers": []}
            assert api._download_queue.get(result["job_id"]).state == "ready"
    assert closed == ["old-window"]


def test_find_download_offers_leaves_browser_rows_waiting_when_disabled(
    monkeypatch, browser_download_api, tmp_path
):
    import os

    api, game_id, _, _ = browser_download_api
    database.update_setting("downloads_folder", str(tmp_path))
    database.update_setting("download_detection_enabled", "false")
    row = api._download_queue.add("browser", game_id, "Wanted", "", {})

    def unexpected_read(_):
        pytest.fail("Detection is off")

    monkeypatch.setattr(os, "listdir", unexpected_read)
    assert api.find_download_offers() == {"success": True, "offers": []}
    assert row.details == {"stage": "waiting_file", "detection_disabled": True}


@pytest.mark.parametrize("choice", ["use", "reject"])
def test_answer_browser_download(monkeypatch, browser_download_api, tmp_path, choice):
    import os
    import time

    api, game_id, link_id, _ = browser_download_api
    monkeypatch.setattr(
        api, "open_in_browser", lambda _, kind="page": {"success": True}
    )
    database.update_setting("downloads_folder", str(tmp_path))
    job_id = api.open_update_download_in_browser(game_id, link_id)["job_id"]
    path = tmp_path / "Mystery.zip"
    path.write_bytes(b"archive")
    old = time.time() - 20
    os.utime(path, (old, old))
    api.find_download_offers()
    row = api._download_queue.get(job_id)
    assert row.details["stage"] == "ask"

    assert api.answer_browser_download(job_id, choice)["success"]
    api.find_download_offers()
    if choice == "use":
        assert row.details["archive_path"] == str(path)
        assert row.state == "ready"
    else:
        assert row.details["stage"] == "waiting_file"
        assert len(row.source["rejected"]) == 1
    assert path.read_bytes() == b"archive"


@pytest.mark.parametrize("selected", ["", "readme.txt", "Wanted-1.0.zip"])
def test_choose_browser_download_file(
    monkeypatch, browser_download_api, tmp_path, selected
):
    api, game_id, link_id, _ = browser_download_api
    monkeypatch.setattr(
        api, "open_in_browser", lambda _, kind="page": {"success": True}
    )
    job_id = api.open_update_download_in_browser(game_id, link_id)["job_id"]
    path = tmp_path / selected
    if selected:
        path.write_bytes(b"PK\x03\x04")
    monkeypatch.setattr(
        api,
        "browse_archive_file",
        lambda _folder, _game_files: str(path) if selected else "",
    )
    result = api.choose_browser_download_file(job_id)
    row = api._download_queue.get(job_id)
    if not selected:
        assert result == {"success": True, "cancelled": True}
        assert row.details["stage"] == "waiting_file"
    elif selected.endswith(".txt"):
        assert not result["success"]
        assert row.details["stage"] == "waiting_file"
    else:
        assert result["success"]
        assert row.details["archive_path"] == str(path)


@pytest.mark.parametrize("mod", [False, True])
@pytest.mark.parametrize("name", ["TFoG.exe", "Story.html", "Game.apk"])
def test_choose_a_single_game_file(
    monkeypatch, browser_download_api, tmp_path, name, mod
):
    from core.downloads.queue import MOD_PURPOSE

    api, game_id, link_id, _ = browser_download_api
    monkeypatch.setattr(
        api, "open_in_browser", lambda _, kind="page": {"success": True}
    )
    job_id = api.open_update_download_in_browser(game_id, link_id)["job_id"]
    row = api._download_queue.get(job_id)
    if mod:
        row.source["purpose"] = MOD_PURPOSE
    path = tmp_path / name
    path.write_bytes(b"MZ")
    asked = []
    monkeypatch.setattr(
        api,
        "browse_archive_file",
        lambda _folder, game_files: asked.append(game_files) or str(path),
    )
    result = api.choose_browser_download_file(job_id)
    assert asked == [not mod]
    if mod:
        assert result == {"success": False, "error": "Choose an archive for a mod"}
    elif name.endswith(".apk"):
        assert not result["success"] and ".exe" in result["error"]
    else:
        assert result["success"], result
        assert row.details["archive_path"] == str(path)
        return
    assert row.details["stage"] == "waiting_file"


@pytest.mark.parametrize("available", [True, False])
def test_reopen_browser_download_reads_current_mirror(
    monkeypatch, browser_download_api, available
):
    api, game_id, link_id, response = browser_download_api
    opened = []

    def open_url(url, kind="page"):
        opened.append(url)
        return {"success": True}

    monkeypatch.setattr(api, "open_in_browser", open_url)
    job_id = api.open_update_download_in_browser(game_id, link_id)["job_id"]
    queue = api._download_queue
    row = queue.get(job_id)
    queue.refresh_browser_rows(
        {job_id: {**row.source, "opened_at": 100, "expired": True}}
    )
    if available:
        response["builds"][0]["mirrors"][0]["url"] = "https://gofile.io/d/updated"
        response["archive_password"] = "updated-password"
    else:
        response["builds"][0]["mirrors"] = []
    result = api.reopen_browser_download(job_id)
    if available:
        assert result["success"]
        assert opened[-1] == "https://gofile.io/d/updated"
        assert row.source["opened_at"] > 100
        assert row.source["archive_password"] == "updated-password"
        assert row.details["stage"] == "waiting_file"
    else:
        assert not result["success"] and result["error_code"] == "mirror_gone"
        assert opened == ["https://gofile.io/d/demo"]
        assert row.error_code == "no_file"


def test_saved_job_reads_the_thread_and_matches_its_build(monkeypatch):
    import pytest

    from core.downloads.transfer import DownloadError

    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/"},
    )
    reads = []

    def fetch(_):
        reads.append(1)
        return _thread(
            [
                {
                    "url": "https://mega.nz/file/x",
                    "host": "mega",
                    "label": "MEGA",
                    "part": "",
                    "split": False,
                },
                {
                    "url": "https://pixeldrain.com/u/match",
                    "host": "pixeldrain",
                    "label": "PD",
                    "part": "",
                    "split": False,
                },
            ]
        )

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    service = UpdateDownloads(DownloadManager())
    resolve = service.relink(_saved_job())
    assert resolve(lambda _stage: None, None) == {
        "ok": True,
        "url": "https://pixeldrain.com/u/match",
        "host": "pixeldrain",
    }
    # A fresh link is used again without reading the thread.
    _ = service.relink(_saved_job())
    assert reads == [1]
    # The mirror is no longer offered.
    with pytest.raises(DownloadError, match="Mirror no longer available"):
        _ = service.relink(_saved_job(label="Linux"))


def test_saved_job_without_the_extension_needs_the_user(monkeypatch):
    import pytest

    from core.downloads import failures
    from core.downloads.transfer import DownloadError

    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/"},
    )
    monkeypatch.setattr(
        update_downloads.scraper,
        "fetch_thread_download_links",
        lambda _: {
            "success": False,
            "code": "extension_unavailable",
            "error": "Open a browser with the wLib extension",
        },
    )
    service = UpdateDownloads(DownloadManager())
    with pytest.raises(DownloadError) as caught:
        _ = service.relink(_saved_job())
    assert failures.classify(str(caught.value)) == failures.EXTENSION


def test_saved_job_in_the_queue_needs_the_user_when_the_mirror_is_gone(
    tmp_path, monkeypatch
):
    import time

    from core.database import init_db, insert_download_job
    from core.downloads.queue import DownloadQueue
    from core.downloads.workers import HostWorker

    init_db()
    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/"},
    )
    monkeypatch.setattr(
        update_downloads.scraper, "fetch_thread_download_links", lambda _: _thread([])
    )
    manager = DownloadManager()
    service = UpdateDownloads(manager)
    queue = DownloadQueue(
        [HostWorker(manager, service.relink)], run_thread=False, free_space=lambda: 0
    )
    service.queue = queue
    insert_download_job(
        {
            "id": "saved",
            "kind": "host",
            "game_id": 1,
            "state": "queued",
            "source": '{"host": "pixeldrain", "label": "Win", "platform": "windows"}',
        }
    )
    queue.load()
    deadline = time.monotonic() + 5
    while queue.get("saved").state != "attention" and time.monotonic() < deadline:
        queue.tick()
        time.sleep(0.01)
    assert queue.get("saved").error_code == "mirror_gone"


def test_restored_buzzheavier_waits_for_action_before_asking_the_bridge(monkeypatch):
    import time
    from unittest.mock import Mock

    from core.downloads import failures
    from core.downloads.queue import ATTENTION, DownloadQueue
    from core.downloads.workers import HostWorker

    url = "https://f95zone.to/dl/1/?u=fake"
    database.init_db()
    database.insert_download_job(_saved_job(host="buzzheavier").row())
    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/"},
    )
    fetch = Mock(
        return_value=_thread(
            [
                {
                    "url": url,
                    "host": "buzzheavier",
                    "label": "Buzzheavier",
                    "part": "",
                    "split": False,
                },
            ]
        )
    )
    resolve = Mock(return_value={"ok": False, "error": "timed out"})
    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    monkeypatch.setattr(update_downloads.extension_bridge, "resolve", resolve)
    manager = DownloadManager()
    service = UpdateDownloads(manager)
    queue = DownloadQueue([HostWorker(manager, service.relink)], run_thread=False)
    queue.load()

    def failed_job():
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            queue.tick()
            job = queue.get("saved")
            if job.state == ATTENTION and job.error_code:
                return job
            time.sleep(0.01)
        pytest.fail("restored download did not report a failure")

    assert failed_job().error_code == failures.NEEDS_BROWSER
    assert not queue.get("saved").user_action
    assert queue.status()["queue"]["active"] == 0
    fetch.assert_not_called()
    resolve.assert_not_called()

    assert queue.retry("saved")
    assert failed_job().error_code == failures.CHECK_TIMEOUT
    assert not queue.get("saved").user_action
    fetch.assert_called_once()
    resolve.assert_called_once()
    assert resolve.call_args.args[:2] == (url, "buzzheavier")


def _api_with_fake_queue(monkeypatch):
    from core.database import init_db
    from core.downloads.queue import DownloadQueue
    from test_download_queue import FakeWorker  # type: ignore[import-not-found]

    init_db()
    api = Api()
    worker = FakeWorker()
    queue = DownloadQueue([worker], run_thread=False, free_space=lambda: 10**9)
    api._download_queue = queue
    api._update_downloads.queue = queue
    return api, queue, worker


def test_queue_calls_return_payloads_and_refuse_unknown_jobs(monkeypatch):
    api, queue, worker = _api_with_fake_queue(monkeypatch)
    ids = [
        queue.add("host", game_id, f"Game {game_id}", "1.0", {"host": "pixeldrain"}).id
        for game_id in (1, 2, 3)
    ]
    queue.tick()
    status = api.get_download_queue()
    assert (
        status["success"] is True and [job["job_id"] for job in status["jobs"]] == ids
    )
    assert status["queue"]["max_active"] == 2 and status["queue"]["active"] == 2
    assert "history" not in status["queue"] and isinstance(status["seeding"], list)
    assert "history" in api.get_download_queue(True)["queue"]
    assert set(status["queue"]["settings"]) == {
        "download_limit_kib",
        "download_max_active",
        "download_pause_while_playing",
        "download_pause_on_battery",
    }

    assert api.reorder_downloads([ids[2], ids[1]]) == {"success": True}
    assert [job["job_id"] for job in api.get_download_queue()["jobs"]] == [
        ids[2],
        ids[1],
        ids[0],
    ]
    assert api.reorder_downloads("nope")["success"] is False
    assert api.start_download_now(ids[2])["success"] is True
    assert api.pause_download(ids[0]) == {"success": True}
    assert api.resume_download(ids[0]) == {"success": True}
    assert api.pause_all_downloads()["success"] is True
    assert api.resume_all_downloads()["count"] == 3
    running = next(job.id for job in queue.jobs() if job.state == "running")
    waiting = next(job.id for job in queue.jobs() if job.state == "queued")
    worker.fail(running, "link expired or removed")
    queue.tick()
    assert api.retry_download(running) == {"success": True}
    assert api.retry_download(waiting)["success"] is False
    assert api.resume_downloads_now() == {
        "success": False,
        "error": "Downloads are not waiting",
    }
    assert api.remove_download(ids[0]) == {"success": True}

    for call in (
        api.start_download_now,
        api.pause_download,
        api.resume_download,
        api.retry_download,
        api.remove_download,
    ):
        assert call("missing") == {
            "success": False,
            "error": "The download was not found",
        }
        assert call(5)["success"] is False


def test_start_update_download_adds_to_the_queue_and_replaces(monkeypatch):
    api, queue, worker = _api_with_fake_queue(monkeypatch)
    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/", "title": "Game"},
    )
    monkeypatch.setattr(
        update_downloads.scraper,
        "fetch_thread_download_links",
        lambda _: _thread(
            [
                {
                    "url": "https://pixeldrain.com/u/a",
                    "host": "pixeldrain",
                    "label": "PD",
                    "part": "",
                    "split": False,
                },
                {
                    "url": "https://mega.nz/file/b",
                    "host": "mega",
                    "label": "MEGA",
                    "part": "",
                    "split": False,
                },
            ]
        ),
    )
    monkeypatch.setattr(api, "get_running_games", lambda: [])
    links = api.get_update_download_links(1)["builds"][0]["mirrors"]
    first = api.start_update_download(1, links[0]["link_id"])
    assert first["success"] is True
    job = queue.get(first["job_id"])
    assert (job.title, job.version, job.source["host"]) == ("Game", "v2", "pixeldrain")
    again = api.start_update_download(1, links[1]["link_id"])
    assert again == {"success": False, "error": "This game is already in the downloads"}
    worker.fail(first["job_id"], "link expired or removed")
    queue.tick()
    replaced = api.start_update_download(1, links[1]["link_id"], first["job_id"])
    assert replaced["success"] is True
    assert [item.id for item in queue.jobs()] == [replaced["job_id"]]
    assert worker.removed == [first["job_id"]]


def test_deleting_a_game_removes_its_downloads(monkeypatch):
    from core.database import add_game

    api, queue, worker = _api_with_fake_queue(monkeypatch)
    game_id = add_game(title="Game", exe_path="index.html")
    job = queue.add("host", game_id, "Game", "1.0", {"host": "pixeldrain"})
    assert api.delete_game(game_id)["success"] is True
    assert queue.get(job.id) is None and worker.removed == [job.id]


def test_background_read_does_not_break_the_picker(monkeypatch):
    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/"},
    )
    service = UpdateDownloads(DownloadManager())
    calls = [0]

    def fetch(_):
        calls[0] += 1
        number = calls[0]
        if number == 1:
            # A queued job reads the thread again while the picker loads.
            assert service.get_links(1, picker=False)["success"]
        return {
            "success": True,
            "version": "v1",
            "builds": [
                {
                    "label": "Win",
                    "section": "",
                    "platform": "windows",
                    "kind": "full",
                    "mirrors": [
                        {
                            "url": f"https://f95zone.to/dl/1/?u=fake{number}",
                            "host": "mega",
                            "label": "MEGA",
                            "part": "",
                            "split": False,
                        }
                    ],
                }
            ],
        }

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    response = service.get_links(1)
    assert response["success"]
    identifier = response["builds"][0]["mirrors"][0]["link_id"]
    assert service.browser_link(1, identifier).endswith("fake1")
    # The older read finished last but kept the newer read's link.
    assert sorted(link.url[-5:] for link in service.links.values()) == [
        "fake1",
        "fake2",
    ]


def test_closed_picker_does_not_fail_a_background_read(monkeypatch):
    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/"},
    )
    service = UpdateDownloads(DownloadManager())

    def fetch(_):
        service.clear(1)
        return {"success": True, "version": "v1", "builds": []}

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    assert service.get_links(1, picker=False)["success"]
    assert service.get_links(1) == {
        "success": False,
        "error": "Download picker was closed",
    }


@pytest.mark.parametrize(
    ("exe", "latest", "thread_version", "expected"),
    [
        ("", "", "v2", "v2"),
        ("  ", "v1", "v2", "v2"),
        ("", "v1", "", "v1"),
        ("game.exe", "v1", "v2", "v1"),
    ],
)
def test_start_update_download_records_wishlist_version(
    monkeypatch, exe, latest, thread_version, expected
):
    api, queue, _ = _api_with_fake_queue(monkeypatch)
    game_id = database.add_game("Game", exe, "https://f95zone.to/threads/1/")
    database.update_game(game_id, {"latest_version": latest})
    thread = _thread(
        [
            {
                "url": "https://pixeldrain.com/u/a",
                "host": "pixeldrain",
                "label": "PD",
                "part": "",
                "split": False,
            },
        ]
    )
    monkeypatch.setattr(
        update_downloads.scraper,
        "fetch_thread_download_links",
        lambda _: {**thread, "version": thread_version},
    )
    mirror = api.get_update_download_links(game_id)["builds"][0]["mirrors"][0]

    result = api.start_update_download(game_id, mirror["link_id"])

    assert result["success"] is True
    assert queue.get(result["job_id"]).version == thread_version
    assert database.get_game(game_id)["latest_version"] == expected


def test_queue_reads_live_wishlist_status_once_per_game(monkeypatch):
    api, queue, worker = _api_with_fake_queue(monkeypatch)
    wishlist = database.add_game("Wishlist", "")
    installed = database.add_game("Installed", "game.exe")
    deleted = database.add_game("Deleted", "")
    first = queue.add("host", wishlist, "Wishlist", "1", {})
    queue.tick()
    worker.finish(first.id)
    queue.tick()
    for game_id in (wishlist, installed, deleted):
        queue.add("host", game_id, "Game", "2", {})
    database.delete_game(deleted)
    get_game = database.get_game
    reads = []

    def record_read(game_id):
        reads.append(game_id)
        return get_game(game_id)

    monkeypatch.setattr(database, "get_game", record_read)
    jobs = api.get_download_queue()["jobs"]
    assert [job["game_wishlisted"] for job in jobs] == [True, True, False, False]
    assert reads == [wishlist, installed, deleted]

    database.update_game(wishlist, {"exe_path": "game.exe"})
    assert not any(job["game_wishlisted"] for job in api.get_download_queue()["jobs"])


@pytest.mark.parametrize(
    ("latest_site", "expected"),
    [("lc", "lc"), ("f95", "f95"), ("both", "f95"), ("", "f95")],
)
def test_default_download_site(latest_site, expected):
    game = {
        "lc_url": "https://lewdcorner.com/threads/12/",
        "f95_url": "https://f95zone.to/threads/1/",
        "latest_site": latest_site,
        "f95_latest_version": "v1",
        "lc_latest_version": "v2",
    }
    sites = update_downloads.download_sites(game, lc_enabled=True, lc_plus=False)
    assert update_downloads.default_download_site(game, sites) == expected
    assert [item["version"] for item in sites] == ["v1", "v2"]
    # Older only by evidence: F95 v1 is lower than the tracked LC v2, but LC
    # v2 is not older than a tracked F95 v1 (configure-game-download-sources).
    assert [item["older"] for item in sites] == [latest_site == "lc", False]
    unknown = update_downloads.download_sites(
        {**game, "lc_latest_version": ""}, lc_enabled=True, lc_plus=False
    )
    assert not unknown[1]["older"]
    blocked = update_downloads.download_sites(
        game, lc_enabled=True, lc_plus=False, catalog_tier="Premium"
    )
    assert update_downloads.default_download_site(game, blocked) == "f95"
    assert (
        update_downloads.download_sites(
            game, lc_enabled=True, lc_plus=True, catalog_tier="Premium"
        )
        == sites
    )


class _FakeBuildProvider:
    """A provider with builds for the opening-site rule tests."""

    def __init__(self, site: str) -> None:
        self.id = site

    def download_option(self, game, *, lc_enabled, lc_plus, catalog_tier=""):
        _ = (lc_enabled, lc_plus, catalog_tier)
        offered = game.get("offered", ())
        return (
            {"site": self.id, "version": "", "older": False}
            if self.id in offered
            else None
        )


@pytest.mark.parametrize(
    ("offered", "latest", "primary", "versions", "opens", "older"),
    [
        # F95 and LC: as before.
        (("f95", "lc"), "lc", "", {"f95": "1.0", "lc": "1.1"}, "lc", ["f95"]),
        (("f95", "lc"), "both", "", {"f95": "1.1", "lc": "1.1"}, "f95", []),
        (("f95", "lc"), "", "lc", {}, "f95", []),
        # F95 and DLsite: opens on F95, DLsite never older.
        (("f95", "dlsite"), "f95", "", {"f95": "1.0"}, "f95", []),
        # DLsite only.
        (("dlsite",), "", "", {}, "dlsite", []),
        # F95 and Ryuugames, F95 latest: neither older.
        (("f95", "ryuugames"), "f95", "", {"f95": "0.9"}, "f95", []),
        # F95 and Ryuugames, Ryuugames latest: opens on Ryuugames. F95 is not
        # older: Ryuugames numbers its own releases, so they do not compare.
        (("f95", "ryuugames"), "ryuugames", "", {"f95": "0.9"}, "ryuugames", []),
        # Latest site not offered: the primary source's site, else the first.
        (("dlsite", "ryuugames"), "vndb", "ryuugames", {}, "ryuugames", []),
        (("dlsite", "ryuugames"), "vndb", "vndb", {}, "dlsite", []),
    ],
)
def test_opening_site_and_older_follow_design_d5(
    monkeypatch, offered, latest, primary, versions, opens, older
):
    providers = tuple(
        _FakeBuildProvider(site) for site in ("f95", "lc", "dlsite", "ryuugames")
    )
    monkeypatch.setattr(update_downloads, "build_providers", lambda: providers)
    game = {
        "offered": offered,
        "latest_site": latest,
        "primary_source": primary,
        **{f"{site}_latest_version": value for site, value in versions.items()},
    }
    sites = update_downloads.download_sites(
        game, lc_enabled=True, lc_plus=True, states={}
    )
    assert [item["site"] for item in sites] == list(offered)
    assert [item["site"] for item in sites if item["older"]] == older
    assert update_downloads.default_download_site(game, sites) == opens


def test_build_picker_leaves_out_sites_turned_off():
    database.init_db()
    game = {
        "lc_url": "https://lewdcorner.com/threads/12/",
        "f95_url": "https://f95zone.to/threads/1/",
        "latest_site": "f95",
    }
    both = update_downloads.download_sites(game, lc_enabled=True, lc_plus=False)
    assert [item["site"] for item in both] == ["f95", "lc"]
    database.update_setting("sources_off", '["f95"]')
    only_lc = update_downloads.download_sites(game, lc_enabled=True, lc_plus=False)
    assert [item["site"] for item in only_lc] == ["lc"]
    database.update_setting("sources_off", '["f95", "lc"]')
    assert update_downloads.download_sites(game, lc_enabled=True, lc_plus=False) == []


def test_download_sites_come_from_providers_with_builds(monkeypatch):
    from core.sources import registry
    from core.sources.base import Capability

    class _NoBuilds:
        id = "dlsite"
        display_name = "Test store"
        order = 2
        capabilities = frozenset({Capability.IDENTIFY, Capability.VERSION})

        def download_option(self, game, **_kwargs):
            return {"site": self.id, "version": "", "older": False}

    class _WithBuilds(_NoBuilds):
        id = "vndb"
        capabilities = frozenset({Capability.BUILDS})

    game = {
        "f95_url": "https://f95zone.to/threads/1/",
        "lc_url": "https://lewdcorner.com/threads/12/",
        "lc_mode": "on",
        "latest_site": "lc",
        "f95_latest_version": "1.0",
        "lc_latest_version": "1.1",
    }
    providers = (*registry.PROVIDERS, _NoBuilds(), _WithBuilds())
    monkeypatch.setattr(registry, "PROVIDERS", providers)
    sites = update_downloads.download_sites(game, lc_enabled=True, lc_plus=False)
    # A provider without `builds` is never offered, even with the hook.
    assert [item["site"] for item in sites] == ["f95", "lc", "vndb"]
    assert sites[:2] == [
        {"site": "f95", "version": "1.0", "older": True},
        {"site": "lc", "version": "1.1", "older": False},
    ]
    assert update_downloads.default_download_site(game, sites) == "lc"


def test_download_sites_read_versions_from_state_rows():
    database.init_db()
    game_id = database.add_game(
        "Both",
        "/game",
        "https://f95zone.to/threads/1/",
        lc_url="https://lewdcorner.com/threads/12/",
        lc_mode="on",
    )
    assert game_id is not None
    database.update_game(game_id, {"f95_latest_version": "1.0"})
    game = database.get_game(game_id)
    assert game is not None
    sites = update_downloads.download_sites(game, lc_enabled=True, lc_plus=False)
    assert [(item["site"], item["version"]) for item in sites] == [
        ("f95", "1.0"),
        ("lc", ""),
    ]
    # A Plus-only LC thread without LC Plus offers nothing, as before.
    lc_only = {"lc_url": "https://lewdcorner.com/threads/13/", "latest_site": "lc"}
    assert (
        update_downloads.download_sites(
            lc_only, lc_enabled=True, lc_plus=False, catalog_tier="Premium"
        )
        == []
    )


def test_saved_job_relinks_its_site_even_when_the_default_has_changed(monkeypatch):
    lc_url = "https://lewdcorner.com/threads/12/"
    f95_url = "https://f95zone.to/threads/1/"
    game = {"lc_url": lc_url, "f95_url": f95_url, "lc_mode": "on", "latest_site": "lc"}
    database.init_db()
    monkeypatch.setattr(database, "get_game", lambda _: game)
    reads = []

    def fetch(url, site="f95"):
        reads.append((url, site))
        return _thread(
            [
                {
                    "url": "https://pixeldrain.com/u/" + site,
                    "host": "pixeldrain",
                    "label": "PD",
                    "part": "",
                    "split": False,
                }
            ]
        )

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    service = UpdateDownloads(DownloadManager())
    assert service.get_links(1)["site"] == "lc"
    service.clear(1)
    old_job = _saved_job()
    assert service.relink(old_job)(lambda _: None, None)["url"].endswith("/f95")
    lc_job = _saved_job()
    lc_job.source["site"] = "lc"
    game["latest_site"] = "f95"
    assert service.relink(lc_job)(lambda _: None, None)["url"].endswith("/lc")
    assert reads == [(lc_url, "lc"), (f95_url, "f95"), (lc_url, "lc")]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://f95zone.to/dl/1/?fake", True),
        ("https://lewdcorner.com/masked/out?t=fake", True),
        ("https://buzzheavier.com/share", False),
    ],
)
def test_buzzheavier_requires_a_masked_link(url, expected):
    assert update_downloads._in_app("buzzheavier", url) is expected


@pytest.mark.parametrize(
    ("lc_extension", "message"),
    [
        (
            False,
            "Open a browser with the wLib extension and turn on its LewdCorner switch",
        ),
        (True, "Turn on LewdCorner downloads in the wLib extension settings"),
    ],
)
def test_lc_resolve_without_support_names_the_missing_step(
    monkeypatch, lc_extension, message
):
    import threading

    from core import extension_bridge, scraper
    from core.downloads.transfer import DownloadError

    def resolve(*_args, **_kwargs):
        raise extension_bridge.BridgeUnavailable(
            "no extension with LewdCorner download resolution connected"
        )

    monkeypatch.setattr(scraper, "resolve_download_link", resolve)
    monkeypatch.setattr(
        extension_bridge, "is_available", lambda *, site="f95": lc_extension
    )
    resolver = UpdateDownloads._resolver(
        "https://lewdcorner.com/masked/out?t=fake", "pixeldrain"
    )
    with pytest.raises(DownloadError, match=message):
        _ = resolver(lambda _: None, threading.Event())


def test_get_links_returns_archive_password_and_stores_it_on_links(monkeypatch):
    game = {"id": 1, "title": "Game", "f95_url": "https://f95zone.to/threads/game.1/"}
    monkeypatch.setattr(update_downloads.database, "get_game", lambda _gid: game)
    payload = _thread(
        [
            {
                "url": "https://pixeldrain.com/u/abc123",
                "host": "pixeldrain",
                "label": "PD",
                "part": "",
                "split": False,
            }
        ]
    )
    payload["archive_password"] = "f95zone"
    monkeypatch.setattr(
        update_downloads.scraper,
        "fetch_thread_download_links",
        lambda _url, site="f95": payload,
    )
    service = UpdateDownloads(DownloadManager())
    res = service.get_links(1)
    assert res["success"] is True
    assert res["archive_password"] == "f95zone"
    link_id = res["builds"][0]["mirrors"][0]["link_id"]
    assert service.links[link_id].password == "f95zone"

    payload.pop("archive_password")
    res_empty = service.get_links(1)
    assert res_empty["success"] is True
    assert res_empty["archive_password"] == ""
    link_id2 = res_empty["builds"][0]["mirrors"][0]["link_id"]
    assert service.links[link_id2].password == ""


def test_queue_persists_relinks_and_deletes_archive_password(monkeypatch):
    from core.downloads.queue import (
        DownloadQueue,
        PHASE_DONE,
        PHASE_PREPARED,
        QueueStore,
        WorkerState,
    )

    database.init_db()
    game = {"id": 1, "title": "Game", "f95_url": "https://f95zone.to/threads/game.1/"}
    monkeypatch.setattr(update_downloads.database, "get_game", lambda _gid: game)

    current_password = ["f95zone"]

    def fetch(_url, site="f95"):
        payload = _thread(
            [
                {
                    "url": "https://pixeldrain.com/u/abc123",
                    "host": "pixeldrain",
                    "label": "PD",
                    "part": "",
                    "split": False,
                }
            ]
        )
        payload["archive_password"] = current_password[0]
        return payload

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)

    class _StubWorker:
        kind = "host"

        def __init__(self):
            self.phase = PHASE_PREPARED

        def prepare(self, _job, _context):
            pass

        def start(self, _job, _context):
            pass

        def stop(self, _job, *, remove_partial=False):
            pass

        def remove(self, _job, *, keep_partial=False):
            pass

        def snapshot(self, _job):
            return WorkerState(phase=self.phase)

        def restore(self, _job):
            return True

        def unclaimed(self, _known):
            return []

        def set_speed_share(self, _limit, _limited):
            pass

        def cleanup(self, _jobs):
            pass

    worker = _StubWorker()
    queue = DownloadQueue(
        [worker],
        store=QueueStore(),
        run_thread=False,
        free_space=lambda: 10**12,
    )
    service = UpdateDownloads(DownloadManager(), queue=queue)

    # Start with a password: saved to DB and exposed in public status source.
    links = service.get_links(1)
    link_id = links["builds"][0]["mirrors"][0]["link_id"]
    job = service.start(1, link_id)
    assert job.source["archive_password"] == "f95zone"
    assert queue.status()["jobs"][0]["source"]["archive_password"] == "f95zone"

    # Reload from SQLite: password survives restart.
    reloaded = DownloadQueue(
        [worker],
        store=QueueStore(),
        run_thread=False,
        free_space=lambda: 10**12,
    )
    reloaded.load()
    loaded_job = reloaded._jobs[job.id]
    assert loaded_job.source["archive_password"] == "f95zone"
    assert reloaded.status()["jobs"][0]["source"]["archive_password"] == "f95zone"

    # Library backup and diagnostics never include queued passwords.
    import json
    from core import diagnostics, library_backup

    backup_json = json.dumps(library_backup.build_library_backup())
    assert "f95zone" not in backup_json
    diag_text = diagnostics.build_report(diagnostics.collect_basic("test", ""))
    assert "f95zone" not in diag_text

    # Relink after password change: mirror still matches and password updates.
    service.clear(1)
    current_password[0] = "newpass"
    resolver = service.relink(loaded_job)
    assert resolver(lambda _: None, None)["url"] == "https://pixeldrain.com/u/abc123"
    assert loaded_job.source["archive_password"] == "newpass"

    # Relink after password removed: key is removed and mirror still matches.
    service.clear(1)
    current_password[0] = ""
    resolver = service.relink(loaded_job)
    assert resolver(lambda _: None, None)["url"] == "https://pixeldrain.com/u/abc123"
    assert "archive_password" not in loaded_job.source

    # Removing the job deletes the row and password from the queue store.
    assert reloaded.remove(job.id) is True
    assert database.list_download_jobs() == []

    # Starting with no password omits the key from source.
    service.queue = reloaded
    links_no_pw = service.get_links(1)
    job2 = service.start(1, links_no_pw["builds"][0]["mirrors"][0]["link_id"])
    assert "archive_password" not in job2.source
    assert "archive_password" not in reloaded.status()["jobs"][0]["source"]
    assert reloaded.remove(job2.id) is True
    assert database.list_download_jobs() == []
    _ = PHASE_DONE


def test_mod_mirror_in_browser_adds_a_mod_row_for_an_installed_game(
    monkeypatch, browser_download_api
):
    api, game_id, link_id, _ = browser_download_api
    database.update_game(game_id, {"exe_path": "/games/Wanted/game.exe"})
    monkeypatch.setattr(
        api, "open_in_browser", lambda _url, kind="page": {"success": True}
    )

    result = api.open_mod_download_in_browser(game_id, link_id)

    assert result["success"] is True
    job = api._download_queue.get(result["job_id"])
    assert job.kind == "browser" and job.version == "v2"
    assert job.source["purpose"] == "mod"
    assert job.source["label"] == "Win"
    assert job.source["archive_password"] == "test-password"
    # A mod row does not change the game's version.
    assert database.get_game(game_id)["latest_version"] != "v2"
    # The same build again is refused; the game's own download is not.
    second = api.open_mod_download_in_browser(game_id, link_id)
    assert second["success"] is False
    assert "This mod is already in the downloads" in second["error"]


def test_start_mod_download_saves_the_purpose(monkeypatch, browser_download_api):
    from core.downloads.queue import DownloadQueue

    api, game_id, link_id, response = browser_download_api
    response["builds"][0]["mirrors"][0].update(
        {
            "url": "https://pixeldrain.com/u/demo",
            "host": "pixeldrain",
            "label": "Pixeldrain",
        }
    )
    link_id = api._update_downloads.get_links(game_id)["builds"][0]["mirrors"][0][
        "link_id"
    ]

    class HostWorker:
        kind = "host"

        def __getattr__(self, _name):
            return lambda *_args, **_kwargs: None

    queue = DownloadQueue([HostWorker()], run_thread=False)
    api._download_queue = queue
    api._update_downloads.queue = queue

    result = api.start_mod_download(game_id, link_id)

    assert result["success"] is True, result
    job = queue.get(result["job_id"])
    assert job.source["purpose"] == "mod" and job.version == "v2"
    assert api.start_mod_download(game_id, link_id)["success"] is False
    assert api.start_mod_download("x", link_id)["success"] is False


def _aged(path):
    import os
    import time

    path.write_bytes(b"PK\x03\x04")
    old = time.time() - 25
    os.utime(path, (old, old))


def _mod_row(api, game_id, label):
    return api._download_queue.add(
        "browser", game_id, "Wanted", "1.0", {"purpose": "mod", "label": label}
    )


def test_mod_row_matches_its_build_label(browser_download_api, tmp_path):
    api, game_id, _, _ = browser_download_api
    database.update_setting("downloads_folder", str(tmp_path))
    row = _mod_row(api, game_id, "Walkthrough Mod")
    _aged(tmp_path / "Wanted_Walkthrough_v1.2.zip")

    _ = api.find_download_offers()

    assert row.state == "ready"
    assert row.source["found_path"] == str(tmp_path / "Wanted_Walkthrough_v1.2.zip")


def test_file_named_after_the_game_goes_to_the_game_row(
    browser_download_api, tmp_path, monkeypatch
):
    import os

    api, game_id, _, _ = browser_download_api
    database.update_setting("downloads_folder", str(tmp_path))
    mod_row = _mod_row(api, game_id, "Uncensor Patch")
    game_row = api._download_queue.add("browser", game_id, "Wanted", "1.1", {})
    _aged(tmp_path / "Wanted-1.1-pc.zip")
    reads = []
    listdir = os.listdir

    def count_reads(path):
        if path == str(tmp_path):
            reads.append(path)
        return listdir(path)

    monkeypatch.setattr(os, "listdir", count_reads)

    _ = api.find_download_offers()

    assert reads == [str(tmp_path)]
    assert game_row.state == "ready"
    assert mod_row.state != "ready"
    assert "asked_path" not in mod_row.source and "found_path" not in mod_row.source


def test_mod_label_of_generic_words_asks(browser_download_api, tmp_path):
    api, game_id, _, _ = browser_download_api
    database.update_setting("downloads_folder", str(tmp_path))
    row = _mod_row(api, game_id, "Mod")
    _aged(tmp_path / "WT_mod.zip")

    _ = api.find_download_offers()

    assert row.state != "ready"
    assert row.source["asked_path"] == str(tmp_path / "WT_mod.zip")
    assert row.details["stage"] == "ask"
    assert row.details["candidate"] == "WT_mod.zip"


def test_mod_label_match_rules():
    from core.archive_install import _mod_label_matches

    assert _mod_label_matches("Walkthrough Mod", "Wanted_Walkthrough_v1.2.zip")
    assert _mod_label_matches("Uncensor Patch", "uncensor.7z")
    assert not _mod_label_matches("Uncensor Patch", "Wanted-1.1-pc.zip")
    assert not _mod_label_matches("Mod", "WT_mod.zip")
    assert not _mod_label_matches("PC Patch (all)", "patch.zip")


def _saved_full_job(label, host, mirror, kind="full", section=""):
    from core.downloads.queue import QueueJob

    return QueueJob(
        id="saved",
        kind="host",
        game_id=1,
        state="queued",
        version="v2",
        source={
            "site": "f95",
            "label": label,
            "section": section,
            "platform": "unknown" if label == "Compressed" else "windows",
            "kind": kind,
            "host": host,
            "part": "",
            "mirror": mirror,
            "copy": 0,
        },
    )


def _read_builds(monkeypatch, builds):
    monkeypatch.setattr(
        update_downloads.database,
        "get_game",
        lambda _: {"f95_url": "https://f95zone.to/threads/1/"},
    )
    monkeypatch.setattr(
        update_downloads.scraper,
        "fetch_thread_download_links",
        lambda _: {"success": True, "version": "v2", "builds": builds},
    )


def _build(label, section, platform, kind, url, host="buzzheavier", mirror="BZZHR"):
    return {
        "label": label,
        "section": section,
        "platform": platform,
        "kind": kind,
        "mirrors": [
            {"url": url, "host": host, "label": mirror, "part": "", "split": False}
        ],
    }


def test_saved_job_finds_its_build_after_the_kind_changed(monkeypatch):
    _read_builds(
        monkeypatch,
        [
            _build("Win", "", "windows", "full", "https://buzzheavier.com/full"),
            _build(
                "Compressed",
                "Compressed",
                "unknown",
                "compressed",
                "https://buzzheavier.com/small",
            ),
        ],
    )
    service = UpdateDownloads(DownloadManager())
    resolve = service.relink(
        _saved_full_job("Compressed", "buzzheavier", "BZZHR", section="Compressed"),
        user_action=True,
    )
    assert resolve(lambda _stage: None, None)["url"] == "https://buzzheavier.com/small"
    # Saved before the section was read the same way, too.
    resolve = service.relink(
        _saved_full_job("Compressed", "buzzheavier", "BZZHR"), user_action=True
    )
    assert resolve(lambda _stage: None, None)["url"] == "https://buzzheavier.com/small"


def test_saved_job_finds_its_part_after_the_kind_changed(monkeypatch):
    # wLib 2.0.0 saved "PART 1" as a full build; now it is an episode, and the
    # other parts have the same row label.
    _read_builds(
        monkeypatch,
        [
            _build("Win", "PART 2", "windows", "full", "https://buzzheavier.com/two"),
            _build(
                "Win", "PART 1", "windows", "episode", "https://buzzheavier.com/one"
            ),
        ],
    )
    service = UpdateDownloads(DownloadManager())
    resolve = service.relink(
        _saved_full_job("Win", "buzzheavier", "BZZHR", section="PART 1"),
        user_action=True,
    )
    assert resolve(lambda _stage: None, None)["url"] == "https://buzzheavier.com/one"


def test_saved_job_does_not_fall_back_to_an_old_build(monkeypatch):
    from core.downloads.transfer import DownloadError

    _read_builds(
        monkeypatch,
        [
            _build(
                "Win", "Old versions", "windows", "old", "https://buzzheavier.com/old"
            )
        ],
    )
    service = UpdateDownloads(DownloadManager())
    with pytest.raises(DownloadError, match="Mirror no longer available"):
        _ = service.relink(
            _saved_full_job("Win", "buzzheavier", "BZZHR"), user_action=True
        )
    # A job that saved an old build may still find it in its new section.
    resolve = service.relink(
        _saved_full_job("Win", "buzzheavier", "BZZHR", kind="old", section="v0.4"),
        user_action=True,
    )
    assert resolve(lambda _stage: None, None)["url"] == "https://buzzheavier.com/old"


def test_saved_job_fallback_does_not_guess_between_two_candidates(monkeypatch):
    from core.downloads.transfer import DownloadError

    _read_builds(
        monkeypatch,
        [
            _build(
                "Win", "Season 1", "windows", "episode", "https://buzzheavier.com/s1"
            ),
            _build(
                "Win", "Season 2", "windows", "episode", "https://buzzheavier.com/s2"
            ),
        ],
    )
    service = UpdateDownloads(DownloadManager())
    with pytest.raises(DownloadError, match="more than one such mirror"):
        _ = service.relink(
            _saved_full_job("Win", "buzzheavier", "BZZHR"), user_action=True
        )


def test_browser_pickup_and_install_labels_follow_installation_not_ownership(
    monkeypatch,
):
    from core import database
    from core.api import Api

    api = Api()
    owned_pathless_id = database.add_game(
        "Owned Uninstalled",
        "",
        "https://f95zone.to/threads/owned-dl.7001/",
        version="0.5",
        ownership="owned",
    )
    wish_installed_id = database.add_game(
        "Wishlist Installed",
        "/games/wish-dl/game.exe",
        "https://f95zone.to/threads/wish-dl.7002/",
        version="0.5",
        ownership="wishlist",
    )
    assert owned_pathless_id is not None and wish_installed_id is not None
    database.update_game(wish_installed_id, {"latest_version": "0.6"})

    monkeypatch.setattr(
        update_downloads.scraper,
        "fetch_thread_download_links",
        lambda _url: {
            "success": True,
            "version": "0.9",
            "builds": [
                _build(
                    "Win/Linux",
                    "Download",
                    "windows/linux",
                    "full",
                    "https://gofile.io/d/abc123",
                    host="gofile",
                )
            ],
        },
    )
    monkeypatch.setattr(
        api, "open_in_browser", lambda _url, kind="page": {"success": True}
    )

    # Pathless Owned game: browser pickup row created, latest_version recorded, install label uses Install game (game_wishlisted=True).
    owned_links = api.get_update_download_links(owned_pathless_id)
    assert owned_links["success"] is True
    owned_link_id = owned_links["builds"][0]["mirrors"][0]["link_id"]
    owned_open = api.open_update_download_in_browser(owned_pathless_id, owned_link_id)
    assert owned_open["success"] is True and owned_open.get("job_id")
    assert database.get_game(owned_pathless_id)["latest_version"] == "0.9"
    queue = api.get_download_queue()
    owned_jobs = [j for j in queue["jobs"] if j["game_id"] == owned_pathless_id]
    assert len(owned_jobs) == 1 and owned_jobs[0]["game_wishlisted"] is True

    # Installed Wishlist game: opening in browser adds NO browser pickup row and does not change latest_version.
    wish_links = api.get_update_download_links(wish_installed_id)
    assert wish_links["success"] is True
    wish_link_id = wish_links["builds"][0]["mirrors"][0]["link_id"]
    wish_open = api.open_update_download_in_browser(wish_installed_id, wish_link_id)
    assert wish_open["success"] is True and not wish_open.get("job_id")
    assert database.get_game(wish_installed_id)["latest_version"] == "0.6"
    # Even if a download is queued for an installed Wishlist game, queue reports game_wishlisted=False ("Install update").
    api._download_queue.add("host", wish_installed_id, "Wishlist Installed", "0.9", {})
    queue_after = api.get_download_queue()
    wish_jobs = [j for j in queue_after["jobs"] if j["game_id"] == wish_installed_id]
    assert len(wish_jobs) == 1 and wish_jobs[0]["game_wishlisted"] is False


# --- configure-game-download-sources: one ranking for picker and bulk -------


def _two_forum_game(f95_version="1.2", lc_version="1.2", latest="both"):
    database.init_db()
    database.update_setting("lc_enabled", "1")
    game_id = database.add_game(
        "Both",
        "/game",
        f"https://f95zone.to/threads/game.{next(_FORUM_IDS)}/",
        "1.0",
        lc_url=f"https://lewdcorner.com/threads/{next(_FORUM_IDS)}/",
        lc_mode="on",
    )
    assert game_id is not None
    database.update_game(
        game_id,
        {
            "f95_latest_version": f95_version,
            "lc_latest_version": lc_version,
            "latest_version": lc_version if latest == "lc" else f95_version,
            "latest_site": latest,
        },
    )
    return game_id


_FORUM_IDS = iter(range(5000, 90_000))


def _forum_reads(monkeypatch, **versions):
    reads = []

    def fetch(url, site="f95"):
        reads.append(site)
        return {
            "success": True,
            "version": versions.get(site, "1.2"),
            "builds": [
                {
                    "label": label,
                    "section": "",
                    "platform": platform,
                    "kind": "full",
                    "mirrors": [
                        {
                            "url": f"https://pixeldrain.com/u/{site}{platform}",
                            "host": "pixeldrain",
                            "label": "PD",
                            "part": "",
                            "split": False,
                        },
                        {
                            "url": f"https://mega.nz/folder/{site}",
                            "host": "mega",
                            "label": "MEGA",
                            "part": "",
                            "split": False,
                        },
                    ],
                }
                for label, platform in (("Win", "windows"), ("Mac", "mac"))
            ],
        }

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    return reads


def test_game_order_beats_global_order_and_reads_only_the_chosen_site(monkeypatch):
    game_id = _two_forum_game()
    database.update_setting("download_policy", '{"order":["f95"]}')
    database.update_game(game_id, {"download_policy": {"order": ["lc"]}})
    reads = _forum_reads(monkeypatch)
    service = UpdateDownloads(DownloadManager())
    picker = service.get_links(game_id)
    bulk = service.get_links(game_id, picker=False)
    assert picker["site"] == bulk["site"] == "lc"
    assert picker["ranking"] == bulk["ranking"]
    assert picker["ranking"]["reason_code"] == "game_order"
    assert picker["review"] is None
    # Lazy: only the chosen site's thread is read.
    assert reads == ["lc", "lc"]
    # Platform and mirror rules stay inside the site: every build and mirror
    # comes back, and only a single-file link is downloadable in the app.
    builds = picker["builds"]
    assert [build["platform"] for build in builds] == ["windows", "mac"]
    assert [m["in_app"] for m in builds[0]["mirrors"]] == [True, False]
    # Without a game order, the global order decides.
    database.update_game(game_id, {"download_policy": None})
    assert service.get_links(game_id)["site"] == "f95"


def test_legacy_default_and_a_turned_off_preferred_site(monkeypatch):
    game_id = _two_forum_game("1.1", "1.2", latest="lc")
    _ = _forum_reads(monkeypatch, f95="1.1")
    service = UpdateDownloads(DownloadManager())
    automatic = service.get_links(game_id)
    assert automatic["site"] == "lc"
    assert automatic["ranking"]["reason_code"] == "tracked"
    assert [(s["site"], s["older"], s["review"]) for s in automatic["sites"]] == [
        ("f95", True, "older_version"),
        ("lc", False, ""),
    ]
    database.update_setting("download_policy", '{"order":["lc"]}')
    database.update_setting("sources_off", '["lc"]')
    fallback = service.get_links(game_id)
    assert [s["site"] for s in fallback["sites"]] == ["f95"]
    assert fallback["site"] == "f95"
    assert fallback["review"]["code"] == "older_version"
    assert (
        "LewdCorner is first in your download order, but it is turned off"
        in (fallback["ranking"]["fallback"])
    )
    # Nothing turned LC back on.
    assert database.get_setting("sources_off") == '["lc"]'


def test_queued_job_keeps_its_site_after_the_order_changes(monkeypatch):
    game_id = _two_forum_game()
    database.update_game(game_id, {"download_policy": {"order": ["lc"]}})
    reads = _forum_reads(monkeypatch)
    service = UpdateDownloads(DownloadManager())
    assert service.get_links(game_id)["site"] == "lc"
    service.clear(game_id)
    lc_job = _saved_job()
    lc_job.game_id = game_id
    lc_job.version = "1.2"
    lc_job.source["site"] = "lc"
    database.update_game(game_id, {"download_policy": {"order": ["f95"]}})
    resolve = service.relink(lc_job)
    assert resolve(lambda _: None, None)["url"].endswith("/lcwindows")
    # A job saved before sites existed (restart with a v1 job) stays on F95.
    legacy = _saved_job()
    legacy.game_id = game_id
    legacy.version = "1.2"
    database.update_game(game_id, {"download_policy": {"order": ["lc"]}})
    assert service.relink(legacy)(lambda _: None, None)["url"].endswith("/f95windows")
    assert reads == ["lc", "lc", "f95"]


def test_bulk_batch_gets_one_review_per_game(monkeypatch):
    """A safe game proceeds and an uncertain one carries its reason (Download selected)."""
    safe = _two_forum_game("1.2", "1.2", latest="both")
    uncertain = _two_forum_game("1.2", "1.1", latest="lc")
    database.update_setting("sources_off", '["lc"]')
    _ = _forum_reads(monkeypatch)
    service = UpdateDownloads(DownloadManager())
    first = service.get_links(safe, picker=False)
    second = service.get_links(uncertain, picker=False)
    assert (first["site"], first["review"]) == ("f95", None)
    assert second["site"] == "f95"
    assert second["review"] == {
        "code": "different_version",
        "message": "F95Zone has 1.2, not the tracked version 1.1.",
    }
    assert (
        "LewdCorner has the tracked version, but it is turned off"
        in (second["ranking"]["fallback"])
    )


def test_live_version_change_requires_review_in_picker_and_bulk(monkeypatch):
    gid = _two_forum_game("1.1", "1.1", latest="both")
    _forum_reads(monkeypatch)
    service = UpdateDownloads(DownloadManager())
    for picker in (True, False):
        result = service.get_links(gid, picker=picker)
        assert result["review"]["code"] == "different_version"
        assert result["ranking"]["target_version"] == "1.1"
        assert result["sites"][0]["version"] == "1.2"


def test_a_matching_live_version_clears_the_stored_review(monkeypatch):
    # The LC thread was saved after the last update check: no stored version.
    gid = _two_forum_game("v1.2", "", latest="f95")
    _forum_reads(monkeypatch)
    service = UpdateDownloads(DownloadManager())
    f95 = service.get_links(gid)
    assert [(s["site"], s["review"]) for s in f95["sites"]] == [
        ("f95", ""),
        ("lc", "unknown_version"),
    ]
    lc = service.get_links(gid, "lc")
    assert lc["version"] == "1.2"
    assert lc["review"] is None
    assert [
        (s["site"], s["version"], s["older"], s["review"], s["review_message"])
        for s in lc["sites"]
    ] == [("f95", "v1.2", False, "", ""), ("lc", "1.2", False, "", "")]


def test_a_matching_live_version_corrects_the_reason_of_the_only_site(monkeypatch):
    gid = _two_forum_game("1.2", "", latest="f95")
    database.update_setting("sources_off", '["f95"]')
    _forum_reads(monkeypatch)
    result = UpdateDownloads(DownloadManager()).get_links(gid)
    assert (result["site"], result["review"]) == ("lc", None)
    assert result["ranking"]["reason_code"] == "tracked"
    assert result["ranking"]["reason"] == "LewdCorner has the tracked version 1.2."


@pytest.mark.parametrize("change", ["target", "thread", "tier"])
def test_queue_refuses_changed_source_or_target(monkeypatch, change):
    from core.downloads.transfer import DownloadError
    from unittest.mock import MagicMock

    gid = _two_forum_game()
    _forum_reads(monkeypatch)
    service = UpdateDownloads(DownloadManager())
    service.queue = MagicMock()
    response = service.get_links(gid, "lc")
    link_id = response["builds"][0]["mirrors"][0]["link_id"]
    if change == "target":
        database.update_game(gid, {"latest_version": "1.3"})
    elif change == "thread":
        database.update_game(gid, {"lc_mode": "off"})
    else:
        monkeypatch.setattr(
            update_downloads.game_lookup,
            "lc_thread_entries",
            lambda ids: {ids[0]: {"tier": "premium"}},
        )
        monkeypatch.setattr(database, "lc_plus_effective", lambda: False)
    with pytest.raises(DownloadError, match="Reload the download list"):
        service.start(gid, link_id)
    service.queue.add.assert_not_called()


@pytest.mark.parametrize(
    ("label", "part", "expected"),
    [
        ("Season 3", "Season 2", True),
        ("Season 3", "S3", False),
        # The installed part is unknown, so the file may be another one.
        ("", "Season 2", True),
        ("Season 3", "", False),
    ],
)
def test_the_queue_says_which_downloads_install_another_part(
    browser_download_api, label, part, expected
):
    api, game_id, _, _ = browser_download_api
    database.update_game(
        game_id, {"exe_path": "/games/Wanted/game.exe", "default_target_label": label}
    )
    source = {"game_part": part, "game_part_current": False} if part else {}
    _ = api._download_queue.add("browser", game_id, "Wanted", "v2", source)
    (job,) = api.get_download_queue()["jobs"]
    assert job["installs_part"] is expected


def test_the_part_of_a_build_goes_into_its_download(monkeypatch, browser_download_api):
    api, game_id, _, response = browser_download_api
    response["builds"][0].update(part="Season 2", part_current=False)
    links = api._update_downloads.get_links(game_id)
    assert (links["builds"][0]["part"], links["builds"][0]["part_current"]) == (
        "Season 2",
        False,
    )
    monkeypatch.setattr(
        api, "open_in_browser", lambda _url, kind="page": {"success": True}
    )
    link_id = links["builds"][0]["mirrors"][0]["link_id"]
    result = api.open_update_download_in_browser(game_id, link_id)
    source = api._download_queue.get(result["job_id"]).source
    assert (source["game_part"], source["game_part_current"]) == ("Season 2", False)
    # The piece of a split archive keeps its own key.
    assert source["part"] == ""
