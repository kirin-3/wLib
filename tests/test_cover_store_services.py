# SPDX-License-Identifier: GPL-3.0-or-later
"""The pictures of own covers in Dropbox and Google Drive, with recorded answers
and with a small copy of each service that two computers share."""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request

import pytest

from core import cover_store, database
from core.cover_store import (
    DRIVE_MULTIPART_MAX,
    DRIVE_PREFIX,
    DRIVE_UPLOAD,
    DriveCoverStore,
    DropboxCoverStore,
)
from core.library_sync import DropboxLocation, GoogleDriveLocation
from core.sync_errors import SyncError
from tests.cover_computers import CoverComputer, png

NAMES = [f"{digit * 64}.png" for digit in "abc"]
TIME = "2026-01-02T03:04:05Z"


class Answer(io.BytesIO):
    def __init__(self, data: object, headers: dict[str, str] | None = None) -> None:
        super().__init__(
            data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        )
        self.headers = headers or {}


def failure(
    code: int, body: object = None, headers: dict[str, str] | None = None
) -> HTTPError:
    message = Message()
    for key, value in (headers or {}).items():
        message[key] = value
    return HTTPError(
        "https://example.com",
        code,
        "no",
        message,
        io.BytesIO(json.dumps(body).encode()),
    )


Service = Callable[[Request], object]


def serve(monkeypatch: pytest.MonkeyPatch, service: Service) -> list[Request]:
    """Answer the requests of both services; the sign-in always works."""
    sent: list[Request] = []

    def urlopen(request: Request, **_options: object) -> object:
        if "token" in request.full_url:
            return Answer({"access_token": "secret", "expires_in": 3600})
        sent.append(request)
        answer = service(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return sent


def recorded(monkeypatch: pytest.MonkeyPatch, *answers: object) -> list[Request]:
    queue = iter(answers)
    return serve(monkeypatch, lambda _request: next(queue))


def argument(request: Request) -> dict[str, object]:
    return json.loads(request.get_header("Dropbox-api-arg") or request.data or b"{}")


# Dropbox, recorded answers.


def entry(name: str, **more: object) -> dict[str, object]:
    return {".tag": "file", "name": name, "size": 11, "server_modified": TIME, **more}


def test_dropbox_lists_every_page(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = recorded(
        monkeypatch,
        Answer(
            {
                "entries": [entry(NAMES[0]), entry("holiday.png"), "broken"],
                "cursor": "next",
                "has_more": True,
            }
        ),
        Answer(
            {
                "entries": [
                    entry(NAMES[1], size=5),
                    {".tag": "folder", "name": NAMES[2]},
                    {".tag": "file", "name": NAMES[2]},
                ],
                "cursor": "end",
                "has_more": False,
            }
        ),
    )
    found = DropboxCoverStore(DropboxLocation("refresh")).list()
    assert {name: stored.size for name, stored in found.items()} == {
        NAMES[0]: 11,
        NAMES[1]: 5,
    }
    assert (
        found[NAMES[0]].modified
        == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC).timestamp()
    )
    assert [request.full_url.rpartition("/2/")[2] for request in sent] == [
        "files/list_folder",
        "files/list_folder/continue",
    ]
    assert argument(sent[0])["path"] == "/wlib-covers"
    assert argument(sent[1]) == {"cursor": "next"}


def test_dropbox_without_the_folder_or_the_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = DropboxCoverStore(DropboxLocation("refresh"))
    _ = recorded(
        monkeypatch,
        failure(409, {"error_summary": "path/not_found/.."}),
        failure(409, {"error_summary": "path/not_found/."}),
        failure(409, {"error_summary": "path_lookup/not_found/"}),
    )
    assert store.list() == {}
    assert store.get(NAMES[0], 99) is None
    store.delete(NAMES[0])


def test_dropbox_uploads_and_reads_one_file(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = recorded(
        monkeypatch, Answer({"rev": "1"}), Answer(b"x" * 50), Answer({"metadata": {}})
    )
    store = DropboxCoverStore(DropboxLocation("refresh"))
    store.put(NAMES[0], b"data")
    assert store.get(NAMES[0], 10) == b"x" * 11
    store.delete(NAMES[0])
    upload = argument(sent[0])
    assert (upload["path"], upload["mode"]) == (f"/wlib-covers/{NAMES[0]}", "overwrite")
    assert sent[0].data == b"data"
    for name in ("../wlib-library.json", "a.png"):
        with pytest.raises(ValueError):
            store.put(name, b"")


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (failure(409, {"error_summary": "path/insufficient_space/"}), "dropbox_full"),
        (
            failure(409, {"error_summary": "path/conflict/file/"}),
            "dropbox_request_failed",
        ),
        (failure(429, {}, {"Retry-After": "7"}), "rate_limited"),
        (failure(503), "rate_limited"),
        (failure(500), "location_unavailable"),
        (OSError("no network"), "location_unavailable"),
    ],
)
def test_dropbox_problems(
    monkeypatch: pytest.MonkeyPatch, answer: Exception, code: str
) -> None:
    _ = recorded(monkeypatch, answer)
    with pytest.raises(SyncError) as caught:
        DropboxCoverStore(DropboxLocation("refresh")).put(NAMES[0], b"data")
    assert caught.value.error_code == code
    assert caught.value.retry_after == {429: 7.0, 503: 60.0}.get(
        getattr(answer, "code", 0), 0.0
    )


