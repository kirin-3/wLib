# SPDX-License-Identifier: GPL-3.0-or-later
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from io import BytesIO
from email.message import Message
import os
import socket
import sys
import json
import threading
import time
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock
from urllib.request import Request, urlopen

import pytest

from conftest import PAIRED_EXTENSION_TOKEN
from core import extension_server as server_module
from core.api import Api


def _make_extension_handler(path, matching_game=None, headers=None):
    handler = server_module.ExtensionRequestHandler.__new__(
        server_module.ExtensionRequestHandler
    )
    handler.path = path
    message_headers = Message()
    # Paired by default (see conftest); a test of the gate sends its own header.
    for key, value in {
        "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
        **(headers or {}),
    }.items():
        message_headers[key] = value
    handler.headers = message_headers
    handler.__dict__["wfile"] = BytesIO()
    handler.send_response = MagicMock()
    handler.send_header = MagicMock()
    handler.end_headers = MagicMock()
    handler._find_matching_game = MagicMock(return_value=matching_game)
    return handler


@pytest.mark.parametrize("extension", ["png", "avif"])
def test_cover_route_is_read_only_without_cors(tmp_path, monkeypatch, extension):
    from core import database, game_covers

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    folder = tmp_path / "covers"
    source = tmp_path / "source.png"
    data = (
        (Path(__file__).parent / "fixtures/playnite/avif/cover.png").read_bytes()
        if extension == "avif"
        else b"\x89PNG\r\n\x1a\nimage"
    )
    source.write_bytes(data)
    name = game_covers.copy_cover_file(source)
    assert name.endswith("." + extension)
    handler = _make_extension_handler(
        "/covers/" + name, headers={"Origin": "https://untrusted.example"}
    )
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    headers = dict(call.args for call in handler.send_header.call_args_list)
    assert headers["Content-Type"] == "image/" + extension
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "immutable" in headers["Cache-Control"]
    assert "Access-Control-Allow-Origin" not in headers
    assert handler.wfile.getvalue() == (folder / name).read_bytes()
    assert handler.wfile.getvalue() == data


def test_cover_route_serves_card_copies(tmp_path, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    folder = tmp_path / "covers" / "cards"
    folder.mkdir(parents=True)
    name = "c" * 32 + ".anim.webp"
    (folder / name).write_bytes(b"RIFFdata")
    handler = _make_extension_handler("/covers/cards/" + name)
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    headers = dict(call.args for call in handler.send_header.call_args_list)
    assert headers["Content-Type"] == "image/webp"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert handler.wfile.getvalue() == b"RIFFdata"


@pytest.mark.parametrize(
    "path",
    [
        "/covers/../wlib.db",
        "/covers/",
        "/covers/" + "b" * 32 + ".jpg",
        "/covers/%2e%2e/wlib.db",
        "/covers/cards/../../wlib.db",
        "/covers/cards/",
        "/covers/cards/" + "b" * 32 + ".still.webp",
        "/covers/cards/" + "b" * 32 + ".still.png",
        "/covers/cards/" + "b" * 32 + ".gif",
    ],
)
def test_cover_route_rejects_invalid_names(path):
    handler = _make_extension_handler(path)
    handler.send_error = MagicMock()
    handler.do_GET()
    handler.send_error.assert_called_once_with(404)


def test_dropbox_callback_without_origin(monkeypatch):
    handler = _make_extension_handler("/dropbox/callback?code=one&state=two")
    handler.server = MagicMock()
    callback = handler.server.sync_api.complete_dropbox_callback
    callback.return_value = {"success": True}
    handler.do_GET()
    callback.assert_called_once_with("one", "two")
    handler.send_response.assert_called_once_with(200)
    assert b"You can close this tab" in handler.wfile.getvalue()


@pytest.mark.parametrize(
    "path,method,label",
    [
        ("/dropbox/callback", "complete_dropbox_callback", "Dropbox"),
        ("/gdrive/callback", "complete_gdrive_callback", "Google Drive"),
    ],
)
@pytest.mark.parametrize("success,status", [(True, 200), (False, 400)])
def test_sync_oauth_callbacks_over_http(path, method, label, success, status):
    server = server_module.ExtensionServer(
        ("127.0.0.1", 0), server_module.ExtensionRequestHandler
    )
    server.sync_api = MagicMock()
    getattr(server.sync_api, method).return_value = {"success": success}
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    connection = HTTPConnection(*server.server_address, timeout=3)
    try:
        connection.request(
            "GET", f"{path}?code=one&state=two", headers={"Host": "localhost:8183"}
        )
        response = connection.getresponse()
        page = response.read().decode()
        assert response.status == status
        assert response.getheader("Content-Security-Policy") == "default-src 'none'"
        assert (f"{label} connected" in page) is success
        assert (f"{label} sign-in failed" in page) is not success
        getattr(server.sync_api, method).assert_called_once_with("one", "two")
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_dropbox_callback_origin_rules_unchanged():
    handler = _make_extension_handler(
        "/dropbox/callback?code=one&state=two",
        headers={"Origin": "https://untrusted.example"},
    )
    handler.server = MagicMock()
    handler.do_GET()
    handler.send_response.assert_called_once_with(403)
    handler.server.sync_api.complete_dropbox_callback.assert_not_called()


def test_extension_check_payload_includes_play_status_for_matches():
    handler = _make_extension_handler(
        "/api/check?url=https://f95zone.to/threads/demo.123/",
        matching_game={
            "id": 1,
            "title": "Demo",
            "f95_url": "https://f95zone.to/threads/demo.123/",
            "play_status": "Playing",
            "exe_path": "/tmp/demo.sh",
        },
    )

    handler.do_GET()

    response_body = cast(BytesIO, handler.wfile).getvalue().decode("utf-8")

    assert json.loads(response_body) == {
        "exists": True,
        "playStatus": "Playing",
        "playStatusLabel": "Playing",
        "wishlisted": False,
        "gameId": 1,
        "app_version": server_module.APP_VERSION,
    }


def test_extension_check_reports_wishlisted_for_empty_executable():
    handler = _make_extension_handler(
        "/api/check?url=https://f95zone.to/threads/demo.123/",
        matching_game={"exe_path": "  "},
    )
    handler.do_GET()
    assert json.loads(handler.wfile.getvalue()) == {
        "exists": True,
        "wishlisted": True,
        "app_version": server_module.APP_VERSION,
    }


def test_extension_check_reports_ownership_separately_from_executable():
    url = "https://f95zone.to/threads/demo.123/"
    # Owned without a local path: in library, not wishlisted.
    owned_handler = _make_extension_handler(
        f"/api/check?url={url}",
        matching_game={
            "id": 5,
            "f95_url": url,
            "exe_path": "",
            "ownership": "owned",
            "play_status": "Completed",
        },
    )
    owned_handler.do_GET()
    assert json.loads(owned_handler.wfile.getvalue()) == {
        "exists": True,
        "playStatus": "Completed",
        "playStatusLabel": "Finished",
        "wishlisted": False,
        "gameId": 5,
        "app_version": server_module.APP_VERSION,
    }

    # Installed game explicitly marked Wishlist: reported as wishlisted.
    wish_handler = _make_extension_handler(
        f"/api/check?url={url}",
        matching_game={
            "id": 6,
            "f95_url": url,
            "exe_path": "/games/demo/game.exe",
            "ownership": "wishlist",
        },
    )
    wish_handler.do_GET()
    assert json.loads(wish_handler.wfile.getvalue()) == {
        "exists": True,
        "wishlisted": True,
        "gameId": 6,
        "app_version": server_module.APP_VERSION,
    }

    # Configured missing file on an Owned game: still not wishlisted.
    missing_handler = _make_extension_handler(
        f"/api/check?url={url}",
        matching_game={
            "id": 7,
            "f95_url": url,
            "exe_path": "/disconnected-drive/missing.exe",
            "ownership": "owned",
        },
    )
    missing_handler.do_GET()
    assert json.loads(missing_handler.wfile.getvalue()) == {
        "exists": True,
        "wishlisted": False,
        "gameId": 7,
        "app_version": server_module.APP_VERSION,
    }


@pytest.mark.parametrize(
    ("ownership", "stored", "label"),
    [
        ("owned", "Backlog", "Backlog"),
        ("wishlist", "Plan to Play", "Plan to play"),
        ("wishlist", "Completed", "Finished"),
    ],
)
def test_extension_check_sends_the_shown_status_name(ownership, stored, label):
    url = "https://f95zone.to/threads/demo.123/"
    handler = _make_extension_handler(
        f"/api/check?url={url}",
        matching_game={
            "id": 8,
            "f95_url": url,
            "ownership": ownership,
            "play_status": stored,
        },
    )
    handler.do_GET()
    body = json.loads(handler.wfile.getvalue())
    assert (body["playStatus"], body["playStatusLabel"]) == (stored, label)
    assert body["wishlisted"] is (ownership == "wishlist")


def test_extension_check_payload_omits_play_status_for_missing_matches():
    handler = _make_extension_handler(
        "/api/check?url=https://f95zone.to/threads/demo.123/",
        matching_game=None,
    )

    handler.do_GET()

    response_body = cast(BytesIO, handler.wfile).getvalue().decode("utf-8")

    assert json.loads(response_body) == {
        "exists": False,
        "app_version": server_module.APP_VERSION,
    }


def _mock_startup_sync(monkeypatch, status):
    sync_api = MagicMock()
    sync_api.get_startup_extension_sync_status.return_value = status
    monkeypatch.setattr(server_module, "api_ref", sync_api)
    return sync_api


def test_extension_check_includes_app_and_extension_versions(monkeypatch):
    _mock_startup_sync(monkeypatch, {"success": True, "installed_version": "1.0.11"})
    handler = _make_extension_handler(
        "/api/check?url=https://f95zone.to/threads/demo.123/",
        matching_game={
            "id": 1,
            "title": "Demo",
            "f95_url": "https://f95zone.to/threads/demo.123/",
            "play_status": "Playing",
            "exe_path": "/tmp/demo.sh",
        },
    )

    handler.do_GET()

    assert json.loads(cast(BytesIO, handler.wfile).getvalue().decode("utf-8")) == {
        "exists": True,
        "playStatus": "Playing",
        "playStatusLabel": "Playing",
        "wishlisted": False,
        "gameId": 1,
        "app_version": server_module.APP_VERSION,
        "extension_version": "1.0.11",
    }


def test_extension_check_without_url_still_reports_versions(monkeypatch):
    _mock_startup_sync(monkeypatch, {"success": True, "installed_version": "1.0.11"})
    handler = _make_extension_handler("/api/check")

    handler.do_GET()

    assert json.loads(cast(BytesIO, handler.wfile).getvalue().decode("utf-8")) == {
        "exists": False,
        "app_version": server_module.APP_VERSION,
        "extension_version": "1.0.11",
    }


def test_extension_check_reports_versions_on_lookup_error(monkeypatch):
    _mock_startup_sync(monkeypatch, {"success": True, "installed_version": "1.0.11"})
    handler = _make_extension_handler(
        "/api/check?url=https://f95zone.to/threads/demo.123/"
    )
    handler._find_matching_game = MagicMock(side_effect=RuntimeError("db down"))

    handler.do_GET()

    assert json.loads(cast(BytesIO, handler.wfile).getvalue().decode("utf-8")) == {
        "exists": False,
        "app_version": server_module.APP_VERSION,
        "extension_version": "1.0.11",
    }


@pytest.mark.parametrize(
    "status",
    [
        {"success": False, "error": "sync failed"},
        {"success": True, "installed_version": ""},
        {"success": True},
    ],
)
def test_extension_check_omits_extension_version_when_sync_failed(monkeypatch, status):
    _mock_startup_sync(monkeypatch, status)
    handler = _make_extension_handler(
        "/api/check?url=https://f95zone.to/threads/demo.123/",
        matching_game={"exe_path": "  "},
    )

    handler.do_GET()

    payload = json.loads(cast(BytesIO, handler.wfile).getvalue().decode("utf-8"))
    assert payload["app_version"] == server_module.APP_VERSION
    assert "extension_version" not in payload


@pytest.fixture
def extension_server(tmp_path, monkeypatch):
    from core import database

    # Requests resolve links against the library, so never touch the real one.
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "extension.db"))
    database.init_db()
    server = server_module.ThreadingHTTPServer(
        ("127.0.0.1", 0), server_module.ExtensionRequestHandler
    )
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/check?url=https://f95zone.to/threads/demo.123/"),
        ("POST", "/api/add"),
        ("OPTIONS", "/api/add"),
    ],
)
@pytest.mark.parametrize(
    "hosts,origin,dev_mode,status",
    [
        (("localhost:8183",), None, False, 200),
        (("127.0.0.1:8183",), None, False, 200),
        (("LOCALHOST:8183",), "chrome-extension://wlib", False, 200),
        (("localhost:8183",), "moz-extension://wlib", False, 200),
        (("localhost:8183",), "http://localhost:5173", True, 200),
        (("localhost:8183",), "http://localhost:5173", False, 403),
        (("localhost:8183",), "https://example.com", True, 403),
        (("example.com:8183",), None, False, 403),
        (("example.com:8183",), "chrome-extension://wlib", False, 403),
        (("localhost",), None, False, 403),
        (("localhost:8184",), None, True, 403),
        ((), None, False, 403),
        (("localhost:8183", "example.com:8183"), None, False, 403),
    ],
)
def test_extension_request_validates_host_and_origin(
    monkeypatch,
    extension_server,
    posted_events,
    method,
    path,
    hosts,
    origin,
    dev_mode,
    status,
):
    lookup = MagicMock(return_value={"play_status": "Playing"})
    window = MagicMock()
    monkeypatch.setattr(
        server_module.ExtensionRequestHandler, "_find_matching_game", lookup
    )
    monkeypatch.setattr(server_module, "window_ref", window)
    monkeypatch.setattr(server_module, "DEV_MODE", dev_mode)
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        connection.putrequest(method, path, skip_host=True)
        for host in hosts:
            connection.putheader("Host", host)
        if origin is not None:
            connection.putheader("Origin", origin)
        connection.putheader("X-wLib-Extension", PAIRED_EXTENSION_TOKEN)
        request_body = json.dumps(
            {"title": "Game", "url": "https://f95zone.to/threads/123/"}
        ).encode()
        connection.putheader("Content-Length", str(len(request_body)))
        connection.endheaders(request_body)
        response = connection.getresponse()
        body = response.read()
        assert response.status == status
        if status == 403:
            assert json.loads(body)["success"] is False
            assert response.getheader("Access-Control-Allow-Origin") is None
            lookup.assert_not_called()
            assert posted_events == []
        else:
            assert response.getheader("Access-Control-Allow-Origin") == origin
    finally:
        connection.close()