@pytest.mark.parametrize("service", ["dropbox", "gdrive"])
def test_an_expired_token_is_renewed_once(
    monkeypatch: pytest.MonkeyPatch, service: str
) -> None:
    empty: dict[str, object] = {"entries": [], "has_more": False, "files": []}

    def store() -> cover_store.CoverStore:
        return (
            DropboxCoverStore(DropboxLocation("refresh"))
            if service == "dropbox"
            else DriveCoverStore(GoogleDriveLocation("refresh"))
        )

    sent = recorded(monkeypatch, failure(401), Answer(empty))
    assert store().list() == {} and len(sent) == 2
    _ = recorded(monkeypatch, failure(401), failure(401))
    with pytest.raises(SyncError) as caught:
        _ = store().list()
    assert caught.value.error_code == f"{service}_auth_failed"


# Google Drive, recorded answers.


def item(file_id: str, name: str, **more: object) -> dict[str, object]:
    return {"id": file_id, "name": name, "size": "11", "modifiedTime": TIME, **more}


def test_drive_lists_every_page_and_removes_doubles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = recorded(
        monkeypatch,
        Answer(
            {
                "nextPageToken": "more",
                "files": [
                    item("library", "wlib-library.json"),
                    item("1", DRIVE_PREFIX + NAMES[0]),
                    item("2", NAMES[1]),
                ],
            }
        ),
        Answer(
            {
                "files": [
                    item("3", DRIVE_PREFIX + NAMES[0]),
                    item("4", DRIVE_PREFIX + NAMES[2], size="5"),
                ]
            }
        ),
        Answer(b"picture"),
        Answer(b""),
        failure(404),
        failure(404),
    )
    store = DriveCoverStore(GoogleDriveLocation("refresh"))
    found = store.list()
    assert {name: stored.size for name, stored in found.items()} == {
        NAMES[0]: 11,
        NAMES[2]: 5,
    }
    assert parse_qs(urlparse(sent[1].full_url).query)["pageToken"] == ["more"]
    assert parse_qs(urlparse(sent[0].full_url).query)["spaces"] == ["appDataFolder"]
    assert store.get(NAMES[0], 99) == b"picture"
    store.delete(NAMES[0])
    assert [(request.get_method(), request.full_url[-2:]) for request in sent[3:5]] == [
        ("DELETE", "/1"),
        ("DELETE", "/3"),
    ]
    assert store.get(NAMES[0], 99) is None and store.get(NAMES[2], 99) is None
    store.delete(NAMES[0])
    assert len(sent) == 6