@pytest.mark.parametrize(
    "headers,status",
    [
        ({}, 403),  # what <img src="http://127.0.0.1:8183/api/open?..."> sends
        # An extension Origin or the bare header is not enough to open a game.
        ({"X-wLib-Extension": "1"}, 403),
        ({"Origin": "chrome-extension://wlib"}, 403),
        ({"X-wLib-Extension": "b" * 64}, 403),
        ({"X-wLib-Extension": PAIRED_EXTENSION_TOKEN}, 200),
        (
            {
                "Origin": "chrome-extension://wlib",
                "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
            },
            200,
        ),
    ],
)
def test_extension_open_requires_extension_origin_or_header(
    monkeypatch, extension_server, posted_events, headers, status
):
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    monkeypatch.setattr(
        server_module.ExtensionRequestHandler,
        "_find_matching_game",
        lambda _self, _url: None,
    )
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        connection.request(
            "GET",
            "/api/open?url=https://f95zone.to/threads/demo.123/",
            headers={"Host": "localhost:8183", **headers},
        )
        response = connection.getresponse()
        _ = response.read()
        assert response.status == status
        opened = any(name == "wlib-extension-open" for name, _detail in posted_events)
        assert opened is (status == 200)
    finally:
        connection.close()


@pytest.mark.parametrize(
    "window,content_length,status",
    [
        (MagicMock(), "abc", 400),
        (MagicMock(), "-1", 400),
        (None, "2", 503),
    ],
)
def test_extension_add_always_replies_with_failure(
    monkeypatch, extension_server, window, content_length, status
):
    monkeypatch.setattr(server_module, "window_ref", window)
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        connection.putrequest("POST", "/api/add", skip_host=True)
        connection.putheader("Host", "localhost:8183")
        connection.putheader("X-wLib-Extension", PAIRED_EXTENSION_TOKEN)
        connection.putheader("Content-Length", content_length)
        # No body when the length is invalid: the server can't read it, and
        # unread data makes Windows reset the connection before the reply.
        connection.endheaders(b"{}" if content_length == "2" else None)
        response = connection.getresponse()
        assert response.status == status
        assert json.loads(response.read())["success"] is False
    finally:
        connection.close()


def test_extension_wishlist_saves_without_executable_and_rejects_duplicate(
    monkeypatch, tmp_path, extension_server, posted_events
):
    from core.database import get_all_games

    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wishlist.db"))
    api = Api()
    assert api.create_collection("Inbox")["success"]
    assert api.save_settings({"new_game_collection": "Inbox"})["success"]
    monkeypatch.setattr(
        api.scraper, "get_thread_metadata", lambda *_args: {"success": False}
    )
    monkeypatch.setattr(server_module, "api_ref", api)
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    body = json.dumps(
        {
            "title": "Wishlist demo",
            "url": "https://f95zone.to/threads/wishlist.555/",
            "version": "1.0",
            "coverImage": "https://example.com/cover.jpg",
            "tags": "sandbox",
            "rating": "4",
            "developer": "Studio",
            "engine": "Ren'Py",
        }
    )

    def send():
        connection = HTTPConnection(*extension_server.server_address, timeout=3)
        try:
            connection.request(
                "POST",
                "/api/wishlist",
                body,
                headers={
                    "Host": "localhost:8183",
                    "Origin": "chrome-extension://wlib",
                    "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
                },
            )
            reply = connection.getresponse()
            return reply.status, json.loads(reply.read())
        finally:
            connection.close()

    status, payload = send()
    assert status == 200 and payload["success"] is True
    game = get_all_games()[0]
    assert game["title"] == "Wishlist demo"
    assert game["exe_path"] == ""
    assert game["engine"] == "Ren'Py"
    assert game["tags"] == "sandbox"
    assert game["collections"] == ["Inbox"]
    assert ("wlib-refresh-library", None) in posted_events

    status, payload = send()
    assert status == 409 and payload["error_code"] == "duplicate_url"
    assert len(get_all_games()) == 1


@pytest.mark.parametrize(
    ("origin", "oversized", "expected_status"),
    [
        ("https://example.com", False, 403),
        ("chrome-extension://wlib", True, 413),
    ],
)
def test_extension_wishlist_rejects_web_origin_and_oversized_body(
    monkeypatch, extension_server, origin, oversized, expected_status
):
    api = MagicMock()
    monkeypatch.setattr(server_module, "api_ref", api)
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        connection.putrequest("POST", "/api/wishlist", skip_host=True)
        connection.putheader("Host", "localhost:8183")
        connection.putheader("Origin", origin)
        connection.putheader("X-wLib-Extension", PAIRED_EXTENSION_TOKEN)
        connection.putheader(
            "Content-Length",
            str(server_module.MAX_EXTENSION_BODY_BYTES + 1) if oversized else "2",
        )
        # The oversized body is sent in full, as a browser would, so the reply
        # must arrive as a 413 rather than a connection reset.
        connection.endheaders(
            b"{}"
            if not oversized
            else b" " * (server_module.MAX_EXTENSION_BODY_BYTES + 1)
        )
        reply = connection.getresponse()
        assert reply.status == expected_status
        body = json.loads(reply.read())
        assert body["success"] is False
        if oversized:
            assert body["error"] == "Request body is too large"
            assert reply.getheader("Access-Control-Allow-Origin") == origin
        api.add_game.assert_not_called()
    finally:
        connection.close()


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "", "url": "https://f95zone.to/threads/demo.1/"},
        {"title": "Demo", "url": ""},
        {"title": "Demo", "url": "https://example.com/threads/demo.1/"},
    ],
)
def test_extension_wishlist_requires_title_and_thread_url(
    monkeypatch, extension_server, payload
):
    api = MagicMock()
    monkeypatch.setattr(server_module, "api_ref", api)
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        connection.request(
            "POST",
            "/api/wishlist",
            json.dumps(payload),
            headers={
                "Host": "localhost:8183",
                "Origin": "chrome-extension://wlib",
                "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
            },
        )
        reply = connection.getresponse()
        assert reply.status == 400
        assert json.loads(reply.read())["success"] is False
        api.add_game.assert_not_called()
    finally:
        connection.close()


def test_extension_check_remains_responsive_while_open_waits(
    monkeypatch, extension_server
):
    evaluating = threading.Event()
    release = threading.Event()

    def post_event(_name, _detail=None):
        # Hold the open request inside its handler.
        evaluating.set()
        assert release.wait(5)

    monkeypatch.setattr(server_module.ui_events, "post_event", post_event)
    monkeypatch.setattr(server_module, "window_ref", MagicMock())
    monkeypatch.setattr(
        server_module.ExtensionRequestHandler,
        "_find_matching_game",
        lambda _self, _url: None,
    )

    def request(path):
        address, port = extension_server.server_address
        with urlopen(
            Request(
                f"http://{address}:{port}{path}",
                headers={
                    "Host": "localhost:8183",
                    "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
                },
            ),
            timeout=3,
        ) as response:
            return json.loads(response.read())

    with ThreadPoolExecutor(max_workers=1) as executor:
        pending_open = executor.submit(
            request, "/api/open?url=https://f95zone.to/threads/demo.123/"
        )
        try:
            assert evaluating.wait(3)
            assert request("/api/check?url=__ping__") == {
                "exists": False,
                "app_version": server_module.APP_VERSION,
            }
        finally:
            release.set()
        assert pending_open.result(timeout=3) == {"success": True}


def test_bind_extension_server_uses_threaded_loopback_server(monkeypatch):
    server_factory = MagicMock()
    monkeypatch.setattr(server_module, "ExtensionServer", server_factory)

    assert server_module.bind_extension_server() is server_factory.return_value
    server_factory.assert_called_once_with(
        ("127.0.0.1", 8183), server_module.ExtensionRequestHandler
    )


def test_second_instance_cannot_share_the_extension_port():
    first = server_module.ExtensionServer(
        ("127.0.0.1", 0), server_module.ExtensionRequestHandler
    )
    try:
        with pytest.raises(OSError):
            server_module.ExtensionServer(
                first.server_address, server_module.ExtensionRequestHandler
            )
    finally:
        first.server_close()


@pytest.mark.parametrize("path", ["/api/checkpoint", "/api/check-evil", "/api/openx"])
def test_extension_get_rejects_prefix_squat_paths(
    monkeypatch, extension_server, posted_events, path
):
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    monkeypatch.setattr(
        server_module.ExtensionRequestHandler,
        "_find_matching_game",
        lambda _s, _u: None,
    )
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        connection.request(
            "GET",
            f"{path}?url=https://f95zone.to/threads/demo.123/",
            headers={
                "Host": "localhost:8183",
                "Origin": "chrome-extension://wlib",
                "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
            },
        )
        response = connection.getresponse()
        _ = response.read()
        assert response.status == 404
        assert posted_events == []
    finally:
        connection.close()


def test_extension_handler_times_out_slow_clients():
    assert server_module.ExtensionRequestHandler.timeout == 10


def _bridge_request(
    server,
    *,
    origin=None,
    host="localhost:8183",
    upgrade=True,
    token=PAIRED_EXTENSION_TOKEN,
):
    connection = HTTPConnection(*server.server_address, timeout=3)
    try:
        connection.putrequest("GET", f"/api/bridge?token={token}", skip_host=True)
        connection.putheader("Host", host)
        if origin is not None:
            connection.putheader("Origin", origin)
        if upgrade:
            connection.putheader("Upgrade", "websocket")
            connection.putheader("Connection", "Upgrade")
            connection.putheader("Sec-WebSocket-Key", "dGhlIHNhbXBsZSBub25jZQ==")
            connection.putheader("Sec-WebSocket-Version", "13")
        connection.endheaders()
        response = connection.getresponse()
        body = response.read()
        accept = response.getheader("Sec-WebSocket-Accept")
        return response.status, body, accept
    finally:
        connection.close()


def test_bridge_upgrades_for_extension_origin(extension_server, monkeypatch):
    served = {}
    served_event = threading.Event()

    def fake_serve(sock, rfile, wfile, pairing_id=""):
        served["timeout"] = sock.gettimeout()
        served_event.set()
        # Close immediately so the handler thread exits; the 101 was sent.
        try:
            sock.shutdown(2)
        except OSError:
            pass

    monkeypatch.setattr("core.extension_bridge.serve_bridge_connection", fake_serve)
    status, _body, accept = _bridge_request(
        extension_server, origin="chrome-extension://wlib"
    )
    assert status == 101
    assert accept == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    # The 101 reaches the client before the handler thread calls the bridge.
    assert served_event.wait(5)
    assert served.get("timeout") == 60


def test_bridge_upgrades_for_firefox_origin(extension_server, monkeypatch):
    monkeypatch.setattr(
        "core.extension_bridge.serve_bridge_connection",
        lambda *_args, **_kwargs: None,
    )
    status, _body, _accept = _bridge_request(
        extension_server, origin="moz-extension://wlib"
    )
    assert status == 101


def test_bridge_handshake_uses_http_1_1_status_line(extension_server, monkeypatch):
    monkeypatch.setattr(
        "core.extension_bridge.serve_bridge_connection",
        lambda *_args, **_kwargs: None,
    )
    with socket.create_connection(extension_server.server_address, timeout=3) as sock:
        sock.sendall(
            b"GET /api/bridge?token="
            + PAIRED_EXTENSION_TOKEN.encode()
            + b" HTTP/1.1\r\n"
            b"Host: localhost:8183\r\n"
            b"Origin: moz-extension://wlib\r\n"
            b"Upgrade: websocket\r\n"
            b"Connection: keep-alive, Upgrade\r\n"
            b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
            b"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        status_line = sock.makefile("rb").readline()
    # Firefox rejects a WebSocket handshake answered with HTTP/1.0.
    assert status_line == b"HTTP/1.1 101 Switching Protocols\r\n"


def test_bridge_rejects_web_origin(extension_server):
    status, body, _accept = _bridge_request(
        extension_server, origin="https://example.com"
    )
    assert status == 403
    assert json.loads(body)["success"] is False


def test_bridge_rejects_missing_origin(extension_server):
    status, body, _accept = _bridge_request(extension_server, origin=None)
    assert status == 403
    assert json.loads(body)["success"] is False


def test_bridge_rejects_missing_upgrade(extension_server):
    status, _body, _accept = _bridge_request(
        extension_server, origin="chrome-extension://wlib", upgrade=False
    )
    assert status == 400


def test_bridge_rejects_bad_host(extension_server):
    status, body, _accept = _bridge_request(
        extension_server,
        origin="chrome-extension://wlib",
        host="attacker.test:8183",
    )
    assert status == 403
    assert json.loads(body)["success"] is False


def test_store_page_wishlist_check_open_and_thread_links(
    monkeypatch, tmp_path, extension_server, posted_events
):
    from urllib.parse import urlencode
    from core.api import Api
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "links.db"))
    database.init_db()
    api = Api()
    monkeypatch.setattr(api, "_fetch_added_game_metadata", lambda *_: None)
    monkeypatch.setattr(server_module, "api_ref", api)
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    headers = {
        "Host": "localhost:8183",
        "Origin": "chrome-extension://wlib",
        "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
    }
    page = "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"
    payload = {"title": "Work", "pageUrl": page, "links": [{"url": page}]}
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        connection.request("POST", "/api/wishlist", json.dumps(payload), headers)
        response = connection.getresponse()
        assert response.status == 200
        game_id = json.loads(response.read())["id"]
        connection.request(
            "GET", "/api/check?" + urlencode({"url": page}), headers=headers
        )
        response = connection.getresponse()
        checked = json.loads(response.read())
        assert (
            checked["exists"] and checked["gameId"] == game_id and checked["wishlisted"]
        )
        connection.request(
            "GET", "/api/open?" + urlencode({"url": page}), headers=headers
        )
        response = connection.getresponse()
        assert json.loads(response.read())["gameId"] == game_id
        assert posted_events[-1] == (
            "wlib-extension-open",
            {"url": posted_events[-1][1]["url"], "gameId": game_id},
        )
        connection.request("POST", "/api/wishlist", json.dumps(payload), headers)
        response = connection.getresponse()
        assert response.status == 409
        response.read()
        connection.request(
            "GET",
            "/api/check?"
            + urlencode(
                {"url": "https://f95zone.to/threads/123/", "id": "dlsite:RJ123"}
            ),
            headers=headers,
        )
        response = connection.getresponse()
        assert json.loads(response.read())["canAttachThread"]
        assert not database.get_game(game_id)["f95_url"]
        payload["url"] = "https://f95zone.to/threads/123/"
        payload["pageUrl"] = payload["url"]
        connection.request("POST", "/api/wishlist", json.dumps(payload), headers)
        response = connection.getresponse()
        assert response.status == 409
        assert json.loads(response.read())["attached"]
        assert len(database.get_all_games()) == 1
        connection.request(
            "POST",
            "/api/thread-links",
            json.dumps(
                {"url": payload["url"], "links": [{"url": "https://vndb.org/v1"}]}
            ),
            headers,
        )
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        assert {link["source"] for link in database.get_game_links(game_id)} == {
            "dlsite",
            "vndb",
        }
        connection.request(
            "POST",
            "/api/thread-links",
            "{}",
            {"Host": "localhost:8183", "Origin": "https://foreign.example"},
        )
        response = connection.getresponse()
        assert response.status == 403
        response.read()
    finally:
        connection.close()