def test_drive_sends_large_files_in_two_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    address = DRIVE_UPLOAD + "?uploadType=resumable&upload_id=abc"
    sent = recorded(
        monkeypatch,
        Answer({"id": "small"}),
        Answer(b"", {"Location": address}),
        Answer({"id": "large"}),
        Answer(b"", {"Location": "https://example.com/steal"}),
    )
    store = DriveCoverStore(GoogleDriveLocation("refresh"))
    store.put(NAMES[0], b"small")
    assert "uploadType=multipart" in sent[0].full_url
    assert f'"{DRIVE_PREFIX}{NAMES[0]}"'.encode() in (sent[0].data or b"")
    large = b"x" * DRIVE_MULTIPART_MAX
    store.put(NAMES[1], large)
    assert json.loads(sent[1].data or b"")["parents"] == ["appDataFolder"]
    assert (sent[2].get_method(), sent[2].full_url, sent[2].data) == (
        "PUT",
        address,
        large,
    )
    with pytest.raises(SyncError):
        store.put(NAMES[2], large)
    assert len(sent) == 4, "the access token goes to Google only"


def test_drive_replaces_a_damaged_file_after_the_upload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = recorded(
        monkeypatch,
        Answer({"files": [item("old", DRIVE_PREFIX + NAMES[0])]}),
        Answer({"id": "new"}),
        Answer(b""),
    )
    store = DriveCoverStore(GoogleDriveLocation("refresh"))
    _ = store.list()
    store.put(NAMES[0], b"data")
    assert [request.get_method() for request in sent] == ["GET", "POST", "DELETE"]


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (failure(403, {"error": "storageQuotaExceeded"}), "gdrive_full"),
        (failure(403, {"error": "userRateLimitExceeded"}), "rate_limited"),
        (failure(429, {}, {"Retry-After": "7"}), "rate_limited"),
        (failure(403, {"error": "other"}), "gdrive_request_failed"),
        (failure(500), "location_unavailable"),
    ],
)
def test_drive_problems(
    monkeypatch: pytest.MonkeyPatch, answer: Exception, code: str
) -> None:
    _ = recorded(monkeypatch, answer)
    with pytest.raises(SyncError) as caught:
        DriveCoverStore(GoogleDriveLocation("refresh")).put(NAMES[0], b"data")
    assert caught.value.error_code == code


def test_a_large_upload_gets_more_time() -> None:
    assert cover_store._upload_time(b"") == 60
    assert cover_store._upload_time(b"x" * 20 * 1024 * 1024) == 700


# Two computers and a small copy of each service.


class FakeDropbox:
    def __init__(self) -> None:
        self.files: dict[str, tuple[bytes, str]] = {}
        self.writes: int = 0

    def __call__(self, request: Request) -> object:
        endpoint = request.full_url.rpartition("/2/")[2]
        fields = argument(request)
        path = str(fields.get("path") or "")
        if endpoint == "files/list_folder":
            held = [name for name in self.files if name.startswith(path + "/")]
            if not held:
                return failure(409, {"error_summary": "path/not_found/"})
            entries = [
                entry(name.rpartition("/")[2], size=len(self.files[name][0]))
                for name in held
            ]
            return Answer({"entries": entries, "cursor": "", "has_more": False})
        if endpoint == "files/upload":
            data = request.data
            assert isinstance(data, bytes)
            mode = fields["mode"]
            if isinstance(mode, dict) and mode["update"] != self.files[path][1]:
                return failure(409, {"error_summary": "path/conflict/"})
            self.writes += 1
            self.files[path] = data, f"rev{self.writes}"
        if path not in self.files:
            return failure(409, {"error_summary": "path/not_found/"})
        data, revision = self.files[path]
        if endpoint == "files/delete_v2":
            del self.files[path]
        if endpoint == "files/download":
            return Answer(data, {"Dropbox-API-Result": json.dumps({"rev": revision})})
        return Answer({"rev": revision})

    def covers(self) -> dict[str, bytes]:
        return {
            path.rpartition("/")[2]: data
            for path, (data, _) in self.files.items()
            if "wlib-covers" in path
        }