def test_wishlist_second_f95_thread_with_a_shared_itch_link(
    monkeypatch, extension_server
):
    from core import database

    api = Api()
    monkeypatch.setattr(api, "_fetch_added_game_metadata", lambda *_: None)
    monkeypatch.setattr(server_module, "api_ref", api)
    first = database.add_game("First", "", "https://f95zone.to/threads/100/")
    links = [{"url": "https://dev.itch.io/game-a"}]
    database.replace_game_links(first, "f95_post", links)
    thread = "https://f95zone.to/threads/200/"
    headers = {
        "Host": "localhost:8183",
        "Origin": "chrome-extension://wlib",
        "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
    }
    payload = {"title": "Second", "url": thread, "links": links}
    with closing(HTTPConnection(*extension_server.server_address, timeout=3)) as conn:
        conn.request("POST", "/api/wishlist", json.dumps(payload), headers)
        response = conn.getresponse()
        result = json.loads(response.read())

    assert response.status == 200 and result["success"], result
    assert result["id"] != first
    assert database.get_game(result["id"])["f95_url"] == thread
    assert database.get_game_links(result["id"]) == database.get_game_links(first)
    assert len(database.get_all_games()) == 2


def test_check_shared_itch_page_and_distinct_f95_threads(extension_server):
    from urllib.parse import urlencode

    from core import database

    f95 = "https://f95zone.to/threads/"
    itch = "https://dev.itch.io/game-a"
    links = [{"url": itch}]
    first = database.add_game("First", "", f95 + "100/")
    database.replace_game_links(first, "f95_post", links)
    headers = {
        "Host": "localhost:8183",
        "Origin": "chrome-extension://wlib",
        "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
    }
    with closing(HTTPConnection(*extension_server.server_address, timeout=3)) as conn:
        params = urlencode({"url": f95 + "200/", "id": "itch:dev/game-a"})
        conn.request("GET", "/api/check?" + params, headers=headers)
        response = conn.getresponse()
        assert response.status == 200
        result = json.loads(response.read())
        assert result["exists"] is False and "gameId" not in result

        second = database.add_game("Second", "", f95 + "200/")
        database.replace_game_links(second, "f95_post", links)
        conn.request("GET", "/api/check?" + urlencode({"url": itch}), headers=headers)
        response = conn.getresponse()
        assert response.status == 200
        result = json.loads(response.read())
        assert result["exists"] is True and result["gameId"] in (first, second)


def test_dlsite_wishlist_uses_english_catalog_and_keeps_japanese_original_title(
    monkeypatch, tmp_path, extension_server
):
    import sqlite3

    from catalog_server.store import CATALOG_SCHEMA
    from core import database
    from core.api import Api

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    conn = sqlite3.connect(tmp_path / "catalog.db")
    conn.executescript(CATALOG_SCHEMA)
    conn.executemany(
        "INSERT INTO dlsite_works (product_id, title, title_en, circle, circle_en, "
        "genres, genres_en, url, first_seen, last_seen) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '')",
        [
            (
                "RJ01609862",
                "なつまじょ！ -二人の魔女と真夏の田舎生活-",
                "Summer Witches! ~Midsummer Country Life with Two Witches~",
                "湯宮の森",
                "Yumiyanomori",
                '["既婚者", "人妻"]',
                '["Married Person", "Married Woman"]',
                "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html",
            ),
            (
                "RJ01609863",
                "日本語タイトル",
                None,
                "日本語サークル",
                None,
                '["巫女"]',
                '["Shrine Maiden"]',
                "https://www.dlsite.com/maniax/work/=/product_id/RJ01609863.html",
            ),
        ],
    )
    conn.commit()
    conn.close()

    api = Api()
    monkeypatch.setattr(api, "_fetch_added_game_metadata", lambda *_: None)
    monkeypatch.setattr(server_module, "api_ref", api)
    monkeypatch.setattr(server_module, "window_ref", MagicMock())
    headers = {
        "Host": "localhost:8183",
        "Origin": "chrome-extension://wlib",
        "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
    }
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        page_en = "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html"
        connection.request(
            "POST",
            "/api/wishlist",
            json.dumps(
                {
                    "title": "Page fallback",
                    "pageUrl": page_en,
                    "links": [{"url": page_en}],
                }
            ),
            headers,
        )
        response = connection.getresponse()
        assert response.status == 200
        en_id = json.loads(response.read())["id"]
        saved_en = database.get_game(en_id)
        assert saved_en is not None
        assert (
            saved_en["title"]
            == "Summer Witches! ~Midsummer Country Life with Two Witches~"
        )
        assert saved_en["developer"] == "Yumiyanomori"
        assert saved_en["tags"] == "Married Person, Married Woman"
        assert saved_en["original_title"] == "なつまじょ！ -二人の魔女と真夏の田舎生活-"

        page_jp = "https://www.dlsite.com/maniax/work/=/product_id/RJ01609863.html"
        connection.request(
            "POST",
            "/api/wishlist",
            json.dumps(
                {
                    "title": "Page fallback",
                    "pageUrl": page_jp,
                    "links": [{"url": page_jp}],
                }
            ),
            headers,
        )
        response = connection.getresponse()
        assert response.status == 200
        jp_id = json.loads(response.read())["id"]
        saved_jp = database.get_game(jp_id)
        assert saved_jp is not None
        assert saved_jp["title"] == "日本語タイトル"
        assert saved_jp["developer"] == "日本語サークル"
        assert saved_jp["tags"] == "Shrine Maiden"
        assert saved_jp["original_title"] == ""
    finally:
        connection.close()


def test_wishlist_waits_for_startup_database(monkeypatch, extension_server, tmp_path):
    from core import database

    # The app serves this port before Api() has run init_db(). A wishlist call
    # in that window must get the documented 503, not a raw SQLite error from
    # resolving the payload's store links against a schema-less database.
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "not-initialized.db"))
    monkeypatch.setattr(server_module, "api_ref", None)
    monkeypatch.setattr(server_module, "DATABASE_READY_TIMEOUT", 0.05)
    extension_server.database_ready = threading.Event()
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        connection.request(
            "POST",
            "/api/wishlist",
            json.dumps(
                {
                    "title": "Wishlist demo",
                    "url": "https://f95zone.to/threads/wishlist.555/",
                }
            ),
            headers={
                "Host": "localhost:8183",
                "Origin": "chrome-extension://wlib",
                "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
            },
        )
        response = connection.getresponse()
        assert response.status == 503
        assert json.loads(response.read()) == {
            "success": False,
            "error": "Application is not ready",
        }
    finally:
        connection.close()


def test_database_endpoints_wait_until_startup_has_run_init_db(
    monkeypatch, extension_server
):
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", None)
    monkeypatch.setattr(server_module, "DATABASE_READY_TIMEOUT", 0.05)
    ready = threading.Event()
    extension_server.database_ready = ready
    find_calls: list[object] = []
    monkeypatch.setattr(
        server_module.ExtensionRequestHandler,
        "_build_check_payload",
        lambda _s, url, _ids: find_calls.append(url) or {"exists": False},
    )
    headers = {
        "Host": "localhost:8183",
        "Origin": "chrome-extension://wlib",
        "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
    }
    links = json.dumps({"url": "https://f95zone.to/threads/123/", "links": []})
    connection = HTTPConnection(*extension_server.server_address, timeout=3)
    try:
        # The instance lock still answers while the database is not ready.
        connection.request("GET", "/api/open", headers=headers)
        response = connection.getresponse()
        assert json.loads(response.read())["success"] is False
        connection.request(
            "GET", "/api/check?url=https://f95zone.to/threads/123/", headers=headers
        )
        response = connection.getresponse()
        assert response.status == 503
        not_ready = json.loads(response.read())
        assert not_ready["error"] == "Application is not ready"
        assert not_ready["app_version"] == server_module.APP_VERSION
        connection.request("POST", "/api/thread-links", links, headers)
        response = connection.getresponse()
        assert response.status == 503
        response.read()
        assert find_calls == []

        ready.set()
        monkeypatch.setattr(server_module, "window_ref", window)
        connection.request(
            "GET", "/api/check?url=https://f95zone.to/threads/123/", headers=headers
        )
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        connection.request("POST", "/api/thread-links", links, headers)
        response = connection.getresponse()
        assert response.status == 404
        response.read()
        assert find_calls == ["https://f95zone.to/threads/123/"]
    finally:
        connection.close()