class FakeDrive:
    def __init__(self) -> None:
        self.files: dict[str, tuple[str, bytes]] = {}
        self.pending: str = ""
        self.last: int = 0

    def _add(self, name: str, data: bytes) -> str:
        self.last += 1
        self.files[str(self.last)] = name, data
        return str(self.last)

    def _describe(self, file_id: str) -> dict[str, object]:
        import hashlib

        name, data = self.files[file_id]
        return item(
            file_id,
            name,
            size=str(len(data)),
            md5Checksum=hashlib.md5(data).hexdigest(),
        )

    def __call__(self, request: Request) -> object:
        address = urlparse(request.full_url)
        query, method = parse_qs(address.query), request.get_method()
        data = request.data if isinstance(request.data, bytes) else b""
        file_id = unquote(address.path.rpartition("/")[2])
        if query.get("uploadType") == ["multipart"]:
            _, head, body = data.split(b"\r\n\r\n", 2)
            name = json.loads(head.split(b"\r\n--")[0])["name"]
            return Answer(
                self._describe(self._add(name, body.rpartition(b"\r\n--")[0]))
            )
        if query.get("uploadType") == ["resumable"] and method == "POST":
            self.pending = json.loads(data)["name"]
            return Answer(b"", {"Location": DRIVE_UPLOAD + "?uploadType=resumable"})
        if method == "PUT":
            return Answer(self._describe(self._add(self.pending, data)))
        if file_id == "files":
            wanted = re.search(r"name='([^']*)'", query["q"][0])
            return Answer(
                {
                    "files": [
                        self._describe(number)
                        for number, (name, _) in self.files.items()
                        if wanted is None or name == wanted[1]
                    ]
                }
            )
        if "/revisions" in address.path:
            return Answer({"revisions": []})
        if file_id not in self.files:
            return failure(404)
        if method == "DELETE":
            del self.files[file_id]
            return Answer(b"")
        if method == "PATCH":
            self.files[file_id] = self.files[file_id][0], data
            return Answer(self._describe(file_id))
        return Answer(self.files[file_id][1])

    def covers(self) -> dict[str, bytes]:
        return {
            name.removeprefix(DRIVE_PREFIX): data
            for name, data in self.files.values()
            if name.startswith(DRIVE_PREFIX)
        }


@pytest.mark.parametrize("service", ["dropbox", "gdrive"])
def test_covers_move_between_two_computers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, service: str
) -> None:
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test")
    fake = FakeDropbox() if service == "dropbox" else FakeDrive()
    _ = serve(monkeypatch, fake)
    unused = tmp_path / "unused"
    unused.mkdir()
    a, b = (CoverComputer(tmp_path, name, unused, monkeypatch) for name in "ab")
    for computer in (a, b):
        computer.use()
        computer.manager._reset_connection(
            {
                "sync_location": service,
                "sync_folder_path": "",
                f"sync_{service}_refresh_token": "refresh",
            }
        )
        computer.share(True)
    _ = a.add()
    _ = a.add("Large")
    a.set_cover("one")
    a.set_cover("x" * DRIVE_MULTIPART_MAX, "Large")
    a.settle()
    b.settle()
    assert b.shown() == png("one") and b.shown("Large") == a.shown("Large")
    assert len(fake.covers()) == 2
    b.set_cover("two")
    b.settle()
    a.settle()
    assert a.shown() == png("two")
    a.use()
    assert a.manager.set_passphrase("secret")["success"]
    a.settle()
    a.settle()
    names = [name for name in fake.covers() if name.endswith(".wlibcover")]
    assert len(names) == 2 and not any(
        b"PNG" in data[:200] for name, data in fake.covers().items() if name in names
    )
    assert b.sync() == "needs_passphrase"
    assert b.manager.unlock("secret")["success"]
    b.set_cover("three")
    b.settle("use-local")
    a.settle()
    assert a.shown() == png("three") and a.known() == b.known()
    assert not list(unused.iterdir())
    assert database.get_setting("sync_last_error") in ("", None)