def test_cached_cover_route(tmp_path, monkeypatch):
    from core import database, game_covers

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    data = b"\x89PNG\r\n\x1a\nimage"
    name = game_covers.store_cached_cover(data)
    handler = _make_extension_handler("/covers/cache/" + name)
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    headers = dict(call.args for call in handler.send_header.call_args_list)
    assert headers["Content-Type"] == "image/png"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "immutable" in headers["Cache-Control"]
    assert handler.wfile.getvalue() == data


@pytest.mark.parametrize(
    "name", ["", "../wlib.db", "%2e%2e/wlib.db", "a" * 64 + ".png", "a" * 32 + ".png"]
)
def test_cached_cover_route_rejects_invalid_names(name):
    handler = _make_extension_handler("/covers/cache/" + name)
    handler.send_error = MagicMock()
    handler.do_GET()
    handler.send_error.assert_called_once_with(404)


def test_runner_endpoints_require_token_and_notify_window(
    monkeypatch, tmp_path, posted_events
):
    from core import steam_runner

    monkeypatch.setattr(steam_runner, "get_data_dir", lambda: str(tmp_path))
    token = steam_runner.runner_token()
    assert steam_runner.runner_token() == token
    if os.name != "nt":  # Windows has no POSIX mode bits; the profile folder guards it.
        assert (tmp_path / "runner-token").stat().st_mode & 0o077 == 0
    api = MagicMock()
    api.get_running_games.return_value = [12]
    api.reserve_runner_launch.return_value = "Busy installing"
    monkeypatch.setattr(server_module, "api_ref", api)
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    denied = _make_extension_handler("/api/running")
    denied.do_GET()
    denied.send_response.assert_called_once_with(403)
    # The extension header alone is not enough: a sandboxed game can send it.
    denied = _make_extension_handler("/api/running", headers={"X-wLib-Extension": "1"})
    denied.do_GET()
    denied.send_response.assert_called_once_with(403)
    runner = {"X-wLib-Extension": "1", "X-wLib-Runner": token}
    handler = _make_extension_handler("/api/running", headers=runner)
    handler.do_GET()
    assert json.loads(handler.wfile.getvalue())["games"] == [12]
    payload = b'{"gameId": 12, "prefix": "/p", "sandboxed": true}'
    handler = _make_extension_handler(
        "/api/launch-check", headers={**runner, "Content-Length": str(len(payload))}
    )
    handler.__dict__["rfile"] = BytesIO(payload)
    handler.do_POST()
    assert json.loads(handler.wfile.getvalue()) == {
        "success": False,
        "error": "Busy installing",
    }
    assert api.reserve_runner_launch.call_args.args == (12, "/p")
    assert api.reserve_runner_launch.call_args.kwargs["sandboxed"] is True
    payload = b'{"gameId": 12, "state": "ended"}'
    handler = _make_extension_handler(
        "/api/runner-event", headers={**runner, "Content-Length": str(len(payload))}
    )
    handler.__dict__["rfile"] = BytesIO(payload)
    handler.do_POST()
    handler.send_response.assert_called_once_with(200)
    api.release_runner_launch.assert_called_once_with(12, "")
    assert posted_events == [("wlib-refresh-library", None)]


def test_bare_open_only_shows_the_window(monkeypatch, posted_events):
    """A second wLib instance sends this without a pairing token."""
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    handler = _make_extension_handler("/api/open", headers={"X-wLib-Extension": "1"})
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    window.show.assert_called_once()
    assert posted_events == []


def _handler_reply(handler):
    return json.loads(handler.wfile.getvalue())


@pytest.mark.parametrize(
    "token,code",
    [
        ("1", "extension_outdated"),
        ("", "extension_outdated"),
        ("b" * 64, "pairing_required"),
    ],
)
@pytest.mark.parametrize(
    "path", ["/api/add", "/api/wishlist", "/api/thread-links", "/api/page-marks"]
)
def test_unpaired_extension_cannot_post(monkeypatch, posted_events, path, token, code):
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    monkeypatch.setattr(server_module, "api_ref", MagicMock())
    handler = _make_extension_handler(
        path,
        headers={
            "Origin": "chrome-extension://other",
            "X-wLib-Extension": token,
            "Content-Length": "2",
        },
    )
    handler.rfile = BytesIO(b"{}")
    handler.do_POST()
    handler.send_response.assert_called_once_with(403)
    assert _handler_reply(handler)["error_code"] == code
    server_module.api_ref.add_game.assert_not_called()
    server_module.api_ref.get_page_marks.assert_not_called()
    assert set(_handler_reply(handler)) == {"success", "error", "error_code"}
    assert posted_events == (
        [("wlib-extension-pairing", None)] if code == "pairing_required" else []
    )


def _post_page_marks(server, body, **headers):
    connection = HTTPConnection(*server.server_address, timeout=3)
    try:
        connection.request(
            "POST",
            "/api/page-marks",
            body if isinstance(body, str) else json.dumps(body),
            headers={
                "Host": "localhost:8183",
                "Origin": "chrome-extension://wlib",
                "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
                **headers,
            },
        )
        response = connection.getresponse()
        data = response.read()
        return response.status, json.loads(data) if data else None
    finally:
        connection.close()


@pytest.fixture
def marks_api(monkeypatch):
    api = MagicMock()
    api.get_page_marks.return_value = {
        "marks": {"f95:48214": {"hidden": [{"kind": "tag", "label": "netorare"}]}},
        "tags": {
            "colors": {},
            "hidden": ["netorare"],
            "hidden_f95_ids": {"258": "netorare"},
        },
    }
    api.get_startup_extension_sync_status.return_value = {
        "success": True,
        "installed_version": "1.4.0",
    }
    monkeypatch.setattr(server_module, "api_ref", api)
    return api


def test_page_marks_answer(extension_server, marks_api):
    body = {"threads": {"f95": ["48214"], "lc": ["5583"]}}
    status, reply = _post_page_marks(extension_server, body)
    assert status == 200
    assert reply == {
        "success": True,
        **marks_api.get_page_marks.return_value,
        "app_version": server_module.APP_VERSION,
        "extension_version": "1.4.0",
    }
    marks_api.get_page_marks.assert_called_once_with([("f95", "48214"), ("lc", "5583")])


def test_page_marks_without_threads_asks_for_the_tags(extension_server, marks_api):
    status, reply = _post_page_marks(extension_server, {"threads": {}})
    assert (status, reply["success"]) == (200, True)
    marks_api.get_page_marks.assert_called_once_with([])


@pytest.mark.parametrize(
    "body",
    [
        "",
        "not json",
        '"\\ud800',
        [],
        {"threads": ["1"]},
        {"threads": {"f95": [48214]}},
        {"threads": {"f95": [str(number) for number in range(1, 252)]}},
    ],
)
def test_page_marks_refuses_a_bad_request(extension_server, marks_api, body):
    status, reply = _post_page_marks(extension_server, body)
    assert status == 400
    assert reply["success"] is False and reply["error"]
    marks_api.get_page_marks.assert_not_called()


def test_page_marks_refuses_a_web_page(extension_server, marks_api):
    status, reply = _post_page_marks(
        extension_server, {"threads": {}}, Origin="https://f95zone.to"
    )
    assert status == 403
    assert "marks" not in (reply or {})
    marks_api.get_page_marks.assert_not_called()


def test_page_marks_refuses_a_denied_extension(extension_server, marks_api):
    from core.extension_pairing import store

    token = "d" * 64
    assert store().check(token, "chrome-extension://wlib")[0] == "pending"
    request = store().snapshot()["pending"][0]
    assert store().resolve(request["id"], False)
    status, reply = _post_page_marks(
        extension_server, {"threads": {}}, **{"X-wLib-Extension": token}
    )
    assert (status, reply["error_code"]) == (403, "pairing_denied")
    assert set(reply) == {"success", "error", "error_code"}


def test_page_marks_wait_for_startup(extension_server, marks_api, monkeypatch):
    monkeypatch.setattr(server_module, "DATABASE_READY_TIMEOUT", 0.05)
    extension_server.database_ready = threading.Event()
    not_ready = {"success": False, "error": "Application is not ready"}
    assert _post_page_marks(extension_server, {"threads": {}}) == (503, not_ready)
    extension_server.database_ready.set()
    assert _post_page_marks(extension_server, {"threads": {}})[0] == 200
    monkeypatch.setattr(server_module, "api_ref", None)
    assert _post_page_marks(extension_server, {"threads": {}}) == (503, not_ready)


def test_page_marks_lookup_error(extension_server, marks_api):
    marks_api.get_page_marks.side_effect = RuntimeError("secret path")
    status, reply = _post_page_marks(extension_server, {"threads": {}})
    assert status == 500
    assert reply["error_code"] == "lookup_failed"
    assert "marks" not in reply and "secret" not in reply["error"]


def test_unpaired_check_reports_versions_but_not_the_library():
    handler = _make_extension_handler(
        "/api/check?url=https://f95zone.to/threads/123/",
        matching_game={"id": 1, "exe_path": "/g"},
        headers={"Origin": "moz-extension://other", "X-wLib-Extension": "1"},
    )
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    reply = _handler_reply(handler)
    assert reply["exists"] is False
    assert reply["error_code"] == "extension_outdated"
    assert reply["app_version"] == server_module.APP_VERSION
    assert "gameId" not in reply
    handler._find_matching_game.assert_not_called()


def test_pairing_request_is_allowed_then_removed(tmp_path):
    from core.extension_pairing import PairingStore

    store = PairingStore(str(tmp_path))
    token = "c" * 64
    assert store.check(token, "moz-extension://abc") == ("pending", True)
    assert store.check(token, "moz-extension://abc") == ("pending", False)
    request = store.snapshot()["pending"][0]
    assert request["browser"] == "Firefox"
    assert store.resolve(request["id"], True)
    assert store.check(token) == ("paired", False)
    # Only a hash reaches the disk, and a new process still knows it.
    saved = (tmp_path / "extension-pairing.json").read_text()
    assert token not in saved
    assert PairingStore(str(tmp_path)).check(token) == ("paired", False)
    assert store.revoke(request["id"])
    assert store.check(token) == ("pending", True)


def test_refused_pairing_stays_refused_and_requests_are_limited(tmp_path):
    from core.extension_pairing import MAX_PENDING, PairingStore

    store = PairingStore(str(tmp_path))
    token = "d" * 64
    assert store.check(token)[0] == "pending"
    assert store.resolve(store.snapshot()["pending"][0]["id"], False)
    assert store.check(token) == ("denied", False)
    assert store.check("not-a-token") == ("invalid", False)
    for index in range(MAX_PENDING):
        assert store.check(f"{index:064x}")[0] == "pending"
    assert store.check("e" * 64) == ("denied", False)


def test_unanswered_pairing_requests_expire(tmp_path, monkeypatch):
    from core import extension_pairing
    from core.extension_pairing import MAX_PENDING, PENDING_TTL_SECONDS, PairingStore

    now = [1000.0]
    monkeypatch.setattr(extension_pairing.time, "monotonic", lambda: now[0])
    store = PairingStore(str(tmp_path))
    for index in range(MAX_PENDING):
        assert store.check(f"{index:064x}")[0] == "pending"
    real = "f" * 64
    assert store.check(real) == ("denied", False)
    now[0] += PENDING_TTL_SECONDS
    assert store.snapshot()["pending"] == []
    assert store.check(real) == ("pending", True)
    request = store.snapshot()["pending"][0]
    assert store.resolve(request["id"], True)
    assert store.check(real) == ("paired", False)


def test_unpaired_bridge_is_refused(extension_server):
    status, _headers, _body = _bridge_request(
        extension_server, origin="chrome-extension://other", token="b" * 64
    )
    assert status == 403


def _last_add_payload(posted_events):
    name, detail = posted_events[-1]
    assert name == "wlib-extension-add"
    assert isinstance(detail, dict)
    return detail


def test_extension_lc_check_open_add_wishlist_and_attach(
    monkeypatch, tmp_path, extension_server, posted_events
):
    import sqlite3
    from urllib.parse import urlencode

    from catalog_server.store import CATALOG_SCHEMA
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "lc-library.db"))
    api = Api()
    monkeypatch.setattr(api.cover_cache, "wake", lambda: None)
    monkeypatch.setattr(server_module, "api_ref", api)
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    lc = "https://lewdcorner.com/threads/21/"
    partner_lc = "https://lewdcorner.com/threads/22/"
    other_lc = "https://lewdcorner.com/threads/23/"
    for f95 in (101, 102, 103):
        with sqlite3.connect(tmp_path / "catalog.db") as conn:
            conn.executescript(CATALOG_SCHEMA)
            conn.execute(
                "INSERT INTO f95_threads(thread_id,title,url,first_seen,last_seen) VALUES (?, 'F95', '', '', '')",
                (f95,),
            )
            conn.execute(
                "INSERT INTO lc_threads(thread_id,title,url,first_seen,last_seen) VALUES (?, 'Catalog title', '', '', '')",
                (f95 - 80,),
            )
            conn.execute(
                "INSERT INTO links VALUES ('lc', ?, 'f95', ?, 'title')",
                (str(f95 - 80), str(f95)),
            )
    monkeypatch.setattr(
        api.scraper, "get_thread_metadata", lambda *_args: {"success": False}
    )

    def send(method, path, body=None):
        with closing(
            HTTPConnection(*extension_server.server_address, timeout=3)
        ) as connection:
            connection.request(
                method,
                path,
                None if body is None else json.dumps(body),
                headers={
                    "Host": "localhost:8183",
                    "Origin": "chrome-extension://wlib",
                    "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
                },
            )
            reply = connection.getresponse()
            return reply.status, json.loads(reply.read())

    status, _ = send(
        "POST",
        "/api/add",
        {
            "url": lc,
            "title": "Page title",
            "prefixes": ["DAZ", "Ren'Py"],
            # An extension can never set launch commands (library-features).
            "pre_launch_command": "rm -rf ~",
            "post_exit_command": "rm -rf ~",
        },
    )
    assert status == 200
    add_payload = _last_add_payload(posted_events)
    assert "pre_launch_command" not in add_payload
    assert "post_exit_command" not in add_payload
    assert add_payload["lc_url"] == lc
    # The F95 partner is a suggestion, not a saved identity.
    assert add_payload["url"] == ""
    assert add_payload["f95_suggested"] == "https://f95zone.to/threads/101/"
    assert add_payload["title"] == "F95"
    assert add_payload["engine"] == "Ren'Py"
    assert (add_payload["thread_onhold"], add_payload["thread_abandoned"]) == (
        False,
        False,
    )

    # Extension 1.2.13 sends the ids beside the names: the render "Other" (29) is no engine.
    status, _ = send(
        "POST",
        "/api/add",
        {
            "url": lc,
            "title": "Page title",
            "prefixes": ["Other", "Abandoned"],
            "prefix_ids": [29, 17],
        },
    )
    assert status == 200
    add_payload = _last_add_payload(posted_events)
    assert add_payload["engine"] == ""
    assert add_payload["thread_abandoned"] is True
    status, _ = send(
        "POST",
        "/api/add",
        {
            "url": lc,
            "title": "Page title",
            "prefixes": ["Other", "On Hold"],
            "prefix_ids": [22, None],
        },
    )
    add_payload = _last_add_payload(posted_events)
    assert add_payload["engine"] == "Others"
    assert add_payload["thread_onhold"] is True
    # A mismatched id list leaves every id unknown, as from an older extension.
    status, _ = send(
        "POST",
        "/api/add",
        {
            "url": lc,
            "title": "Page title",
            "prefixes": ["Other"],
            "prefix_ids": [29, 9],
        },
    )
    add_payload = _last_add_payload(posted_events)
    assert add_payload["engine"] == "Others"

    # The states come from one source: the page read, else the catalog with its time.
    from core import game_lookup

    stale = {
        "thread_onhold": True,
        "thread_abandoned": False,
        "thread_states_seen_at": "2025-01-01T00:00:00Z",
    }
    with monkeypatch.context() as patched:
        patched.setattr(
            game_lookup, "combined_thread_entry", lambda *_args: dict(stale)
        )
        _ = send(
            "POST",
            "/api/add",
            {"url": lc, "title": "Page title", "prefixes": ["Ren'Py"]},
        )
        add_payload = _last_add_payload(posted_events)
        assert (add_payload["thread_onhold"], add_payload["thread_abandoned"]) == (
            False,
            False,
        )
        assert "thread_states_seen_at" not in add_payload
        _ = send("POST", "/api/add", {"url": lc, "title": "Page title"})
        add_payload = _last_add_payload(posted_events)
        assert (add_payload["thread_onhold"], add_payload["thread_abandoned"]) == (
            True,
            False,
        )
        assert add_payload["thread_states_seen_at"] == "2025-01-01T00:00:00Z"

    status, wishlisted = send(
        "POST", "/api/wishlist", {"url": lc, "title": "Page title"}
    )
    assert status == 200 and wishlisted["success"]
    game_id = wishlisted["id"]
    assert database.get_game(game_id)["lc_url"] == lc
    # Only the page's LC thread is saved; the F95 partner stays derived.
    assert database.get_game(game_id)["f95_url"] == ""
    status, checked = send(
        "GET",
        "/api/check?"
        + urlencode({"url": "https://www.lewdcorner.com/threads/example.21/page-2"}),
    )
    assert status == 200 and checked["gameId"] == game_id and checked["wishlisted"]
    status, opened = send("GET", "/api/open?" + urlencode({"url": lc}))
    assert status == 200 and opened["gameId"] == game_id
    for route in ("/api/add", "/api/wishlist"):
        status, duplicate = send("POST", route, {"url": lc, "title": "Page title"})
        assert status == 409 and duplicate["error_code"] == "duplicate_url"

    # A thread the catalog does not list yet keeps the page heading without its bracket groups.
    shots = [f"https://lewdcorner.com/attachments/shot{i}-png.{i}/" for i in range(8)]
    status, uncatalogued = send(
        "POST",
        "/api/wishlist",
        {
            "url": "https://lewdcorner.com/threads/99/",
            "title": "New Game [v0.1] [Dev Name]",
            "coverImage": "https://lewdcorner.com/attachments/cover-png.9/",
            "screenshots": [
                *shots,
                shots[0],
                "http://example.com/a.png",
                "javascript:alert(1)",
                5,
            ],
        },
    )
    assert status == 200
    stored = database.get_game(uncatalogued["id"])
    assert stored["title"] == "New Game"
    assert (
        stored["cover_image_path"] == "https://lewdcorner.com/attachments/cover-png.9/"
    )
    assert json.loads(stored["screenshots"]) == shots
    # F95 adds get screenshots from the thread scrape, not from the page.
    assert json.loads(database.get_game(game_id)["screenshots"] or "[]") == []

    # An LC-only wishlist keeps the page's On Hold and Abandoned states.
    status, on_hold = send(
        "POST",
        "/api/wishlist",
        {
            "url": "https://lewdcorner.com/threads/98/",
            "title": "Held Game",
            "prefixes": ["On Hold"],
        },
    )
    assert status == 200
    held = database.get_game(on_hold["id"])
    assert (held["thread_onhold"], held["thread_abandoned"]) == (1, 0)
    assert held["thread_states_at"]
    status, dropped = send(
        "POST",
        "/api/wishlist",
        {
            "url": "https://lewdcorner.com/threads/97/",
            "title": "Dropped Game",
            "prefixes": ["Abandoned"],
        },
    )
    assert status == 200
    gone = database.get_game(dropped["id"])
    assert (gone["thread_onhold"], gone["thread_abandoned"]) == (0, 1)

    partner = database.add_game("Existing game", "", "https://f95zone.to/threads/102/")
    status, available = send("GET", "/api/check?" + urlencode({"url": partner_lc}))
    assert (
        status == 200
        and available["gameId"] == partner
        and available["attach_lc_available"]
    )
    status, batch = send(
        "GET",
        "/api/check?" + urlencode({"batch": "1", "url": [lc, partner_lc]}, doseq=True),
    )
    assert status == 200 and batch["matches"] == {lc: game_id}
    assert database.get_game(partner)["lc_url"] == ""

    status, attached = send(
        "POST", "/api/wishlist", {"url": partner_lc, "action": "attach_lc"}
    )
    assert status == 200 and attached == {
        "success": True,
        "attached": True,
        "id": partner,
    }
    assert database.get_game(partner)["lc_url"] == partner_lc

    other = database.add_game("Other partner", "", "https://f95zone.to/threads/103/")
    status, auto_attach = send(
        "POST", "/api/wishlist", {"url": other_lc, "title": "LC"}
    )
    assert status == 200 and auto_attach["attached"] and auto_attach["id"] == other


@pytest.mark.parametrize(
    ("prefixes", "expected_states", "from_catalog"),
    [
        ([], (0, 1), True),
        ([None, ""], (0, 1), True),
        (["On Hold"], (1, 0), False),
        (["Abandoned"], (0, 1), False),
        (["Ren'Py"], (0, 0), False),
    ],
)
def test_extension_lc_wishlist_uses_catalog_when_page_has_no_prefixes(
    monkeypatch, tmp_path, prefixes, expected_states, from_catalog
):
    import sqlite3

    from catalog_server.store import CATALOG_SCHEMA
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wishlist.db"))
    api = Api()
    monkeypatch.setattr(api.cover_cache, "wake", lambda: None)
    monkeypatch.setattr(server_module, "api_ref", api)
    monkeypatch.setattr(server_module, "window_ref", None)
    catalog_seen_at = "2025-01-01T00:00:00Z"
    with closing(sqlite3.connect(tmp_path / "catalog.db")) as conn, conn:
        conn.executescript(CATALOG_SCHEMA)
        conn.execute(
            "INSERT INTO lc_threads(thread_id,title,url,first_seen,last_seen,prefixes) "
            "VALUES (98, 'Catalog game', '', ?, ?, ?)",
            (catalog_seen_at, catalog_seen_at, json.dumps(["Abandoned"])),
        )

    body = json.dumps(
        {
            "url": "https://lewdcorner.com/threads/98/",
            "title": "Page title",
            "prefixes": prefixes,
        }
    ).encode()
    handler = _make_extension_handler(
        "/api/wishlist",
        headers={
            "Origin": "chrome-extension://wlib",
            "Content-Length": str(len(body)),
        },
    )
    handler.rfile = BytesIO(body)
    handler.do_POST()

    handler.send_response.assert_called_once_with(200)
    game = database.get_game(_handler_reply(handler)["id"])
    assert (game["thread_onhold"], game["thread_abandoned"]) == expected_states
    assert game["thread_states_at"]
    assert (game["thread_states_at"] == catalog_seen_at) is from_catalog


class _ImageKeys:
    def __init__(self, urls):
        self.urls = urls

    def get(self, key):
        return self.urls.get(key)


def test_lc_image_route_serves_only_handed_out_keys(tmp_path, monkeypatch):
    from core import database, game_covers

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    url = "https://lewdcorner.com/attachments/shot-png.1/"
    key = game_covers.lc_image_key(url)
    png = b"\x89PNG\r\n\x1a\nimage\x00\x00\x00\x00IEND\xaeB`\x82"
    fetched = []
    monkeypatch.setattr(
        game_covers,
        "fetch_lc_image",
        lambda u, *, background: fetched.append((u, background)) or png,
    )
    api = MagicMock()
    api.lc_image_keys = _ImageKeys({key: url})
    api.lc_image_failures = game_covers.LcImageFailures()
    api.cover_cache = game_covers.CoverCacheService()
    monkeypatch.setattr(server_module, "api_ref", api)

    for path in (
        "/lc-images/" + "f" * 32,
        "/lc-images/../wlib.db",
        "/lc-images/" + key.upper(),
    ):
        handler = _make_extension_handler(path)
        handler.send_error = MagicMock()
        handler.do_GET()
        handler.send_error.assert_called_once_with(404)
    assert fetched == []

    handler = _make_extension_handler("/lc-images/" + key)
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    headers = dict(call.args for call in handler.send_header.call_args_list)
    assert (
        headers["Content-Type"] == "image/png"
        and "immutable" in headers["Cache-Control"]
    )
    assert handler.wfile.getvalue() == png
    assert fetched == [(url, False)]
    assert game_covers.lc_copy_file(key) is not None

    handler = _make_extension_handler("/lc-images/" + key)
    handler.do_GET()
    assert handler.wfile.getvalue() == png
    assert fetched == [(url, False)]


def test_lc_image_route_fetch_failure_is_a_404(tmp_path, monkeypatch):
    from core import database, game_covers
    from core.extension_bridge import BridgeUnavailable

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    url = "https://lewdcorner.com/attachments/shot-png.1/"
    key = game_covers.lc_image_key(url)

    def fail(_url, *, background):
        raise BridgeUnavailable("no extension")

    monkeypatch.setattr(game_covers, "fetch_lc_image", fail)
    api = MagicMock()
    api.lc_image_keys = _ImageKeys({key: url})
    api.lc_image_failures = game_covers.LcImageFailures()
    api.cover_cache = game_covers.CoverCacheService()
    monkeypatch.setattr(server_module, "api_ref", api)
    handler = _make_extension_handler("/lc-images/" + key)
    handler.send_error = MagicMock()
    handler.do_GET()
    handler.send_error.assert_called_once_with(404)
    assert game_covers.lc_copy_file(key) is None


def test_extension_lc_developer_falls_back_to_the_title(
    monkeypatch, tmp_path, extension_server, posted_events
):
    import sqlite3

    from catalog_server.store import CATALOG_SCHEMA
    from core import database

    api = Api()
    monkeypatch.setattr(api.cover_cache, "wake", lambda: None)
    monkeypatch.setattr(server_module, "api_ref", api)
    window = MagicMock()
    monkeypatch.setattr(server_module, "window_ref", window)
    with sqlite3.connect(tmp_path / "catalog.db") as conn:
        conn.executescript(CATALOG_SCHEMA)
        conn.execute(
            "INSERT INTO lc_threads(thread_id,title,creator,url,first_seen,last_seen) "
            "VALUES (31, 'BreedVille', 'Catalog Dev', '', '', '')"
        )
    assert database.DB_PATH == str(tmp_path / "extension.db")

    def add(url, **body):
        with closing(
            HTTPConnection(*extension_server.server_address, timeout=3)
        ) as connection:
            connection.request(
                "POST",
                "/api/add",
                json.dumps({"url": url, **body}),
                headers={
                    "Host": "localhost:8183",
                    "Origin": "chrome-extension://wlib",
                    "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
                },
            )
            assert connection.getresponse().status == 200
        return _last_add_payload(posted_events)

    outside = "https://lewdcorner.com/threads/30/"
    payload = add(outside, title="BreedVille [v0.10.0] [Redsky]")
    assert (payload["title"], payload["developer"]) == ("BreedVille", "Redsky")
    payload = add(outside, title="Game Name [v0.5]")
    assert payload["title"] == "Game Name" and not payload.get("developer")
    payload = add(
        outside, title="BreedVille [v0.10.0] [Redsky]", developer="Redsky Games"
    )
    assert payload["developer"] == "Redsky Games"
    # The catalog's developer wins over the title.
    payload = add(
        "https://lewdcorner.com/threads/31/", title="BreedVille [v0.10.0] [Redsky]"
    )
    assert payload["developer"] == "Catalog Dev"


def test_extension_saves_only_page_identities(
    monkeypatch, tmp_path, extension_server, posted_events
):
    """Add and Wishlist keep the page's own IDs; catalog partners are suggestions."""
    import sqlite3

    from catalog_server.store import CATALOG_SCHEMA
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "ids-library.db"))
    api = Api()
    monkeypatch.setattr(api.cover_cache, "wake", lambda: None)
    monkeypatch.setattr(server_module, "api_ref", api)
    monkeypatch.setattr(server_module, "window_ref", MagicMock())
    monkeypatch.setattr(
        api.scraper, "get_thread_metadata", lambda *_args: {"success": False}
    )
    dlsite = "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"
    with sqlite3.connect(tmp_path / "catalog.db") as conn:
        conn.executescript(CATALOG_SCHEMA)
        conn.execute(
            "INSERT INTO dlsite_works (product_id, title, url, first_seen, last_seen)"
            " VALUES ('RJ123', 'Work', ?, '', '')",
            (dlsite,),
        )
        conn.execute(
            "INSERT INTO vndb_vns (vn_id, title, url, first_seen, last_seen)"
            " VALUES ('v1', 'Work', 'https://vndb.org/v1', '', '')"
        )
        conn.execute(
            "INSERT INTO ryuu_posts (post_id, title, raw_title, rj_codes, url, first_seen, last_seen)"
            """ VALUES (42, 'Ryuu work', 'Ryuu work', '["RJ123"]',"""
            " 'https://www.ryuugames.com/work/', '', '')"
        )
        conn.execute(
            "INSERT INTO links VALUES ('vndb', 'v1', 'dlsite', 'RJ123', 'vndb')"
        )

    def send(method, path, body=None):
        with closing(
            HTTPConnection(*extension_server.server_address, timeout=3)
        ) as connection:
            connection.request(
                method,
                path,
                None if body is None else json.dumps(body),
                headers={
                    "Host": "localhost:8183",
                    "Origin": "chrome-extension://wlib",
                    "X-wLib-Extension": PAIRED_EXTENSION_TOKEN,
                },
            )
            reply = connection.getresponse()
            return reply.status, json.loads(reply.read())

    page_body = {
        "url": dlsite,
        "title": "Work",
        "links": [{"source": "dlsite", "id": "RJ123", "url": dlsite}],
    }

    def links_of(game_id):
        return {
            (link["source"], link["id"]) for link in database.get_game_links(game_id)
        }

    # Add: the page's link is filled in, the catalog's VNDB partner is a suggestion.
    status, reply = send("POST", "/api/add", page_body)
    assert status == 200, reply
    add_payload = _last_add_payload(posted_events)
    assert [(link["source"], link["id"]) for link in add_payload["links"]] == [
        ("dlsite", "RJ123")
    ]
    assert [
        (link["source"], link["id"]) for link in add_payload["suggested_links"]
    ] == [("vndb", "v1")]
    assert add_payload["url"] == "" and add_payload["lc_url"] == ""

    # Wishlist from a grouped page: only the page's ID is saved.
    status, wished = send("POST", "/api/wishlist", page_body)
    assert status == 200 and wished["success"]
    assert links_of(wished["id"]) == {("dlsite", "RJ123")}
    database.delete_game(wished["id"])

    # A catalog-only ID that a library game holds makes the page that game.
    existing = database.add_game("VN", "")
    database.replace_game_links(existing, "user", [{"url": "https://vndb.org/v1"}])
    status, duplicate = send("POST", "/api/wishlist", page_body)
    assert status == 409 and duplicate["error_code"] == "duplicate_url"
    assert links_of(existing) == {("vndb", "v1")}
    database.delete_game(existing)

    # A Ryuugames post that names a DLsite work saves both of its own IDs.
    status, ryuu = send(
        "POST",
        "/api/wishlist",
        {
            "url": "https://www.ryuugames.com/work/",
            "title": "Ryuu work",
            "links": [
                {
                    "source": "ryuugames",
                    "id": "42",
                    "url": "https://www.ryuugames.com/?p=42",
                }
            ],
        },
    )
    assert status == 200 and ryuu["success"]
    assert links_of(ryuu["id"]) == {("ryuugames", "42"), ("dlsite", "RJ123")}
    database.delete_game(ryuu["id"])

    # Without the catalog the page's own link is all there is.
    database.update_setting("catalog_enabled", "0")
    status, _ = send("POST", "/api/add", page_body)
    add_payload = _last_add_payload(posted_events)
    assert [(link["source"], link["id"]) for link in add_payload["links"]] == [
        ("dlsite", "RJ123")
    ]
    assert add_payload["suggested_links"] == []
    status, wished = send("POST", "/api/wishlist", page_body)
    assert status == 200 and links_of(wished["id"]) == {("dlsite", "RJ123")}


@pytest.fixture
def qt_window(widgets_app, monkeypatch):
    """A real offscreen window behind /api/open. `open()` sends the request
    from another thread, as a second start of wLib does."""
    from PyQt6.QtWidgets import QWidget

    from core import main_window

    class Hook:
        def __init__(self):
            self.handlers = []

        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self

    window = MagicMock()
    window.events.before_show = Hook()
    window.native = QWidget()
    window.native.resize(900, 700)
    main_window.install(window)
    for handler in window.events.before_show.handlers:
        handler()
    monkeypatch.setattr(server_module, "window_ref", window)

    def open_window():
        handler = _make_extension_handler(
            "/api/open", headers={"X-wLib-Extension": "1"}
        )
        worker = threading.Thread(target=handler.do_GET)
        worker.start()
        worker.join(5)
        # The server never waits for the GUI thread.
        assert not worker.is_alive()
        handler.send_response.assert_called_once_with(200)
        widgets_app.processEvents()
        window.show.assert_not_called()

    yield window.native, open_window
    window.native.deleteLater()
    widgets_app.processEvents()


def test_a_second_start_shows_a_hidden_window(qt_window):
    from core import main_window

    native, open_window = qt_window
    shown = []
    main_window.set_hooks(
        prepare=lambda: shown.append(("prepare", native.isVisible())),
        shown=lambda: shown.append(("shown", native.isVisible())),
    )
    native.show()
    native.hide()
    open_window()
    assert native.isVisible()
    # The state is set before the window shows; the close control hears it after.
    assert shown == [("prepare", False), ("shown", True)]


def test_open_restores_a_minimized_window(qt_window):
    native, open_window = qt_window
    native.showMinimized()
    open_window()
    assert native.isVisible() and not native.isMinimized()


@pytest.mark.parametrize("before", ["showMinimized", "hide", "show"])
def test_open_keeps_a_maximized_window_maximized(qt_window, before):
    from PyQt6.QtCore import Qt

    native, open_window = qt_window
    native.showMaximized()
    if before == "showMinimized":
        native.setWindowState(native.windowState() | Qt.WindowState.WindowMinimized)
    else:
        getattr(native, before)()
    open_window()
    assert native.isVisible() and native.isMaximized() and not native.isMinimized()


def test_the_server_sleeps_until_a_request_and_still_stops_at_once():
    class Counting(server_module.ExtensionServer):
        rounds = 0

        def service_actions(self):
            self.rounds += 1

    server = Counting(("127.0.0.1", 0), server_module.ExtensionRequestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    time.sleep(1.2)
    # The standard library looks twice a second whether it must stop.
    assert server.rounds == 0
    started = time.monotonic()
    server.shutdown()
    thread.join(5)
    assert not thread.is_alive()
    assert time.monotonic() - started < 3
    server.server_close()


@pytest.fixture
def own_screenshot():
    from core import database
    from core.user_screenshots import add_images, list_files, screenshots_folder

    database.init_db()
    game_id = database.add_game("Own", "")
    assert game_id is not None
    data = b"\x89PNG\r\n\x1a\nimage"
    assert add_images(game_id, [("shot", data)]).added
    [name] = list_files(game_id)
    return game_id, name, data, screenshots_folder(game_id)


def test_user_screenshot_route(own_screenshot):
    game_id, name, data, folder = own_screenshot
    thumb = name[:32] + ".thumb.webp"
    (folder / thumb).write_bytes(b"small")
    for asked, content, kind in ((name, data, "png"), (thumb, b"small", "webp")):
        handler = _make_extension_handler(
            f"/user-screenshots/{game_id}/{asked}",
            headers={"Origin": "https://untrusted.example"},
        )
        handler.do_GET()
        handler.send_response.assert_called_once_with(200)
        headers = dict(call.args for call in handler.send_header.call_args_list)
        assert headers["Content-Type"] == "image/" + kind
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert "immutable" in headers["Cache-Control"]
        assert "Access-Control-Allow-Origin" not in headers
        assert handler.wfile.getvalue() == content


def test_user_screenshot_route_serves_nothing_else(own_screenshot):
    game_id, name, _data, folder = own_screenshot
    (folder / "notes.txt").write_text("private")
    (folder.parent / "guide.txt").write_text("private")
    for path in (
        "",
        f"{game_id}",
        f"{game_id}/",
        f"{game_id}/{'b' * 32}.png",
        f"{game_id + 1}/{name}",
        f"0{game_id}/{name}",
        f"held/{name}",
        f"{game_id}/notes.txt",
        f"{game_id}/../guide.txt",
        f"{game_id}/../../../wlib.db",
        f"{game_id}/%2e%2e/guide.txt",
        f"{game_id}%2f{name}",
        f"{game_id}/screenshots/{name}",
        f"{game_id}/{name}%00",
        f"{game_id}/{name}/",
        "../wlib.db",
    ):
        handler = _make_extension_handler("/user-screenshots/" + path)
        handler.send_error = MagicMock()
        handler.do_GET()
        handler.send_error.assert_called_once_with(404)
        assert handler.wfile.getvalue() == b""


@pytest.mark.skipif(sys.platform == "win32", reason="links need rights on Windows")
def test_user_screenshot_route_follows_no_link_out_of_the_folder(
    own_screenshot, tmp_path
):
    game_id, name, data, folder = own_screenshot
    secret = tmp_path / "secret.png"
    secret.write_bytes(data)
    linked = "c" * 32 + ".png"
    (folder / linked).symlink_to(secret)
    moved = tmp_path / "moved"
    paths = [linked]
    for asked in (*paths, name):
        if asked == name:
            # The whole folder replaced by a link.
            folder.rename(moved)
            folder.symlink_to(moved, target_is_directory=True)
        handler = _make_extension_handler(f"/user-screenshots/{game_id}/{asked}")
        handler.send_error = MagicMock()
        handler.do_GET()
        handler.send_error.assert_called_once_with(404)


def test_the_extension_gets_english_in_every_language(in_language):
    in_language()
    url = "https://f95zone.to/threads/demo.123/"
    handler = _make_extension_handler(
        f"/api/check?url={url}",
        matching_game={
            "id": 8,
            "f95_url": url,
            "ownership": "owned",
            "play_status": "Playing",
        },
    )
    handler.do_GET()
    body = json.loads(handler.wfile.getvalue())
    assert (body["playStatus"], body["playStatusLabel"]) == ("Playing", "Playing")
