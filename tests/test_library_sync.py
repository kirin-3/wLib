# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import errno
import io
import json
import os
import shutil
import subprocess
import sys
import time
import types
from unittest.mock import MagicMock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

import pytest

import core
from core import database
from core.api import Api
from core.library_backup import build_sync_backup, encrypt_library_backup
from core.library_sync import (
    DropboxLocation,
    FolderLocation,
    GoogleDriveLocation,
    SyncConflict,
    SyncError,
    SyncManager,
    _gdrive_client_secret,
    timestamp,
    utc_now,
)
from core.sync_errors import folder_error


@pytest.fixture(autouse=True)
def sync_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "library.db"))
    database.init_db()


class MemoryLocation:
    def __init__(self, backup=None):
        self.data = json.dumps(backup).encode() if backup is not None else None
        self.rev = "1" if self.data else None
        self.reads = self.writes = 0
        self.unavailable = False

    def revision(self):
        if self.unavailable:
            raise SyncError("Unavailable")
        return self.rev

    def read(self):
        self.reads += 1
        return self.data, self.rev

    def write(self, data, expected_revision):
        if expected_revision != self.rev:
            raise SyncConflict()
        self.data = data
        self.writes += 1
        self.rev = str(int(self.rev or 0) + 1)
        return self.rev

    def change(self, backup):
        self.data = json.dumps(backup).encode()
        self.rev = str(int(self.rev or 0) + 1)


def remote_backup(title="Remote", modified="2026-10-09T10:00:00Z"):
    backup = build_sync_backup(modified, "remote-device")
    backup["games"] = (
        [
            {
                "metadata": {"title": title, "developer": "Dev"},
                "user_state": {"rating": "7"},
            }
        ]
        if title
        else []
    )
    return backup


def manager(location):
    database.update_setting("sync_location", "folder")
    return SyncManager(location)


def test_first_push_idle_and_local_change():
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Local", "/local.exe")
    assert sync.run()["state"] == "idle"
    assert location.writes == 1
    assert sync.run()["state"] == "idle"
    assert location.reads == 0 and location.writes == 1
    database.update_game(game_id, {"rating": "9"})
    assert sync.local_changed()
    sync.run()
    assert location.writes == 2
    assert json.loads(location.data)["games"][0]["user_state"]["rating"] == "9"


def test_last_installed_at_advances_local_sync_timestamp():
    game_id = database.add_game("Installed game", "")
    previous = "2000-01-01T00:00:00.000Z"
    database.update_setting("sync_local_modified_at", previous)

    database.update_game(game_id, {"last_installed_at": "2026-11-29T16:30:00+03:00"})

    assert database.get_setting("sync_local_modified_at") > previous


def test_last_installed_at_sync_push_and_pull():
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Installed game", "")
    installed_at = "2026-11-29T16:30:00+03:00"
    database.update_game(game_id, {"last_installed_at": installed_at})
    assert sync.run()["state"] == "idle"

    backup = json.loads(location.data)
    state = backup["games"][0]["user_state"]
    assert state["last_installed_at"] == installed_at

    remote_time = "2026-11-30T18:30:00+03:00"
    state["last_installed_at"] = remote_time
    backup["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    location.change(backup)
    assert sync.run()["state"] == "idle"
    assert database.get_all_games()[0]["last_installed_at"] == remote_time

    state["last_installed_at"] = ""
    backup["sync"]["modified_at"] = "2099-01-02T00:00:00Z"
    location.change(backup)
    assert sync.run()["state"] == "idle"
    assert database.get_all_games()[0]["last_installed_at"] == remote_time


def test_finished_version_round_trips_between_libraries(tmp_path, monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Synced", "/synced.exe", version="0.5")
    database.update_game(game_id, {"play_status": "Completed"})
    assert sync.run()["state"] == "idle"

    pushed = json.loads(location.data)
    assert pushed["games"][0]["user_state"]["finished_version"] == "0.5"

    # A second library pulls the same sync file and receives the value.
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "other-library.db"))
    database.init_db()
    other = manager(location)
    assert other.run()["state"] == "idle"
    game = database.get_all_games()[0]
    assert game["title"] == "Synced"
    assert game["finished_version"] == "0.5"


def test_rating_count_sync_round_trip_and_old_sync_backfill(tmp_path, monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game(
        "Synced Rated",
        "/synced.exe",
        f95_url="https://f95zone.to/threads/synced-rated.810/",
    )
    database.update_game(
        game_id,
        {
            "rating": "4.6/5 (120 reviews)",
            "rating_count": 120,
            "rating_updated_at": "2026-11-01T10:00:00+00:00",
        },
    )
    assert sync.run()["state"] == "idle"
    pushed = json.loads(location.data)
    assert pushed["games"][0]["user_state"]["rating_count"] == 120

    # A second library pulls and receives rating_count.
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "other-library.db"))
    database.init_db()
    other = manager(location)
    assert other.run()["state"] == "idle"
    game = database.get_all_games()[0]
    assert game["rating_count"] == 120

    # A remote update from an older wLib (no rating_count key) parses count from text.
    old_remote = json.loads(location.data)
    old_remote["sync"]["modified_at"] = "2026-11-25T12:00:00Z"
    old_remote["games"][0]["user_state"]["rating"] = "4.7/5 (1,350 reviews)"
    del old_remote["games"][0]["user_state"]["rating_count"]
    location.change(old_remote)
    assert other.run()["state"] == "idle"
    assert database.get_all_games()[0]["rating_count"] == 1350


def test_screenshots_round_trip_between_libraries(tmp_path, monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game(
        "Shots", "/shots.exe", f95_url="https://f95zone.to/threads/shots.400/"
    )
    conn = database.get_connection()
    conn.execute(
        "UPDATE games SET screenshots = ? WHERE id = ?",
        ('["https://example.com/sync-a.png"]', game_id),
    )
    conn.commit()
    conn.close()
    assert sync.run()["state"] == "idle"

    pushed = json.loads(location.data)
    assert pushed["games"][0]["metadata"]["screenshots"] == [
        "https://example.com/sync-a.png"
    ]

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "other-library.db"))
    database.init_db()
    other = manager(location)
    assert other.run()["state"] == "idle"
    game = database.get_all_games()[0]
    assert game["screenshots"] == ["https://example.com/sync-a.png"]


@pytest.mark.parametrize("choice", ["use-remote", "use-local", "merge-once"])
def test_first_connection_choice(choice):
    database.add_game("Local", "/local.exe", developer="Dev")
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    assert sync.run()["state"] == "needs_choice"
    assert [game["title"] for game in database.get_all_games()] == ["Local"]
    assert location.writes == 0
    sync.run(choice)
    titles = {game["title"] for game in database.get_all_games()}
    assert titles == (
        {"Remote"}
        if choice == "use-remote"
        else {"Local", "Remote"}
        if choice == "merge-once"
        else {"Local"}
    )
    assert location.writes == (0 if choice == "use-remote" else 1)


@pytest.mark.parametrize("local_empty", [True, False])
def test_empty_side_automatic(local_empty):
    if not local_empty:
        database.add_game("Local", "/local.exe")
    location = MemoryLocation(remote_backup("Remote" if local_empty else ""))
    sync = manager(location)
    assert sync.run()["state"] == "idle"
    assert len(database.get_all_games()) == 1
    assert location.writes == (0 if local_empty else 1)


@pytest.mark.parametrize("remote_newer", [True, False])
@pytest.mark.parametrize(
    ("choice", "rating", "writes"),
    [("use-remote", "7", 0), ("use-local", "9", 1), ("merge-once", "7", 1)],
)
def test_both_changed_asks_instead_of_newest_wins(remote_newer, choice, rating, writes):
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    game = database.get_all_games()[0]
    database.update_game(game["id"], {"rating": "9"})
    database.update_setting("sync_local_modified_at", "2026-10-09T12:00:00Z")
    location.change(
        remote_backup(
            modified=(
                "2026-10-09T13:00:00Z" if remote_newer else "2026-10-09T11:00:00Z"
            )
        )
    )
    status = sync.run()
    # Neither side's change time decides: one of them would be lost silently.
    assert status["state"] == "needs_choice"
    assert status["choice_reason"] == "conflict"
    assert database.get_all_games()[0]["rating"] == "9"
    assert location.writes == 0
    reads = location.reads
    # The watcher and the exit push keep the question open without
    # downloading the file again.
    assert sync.run(push_only=True)["state"] == "needs_choice"
    assert location.reads == reads and location.writes == 0

    assert sync.run(choice)["state"] == "idle"
    assert database.get_all_games()[0]["rating"] == rating
    assert location.writes == writes
    assert sync.run()["state"] == "idle"


def test_rewritten_remote_with_same_content_is_not_a_conflict():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    game = database.get_all_games()[0]
    database.update_game(game["id"], {"rating": "9"})
    # A sync tool rewrote the file: new revision, same change time.
    location.change(remote_backup())
    assert sync.run()["state"] == "idle"
    assert location.writes == 1
    assert json.loads(location.data)["games"][0]["user_state"]["rating"] == "9"


def test_rewritten_remote_without_local_changes_is_read_once():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    location.change(remote_backup())
    assert sync.run()["state"] == "idle"
    reads = location.reads
    assert sync.run()["state"] == "idle"
    assert location.reads == reads and location.writes == 0
    assert [game["title"] for game in database.get_all_games()] == ["Remote"]


def test_remote_that_empties_the_library_asks_first():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    location.change(remote_backup(title="", modified="2026-10-09T11:00:00Z"))
    status = sync.run()
    assert status["state"] == "needs_choice"
    assert status["choice_reason"] == "removal"
    assert [game["title"] for game in database.get_all_games()] == ["Remote"]
    assert sync.run("use-local")["state"] == "idle"
    assert json.loads(location.data)["games"][0]["metadata"]["title"] == "Remote"


def test_new_empty_device_does_not_push_an_empty_library():
    location = MemoryLocation()
    sync = manager(location)
    assert sync.run()["state"] == "idle"
    assert location.writes == 0
    database.add_game("Local", "/local.exe")
    sync.run()
    assert location.writes == 1


def test_choice_is_refused_when_nothing_is_pending():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    assert sync.run("use-local")["error_code"] == "invalid_sync_choice"


def test_remote_only_and_unavailable_leave_local_untouched():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    location.change(remote_backup("Replacement", "2026-10-09T11:00:00Z"))
    sync.run()
    assert database.get_all_games()[0]["title"] == "Replacement"
    location.unavailable = True
    before = database.get_all_games()
    assert sync.run()["state"] == "offline"
    assert database.get_all_games() == before


def test_encrypted_join_changed_passphrase_and_disable():
    location = MemoryLocation(encrypt_library_backup(remote_backup(), "first"))
    sync = manager(location)
    assert sync.run()["state"] == "needs_passphrase"
    assert location.writes == 0 and database.get_all_games() == []
    assert sync.unlock("wrong")["error_code"] == "decrypt_failed"
    assert sync.unlock("first")["success"]
    sync.run()
    assert database.get_setting("sync_encryption_key")
    assert "first" not in sync.status().values()
    database.update_game(database.get_all_games()[0]["id"], {"rating": "8"})
    location.change(
        encrypt_library_backup(remote_backup(modified="2026-10-09T11:00:00Z"), "second")
    )
    assert sync.run()["state"] == "needs_passphrase"
    assert location.writes == 0
    assert sync.unlock("second")["success"]
    # The local rating edit and the re-encrypted remote both changed.
    assert sync.run()["state"] == "needs_choice"
    assert sync.run("use-remote")["state"] == "idle"
    assert sync.set_passphrase(None)["success"]
    sync.run()
    assert json.loads(location.data)["format"] == "wlib.library_migration"
    assert not database.get_setting("sync_encryption_key")
    assert sync.set_passphrase("new")["success"]
    sync.run()
    assert json.loads(location.data)["format"] == "wlib.encrypted"


def test_folder_atomic_backup_conflict_missing(tmp_path):
    location = FolderLocation(str(tmp_path))
    assert location.revision() is None
    rev = location.write(b"one", None)
    assert location.read() == (b"one", rev)
    location.write(b"two", rev)
    assert (tmp_path / "wlib-library.json.bak").read_bytes() == b"one"
    with pytest.raises(SyncConflict):
        location.write(b"bad", rev)
    assert not (tmp_path / "wlib-library.json.tmp").exists()
    with pytest.raises(SyncError):
        FolderLocation(str(tmp_path / "missing")).revision()
    assert not (tmp_path / "missing").exists()


def test_folder_backup_copy_delete_race_is_conflict(tmp_path, monkeypatch):
    import shutil

    location = FolderLocation(str(tmp_path))
    rev = location.write(b"one", None)
    real_copy2 = shutil.copy2
    deleted = False

    def vanish(src, dst, *args, **kwargs):
        # A cloud client or the user deletes the file between the revision
        # check and the .bak copy.
        nonlocal deleted
        if not deleted:
            deleted = True
            src.unlink()
            raise FileNotFoundError(str(src))
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy2", vanish)
    with pytest.raises(SyncConflict):
        location.write(b"two", rev)
    assert deleted is True
    assert location.revision() is None
    assert list(tmp_path.glob("wlib-library.json.tmp.*")) == []
    # The retry the manager performs next sees a missing file and pushes.
    assert location.write(b"three", None) == location.revision()
    assert (tmp_path / "wlib-library.json").read_bytes() == b"three"


def response(payload, headers=None):
    result = MagicMock()
    result.__enter__.return_value = result
    result.read.return_value = (
        payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    )
    result.headers = headers or {}
    return result


def http_error(code, payload=None, headers=None):
    return HTTPError(
        "https://api.dropboxapi.com/2/test",
        code,
        "error",
        headers or {},
        io.BytesIO(json.dumps(payload or {}).encode()),
    )


def test_dropbox_refresh_revision_download_and_upload(monkeypatch, capsys):
    calls = []
    replies = iter(
        [
            response({"access_token": "sentinel-dropbox-access", "expires_in": 300}),
            http_error(409, {"error_summary": "path/not_found/test"}),
            response({"rev": "one"}),
            response(b"file", {"Dropbox-API-Result": '{"rev":"one"}'}),
            response({"rev": "two"}),
            response({"rev": "three"}),
        ]
    )

    def urlopen(request, **kwargs):
        calls.append(request)
        result = next(replies)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    location = DropboxLocation("sentinel-dropbox-refresh")
    assert location.revision() is None
    assert location.revision() == "one"
    assert location.read() == (b"file", "one")
    assert location.write(b"new", None) == "two"
    assert location.write(b"updated", "two") == "three"
    assert json.loads(calls[-2].get_header("Dropbox-api-arg"))["mode"] == "add"
    assert json.loads(calls[-1].get_header("Dropbox-api-arg"))["mode"] == {
        ".tag": "update",
        "update": "two",
    }
    assert (
        json.loads(calls[-1].get_header("Dropbox-api-arg"))["path"]
        == "/wlib-library.json"
    )
    assert b"client_secret" not in calls[0].data
    output = capsys.readouterr()
    assert "sentinel-dropbox" not in output.out + output.err


def test_dropbox_401_conflict_network(monkeypatch):
    mock = MagicMock(
        side_effect=[
            response({"access_token": "a"}),
            http_error(401),
            response({"access_token": "b"}),
            response({"rev": "r"}),
        ]
    )
    monkeypatch.setattr("urllib.request.urlopen", mock)
    location = DropboxLocation("refresh")
    assert location.revision() == "r"
    mock.side_effect = http_error(409)
    with pytest.raises(SyncConflict):
        location.write(b"file", "r")
    mock.side_effect = URLError("credential should never surface")
    with pytest.raises(SyncError) as error:
        location.revision()
    assert "credential" not in str(error.value)


def test_pkce_state_expiry_exchange_and_disconnect(monkeypatch):
    sync = SyncManager()
    assert sync.connect_dropbox()["error_code"] == "callback_unavailable"
    sync.server_available = True
    url = sync.connect_dropbox()["url"]
    query = parse_qs(urlparse(url).query)
    assert query["code_challenge_method"] == ["S256"]
    assert query["token_access_type"] == ["offline"]
    assert sync.complete_dropbox("code", "wrong")["error_code"] == "invalid_oauth_state"
    pending = sync._pending
    sync._pending = (pending[0], pending[1], time.monotonic() - 1, pending[3])
    assert sync.complete_dropbox("code", pending[0])["success"] is False
    query = parse_qs(urlparse(sync.connect_dropbox()["url"]).query)
    monkeypatch.setattr(
        "core.library_sync._token_request",
        lambda *args: {"refresh_token": "secret", "access_token": "access"},
    )
    monkeypatch.setattr(DropboxLocation, "account_name", lambda self: "Tester")
    assert sync.complete_dropbox("code", query["state"][0])["success"]
    assert database.get_setting("sync_dropbox_refresh_token") == "secret"
    assert sync.status()["account"] == "Tester"
    assert "secret" not in json.dumps(sync.status())
    monkeypatch.setattr(
        DropboxLocation, "revoke", MagicMock(side_effect=SyncError("offline"))
    )
    sync.disconnect()
    assert not database.get_setting("sync_dropbox_refresh_token")
    assert sync.status()["state"] == "off"


def gdrive_urlopen(monkeypatch, replies):
    calls = []
    queue = iter(replies)

    def urlopen(request, **kwargs):
        calls.append(request)
        result = next(queue)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    return calls


def no_gdrive_secret(monkeypatch):
    monkeypatch.delenv("WLIB_GDRIVE_CLIENT_SECRET", raising=False)
    # A generated module on disk is also bound as an attribute of the package.
    monkeypatch.delattr(core, "_gdrive_secret", raising=False)
    monkeypatch.setitem(sys.modules, "core._gdrive_secret", None)


def test_gdrive_client_secret_sources(monkeypatch):
    no_gdrive_secret(monkeypatch)
    assert _gdrive_client_secret() == ""
    module = types.ModuleType("core._gdrive_secret")
    module.CLIENT_SECRET = "from-module"
    monkeypatch.setitem(sys.modules, "core._gdrive_secret", module)
    assert _gdrive_client_secret() == "from-module"
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "from-env")
    assert _gdrive_client_secret() == "from-env"


def test_gdrive_secret_module_is_gitignored():
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, ".gitignore"), encoding="utf-8") as ignore:
        assert "core/_gdrive_secret.py" in ignore.read().splitlines()


def test_gdrive_refresh_lookup_download_and_upload(monkeypatch, capsys):
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test-secret")
    calls = gdrive_urlopen(
        monkeypatch,
        [
            response({"access_token": "access", "expires_in": 300}),
            response({"files": []}),
            response(
                {
                    "files": [
                        {"id": "early", "md5Checksum": "5"},
                        {"id": "late", "md5Checksum": "9"},
                    ]
                }
            ),
            response({"files": [{"id": "early", "md5Checksum": "5"}]}),
            response(b"file"),
            response({"files": []}),
            response({"md5Checksum": "1"}),
            response({"files": [{"id": "early", "md5Checksum": "1"}]}),
            response({"md5Checksum": "2"}),
        ],
    )
    location = GoogleDriveLocation("refresh")
    assert location.revision() is None
    assert location.revision() == "5"
    assert location.read() == (b"file", "5")
    assert location.write(b"new", None) == "1"
    assert location.write(b"updated", "1") == "2"
    refresh = parse_qs(calls[0].data.decode())
    assert refresh["client_secret"] == ["test-secret"]
    assert refresh["refresh_token"] == ["refresh"]
    assert refresh["grant_type"] == ["refresh_token"]
    lookup = parse_qs(urlparse(calls[1].full_url).query)
    assert lookup["spaces"] == ["appDataFolder"]
    assert lookup["orderBy"] == ["createdTime"]
    # Content checksum, not Drive's `version`, which keeps rising after an upload.
    assert lookup["fields"] == ["files(id,md5Checksum)"]
    assert "trashed=false" in lookup["q"][0] and "wlib-library.json" in lookup["q"][0]
    assert calls[1].get_header("Authorization") == "Bearer access"
    assert "files/early?alt=media" in calls[4].full_url
    create, update = calls[6], calls[8]
    assert create.get_method() == "POST"
    assert "uploadType=multipart" in create.full_url
    assert b'"parents": ["appDataFolder"]' in create.data and b"new" in create.data
    assert create.get_header("Content-type").startswith("multipart/related")
    assert update.get_method() == "PATCH"
    assert "files/early?uploadType=media" in update.full_url
    assert update.data == b"updated"
    assert "fields=md5Checksum" in update.full_url
    assert "fields=md5Checksum" in create.full_url
    output = capsys.readouterr()
    for secret in ("test-secret", "refresh", "access"):
        assert secret not in output.out + output.err


def test_gdrive_conflicts_401_and_errors(monkeypatch):
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test-secret")
    mock = MagicMock(
        side_effect=[
            response({"access_token": "a"}),
            response({"files": [{"id": "f", "md5Checksum": "7"}]}),
            response({"files": [{"id": "f", "md5Checksum": "7"}]}),
            http_error(401),
            response({"access_token": "b"}),
            response({"files": [{"id": "f", "md5Checksum": "8"}]}),
        ]
    )
    monkeypatch.setattr("urllib.request.urlopen", mock)
    location = GoogleDriveLocation("refresh")
    with pytest.raises(SyncConflict):
        location.write(b"file", "6")
    with pytest.raises(SyncConflict):
        location.write(b"file", None)
    assert location.revision() == "8"
    mock.side_effect = URLError("credential should never surface")
    with pytest.raises(SyncError) as error:
        location.revision()
    assert "credential" not in str(error.value)
    mock.side_effect = http_error(403, {"error": "credential should never surface"})
    with pytest.raises(SyncError) as error:
        location.revision()
    assert "credential" not in str(error.value)
    assert error.value.error_code == "gdrive_request_failed"


def test_gdrive_account_name_and_revoke(monkeypatch):
    calls = gdrive_urlopen(
        monkeypatch,
        [
            response({"access_token": "a"}),
            response(
                {"user": {"displayName": "Name", "emailAddress": "me@example.com"}}
            ),
            response({"user": {"displayName": "Name"}}),
            response({}),
            response(b""),
        ],
    )
    location = GoogleDriveLocation("refresh")
    assert location.account_name() == "me@example.com"
    assert location.account_name() == "Name"
    assert location.account_name() == "Google Drive"
    location.revoke()
    assert calls[-1].full_url == "https://oauth2.googleapis.com/revoke"
    assert parse_qs(calls[-1].data.decode()) == {"token": ["refresh"]}


def test_gdrive_unavailable_reasons(monkeypatch):
    no_gdrive_secret(monkeypatch)
    sync = SyncManager()
    sync.server_available = True
    status = sync.status()
    assert status["gdrive_available"] is False
    assert "credentials" in status["gdrive_unavailable_reason"]
    assert sync.connect_gdrive()["error_code"] == "gdrive_unavailable"
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test-secret")
    sync.server_available = False
    status = sync.status()
    assert status["gdrive_available"] is False
    assert "callback server" in status["gdrive_unavailable_reason"]
    assert sync.connect_gdrive()["success"] is False
    sync.server_available = True
    assert sync.status()["gdrive_available"] is True


def test_gdrive_signin_state_exchange_and_disconnect(monkeypatch):
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test-secret")
    sync = SyncManager()
    sync.server_available = True
    query = parse_qs(urlparse(sync.connect_gdrive()["url"]).query)
    assert query["scope"] == ["https://www.googleapis.com/auth/drive.appdata"]
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["http://127.0.0.1:8183/gdrive/callback"]
    assert "client_secret" not in query
    assert sync.complete_gdrive("code", "wrong")["error_code"] == "invalid_oauth_state"
    # A Dropbox callback must not complete a pending Google sign-in.
    result = sync.complete_dropbox("code", query["state"][0])
    assert result["error_code"] == "invalid_oauth_state"
    assert sync.status()["connecting"] is True
    monkeypatch.setattr(
        "core.library_sync._token_request", lambda *args: {"access_token": "access"}
    )
    result = sync.complete_gdrive("code", query["state"][0])
    assert result["error_code"] == "gdrive_auth_failed"
    assert not database.get_setting("sync_gdrive_refresh_token")
    query = parse_qs(urlparse(sync.connect_gdrive()["url"]).query)
    monkeypatch.setattr(
        "core.library_sync._token_request",
        lambda *args: {"refresh_token": "secret", "access_token": "access"},
    )
    monkeypatch.setattr(
        GoogleDriveLocation, "account_name", lambda self: "me@example.com"
    )
    assert sync.complete_gdrive("code", query["state"][0])["success"]
    assert database.get_setting("sync_gdrive_refresh_token") == "secret"
    status = sync.status()
    assert status["location"] == "gdrive" and status["account"] == "me@example.com"
    assert "secret" not in json.dumps(status)
    # Reconnecting shares the old grant, so the old token must not be revoked.
    monkeypatch.setattr(
        "urllib.request.urlopen",
        MagicMock(side_effect=AssertionError("reconnect must not revoke")),
    )
    query = parse_qs(urlparse(sync.connect_gdrive()["url"]).query)
    assert sync.complete_gdrive("code", query["state"][0])["success"]
    calls = gdrive_urlopen(monkeypatch, [response(b"")])
    sync.disconnect()
    assert [call.full_url for call in calls] == ["https://oauth2.googleapis.com/revoke"]
    assert not database.get_setting("sync_gdrive_refresh_token")
    assert not database.get_setting("sync_gdrive_account")
    assert sync.status()["state"] == "off"


def test_exit_push_only_changes_and_off():
    location = MemoryLocation()
    sync = manager(location)
    database.add_game("Local", "/local.exe")
    sync.finish()
    assert location.writes == 1
    sync.finish()
    assert location.writes == 1
    sync.disconnect()
    sync.finish()
    assert location.writes == 1


def test_exit_push_waits_for_a_run_holding_the_lock():
    import threading

    location = MemoryLocation()
    sync = manager(location)
    database.add_game("Local", "/local.exe")
    # A sync run grabs the lock just before the final push; the push must
    # queue behind it instead of being skipped.
    changed = sync.local_changed
    grabbed = threading.Event()

    def other_run():
        with sync._lock:
            grabbed.set()
            time.sleep(0.2)

    def local_changed():
        threading.Thread(target=other_run, daemon=True).start()
        grabbed.wait(5)
        return changed()

    sync.local_changed = local_changed
    sync.finish()
    assert location.writes == 1


def test_push_only_never_pulls_first_or_remote_changes():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    database.update_setting("enable_logging", "true")
    sync.run(push_only=True)
    assert database.get_all_games() == [] and location.writes == 0
    sync.run()
    before = database.get_all_games()
    location.change(remote_backup("Changed remotely", "2026-10-09T13:00:00Z"))
    sync.run(push_only=True)
    assert database.get_all_games() == before and location.writes == 0


def test_auto_push_keeps_a_pending_first_choice_without_rereading():
    database.add_game("Local", "/local.exe", developer="Dev")
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    assert sync.run()["state"] == "needs_choice"
    assert location.reads == 1

    # The 60-second watcher keeps firing while the dialog waits; an unchanged
    # remote must not be downloaded and decrypted again.
    assert sync.run(push_only=True)["state"] == "needs_choice"
    assert location.reads == 1 and location.writes == 0

    # A changed remote is read again. If it is now empty, the push proceeds as
    # the full first-connection contract does.
    location.change(remote_backup(title=""))
    assert sync.run(push_only=True)["state"] == "idle"
    assert location.reads == 2 and location.writes == 1
    assert [game["title"] for game in database.get_all_games()] == ["Local"]


def test_auto_push_reads_a_newer_remote_once_while_local_edits_wait():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    database.add_game("Local edit", "/local.exe")
    location.change(remote_backup("Newer remote", "2099-01-01T00:00:00Z"))
    reads = location.reads
    # Both sides changed, so the user picks. The watcher must not download
    # the file again every minute meanwhile, or push over it.
    for _ in range(3):
        assert sync.run(push_only=True)["state"] == "needs_choice"
    assert location.reads == reads + 1 and location.writes == 0
    assert sync.run()["state"] == "needs_choice"
    assert location.reads == reads + 1
    sync.run("use-remote")
    assert location.reads == reads + 2
    assert [game["title"] for game in database.get_all_games()] == ["Newer remote"]


def test_auto_push_reads_a_newer_remote_once_without_local_edits():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    location.change(remote_backup("Newer remote", "2099-01-01T00:00:00Z"))
    reads = location.reads
    # Only a full sync applies a newer remote; push-only runs read it once.
    for _ in range(3):
        sync.run(push_only=True)
    assert location.reads == reads + 1 and location.writes == 0
    sync.run()
    assert [game["title"] for game in database.get_all_games()] == ["Newer remote"]


def test_auto_push_on_first_connection_pushes_to_an_empty_remote():
    database.add_game("Local", "/local.exe", developer="Dev")
    location = MemoryLocation(remote_backup(title=""))
    sync = manager(location)
    assert sync.run(push_only=True)["state"] == "idle"
    assert location.writes == 1


def test_auto_push_keeps_a_pending_passphrase_prompt():
    database.add_game("Local", "/local.exe", developer="Dev")
    location = MemoryLocation(encrypt_library_backup(remote_backup(), "phrase"))
    sync = manager(location)
    assert sync.run()["state"] == "needs_passphrase"
    assert location.reads == 1

    # A background push must not swap the unlock prompt for a library choice
    # it never decrypted, and has no reason to fetch the same file again.
    result = sync.run(push_only=True)
    assert result["state"] == "needs_passphrase"
    assert location.reads == 1 and location.writes == 0

    # Unlocking drops the remembered prompt; the next run decrypts and asks
    # for the library choice.
    assert sync.unlock("phrase")["state"] == "idle"
    assert sync.run(push_only=True)["state"] == "needs_choice"
    assert location.reads == 3


def test_api_sync_methods(tmp_path, monkeypatch):
    api = Api()
    location = MemoryLocation(remote_backup())
    api.library_sync._location_override = location
    # Exercise bridge calls synchronously without changing their public contracts.
    monkeypatch.setattr(api.library_sync, "start_run", api.library_sync.run)
    assert api.get_sync_status()["state"] == "off"
    assert api.set_sync_folder(str(tmp_path))["state"] == "idle"
    assert api.sync_now()["success"]
    assert api.resolve_sync_choice("bad")["error_code"] == "invalid_sync_choice"
    assert api.set_sync_passphrase("phrase")["success"]
    assert api.unlock_sync("phrase")["success"]
    api.library_sync.server_available = True
    monkeypatch.setattr(
        api, "open_in_browser", lambda url, kind="page": {"success": True}
    )
    assert api.connect_dropbox()["success"]
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test-secret")
    assert api.connect_gdrive()["success"]
    assert api.disconnect_sync()["state"] == "off"
    assert (
        api.set_sync_folder(str(tmp_path / "missing"))["error_code"]
        == "invalid_sync_folder"
    )
    json.dumps(api.get_sync_status())


@pytest.mark.parametrize("encrypted", [False, True])
def test_two_data_directories_folder_sync(tmp_path, monkeypatch, encrypted):
    folder = tmp_path / "shared"
    folder.mkdir()
    db_a, db_b = tmp_path / "a" / "wlib.db", tmp_path / "b" / "wlib.db"
    db_a.parent.mkdir()
    db_b.parent.mkdir()
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    database.init_db()
    game_a = database.add_game("Manual", "/a/game.exe")
    deleted_a = database.add_game("Deleted", "/a/deleted.exe")
    a = SyncManager()
    a.set_folder(str(folder))
    a.run()
    if encrypted:
        a.set_passphrase("shared phrase")
        a.run()
    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    database.init_db()
    database.add_game("Manual", "/b/game.exe", launch_mode="native")
    b = SyncManager()
    b.set_folder(str(folder))
    if encrypted:
        assert b.run()["state"] == "needs_passphrase"
        b.unlock("shared phrase")
    assert b.run()["state"] == "needs_choice"
    b.run("use-remote")
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    database.update_game(game_a, {"rating": "9"})
    database.delete_game(deleted_a)
    a.run()
    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    b.run()
    games = database.get_all_games()
    assert len(games) == 1 and games[0]["rating"] == "9"
    assert games[0]["exe_path"] == "/b/game.exe" and games[0]["launch_mode"] == "native"
    assert list((db_b.parent / "sync" / "snapshots").glob("*.json"))


def test_collections_and_presets_sync_between_data_directories(tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    db_a, db_b = tmp_path / "a" / "wlib.db", tmp_path / "b" / "wlib.db"
    db_a.parent.mkdir()
    db_b.parent.mkdir()
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    database.init_db()
    alpha = database.add_game("Alpha", "/a/alpha.exe")
    beta = database.add_game("Beta", "/a/beta.exe")
    database.create_collection("Backlog", alpha)
    database.create_collection("Best of")
    database.set_game_collections(beta, ["Backlog", "Best of"])
    preset = {
        "name": "Unity",
        "filterEngines": ["Unity"],
        "filterTagMatch": "any",
        "filterSourceMatch": "all",
        "orGroups": [
            {
                "filterInstallState": "wishlist",
                "filterStatuses": ["Not started"],
                "filterTagMatch": "any",
            }
        ],
        "sortBy": "rating",
        "sortDir": "desc",
    }
    assert Api().save_library_filter_presets([preset])["success"]
    assert Api().set_tag_color(" Sandbox ", "green")["success"]
    a = SyncManager()
    a.set_folder(str(folder))
    a.run()

    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    database.init_db()
    b = SyncManager()
    b.set_folder(str(folder))
    b.run()
    members = {game["title"]: game["collections"] for game in database.get_all_games()}
    assert database.get_collections() == ["Backlog", "Best of"]
    assert members == {"Alpha": ["Backlog"], "Beta": ["Backlog", "Best of"]}
    synced_presets = database.get_library_filter_presets()
    assert [p["name"] for p in synced_presets] == ["Unity"]
    assert synced_presets[0]["filterTagMatch"] == "any"
    assert synced_presets[0]["filterSourceMatch"] == "all"
    assert len(synced_presets[0]["orGroups"]) == 1
    assert synced_presets[0]["orGroups"][0]["filterOwnership"] == "wishlist"
    assert synced_presets[0]["orGroups"][0]["filterInstallState"] == ""
    assert synced_presets[0]["orGroups"][0]["filterStatuses"] == ["Not started"]
    assert synced_presets[0]["orGroups"][0]["filterTagMatch"] == "any"
    assert database.get_tag_colors() == {"sandbox": "green"}

    # Rename and change membership on B; A picks up both on its next sync.
    database.rename_collection("Backlog", "To play")
    beta_b = next(g for g in database.get_all_games() if g["title"] == "Beta")
    database.set_game_collections(int(str(beta_b["id"])), ["Best of"])
    b.run()
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    a.run()
    members = {game["title"]: game["collections"] for game in database.get_all_games()}
    assert database.get_collections() == ["To play", "Best of"]
    assert members == {"Alpha": ["To play"], "Beta": ["Best of"]}


@pytest.mark.parametrize("encrypted", [False, True])
def test_two_home_processes_folder_sync(tmp_path, encrypted):
    folder = tmp_path / "shared-processes"
    folder.mkdir()
    worker = """
import json, sys
from core import database
from core.library_sync import SyncManager
database.init_db()
action, folder, encrypted = sys.argv[1:]
sync = SyncManager()
if action == 'seed':
    database.add_game('Shared', '/a/game.exe')
    database.add_game('To delete', '/a/delete.exe')
    assert sync.set_folder(folder)['success']
    assert sync.run()['success']
    if encrypted == 'yes':
        assert sync.set_passphrase('process test phrase')['success']
        assert sync.run()['success']
elif action == 'join':
    database.add_game('Shared', '/b/game.exe', launch_mode='native')
    assert sync.set_folder(folder)['success']
    result = sync.run()
    if result['state'] == 'needs_passphrase':
        assert sync.unlock('process test phrase')['success']
        result = sync.run()
    assert result['state'] == 'needs_choice'
    assert sync.run('use-remote')['success']
elif action == 'edit':
    for game in database.get_all_games():
        if game['title'] == 'Shared': database.update_game(game['id'], {'rating': '9'})
        else: database.delete_game(game['id'])
    assert sync.run()['success']
else:
    assert sync.run()['success']
    games = database.get_all_games()
    assert len(games) == 1
    assert games[0]['rating'] == '9'
    assert games[0]['exe_path'] == '/b/game.exe'
    assert games[0]['launch_mode'] == 'native'
print(json.dumps({'success': True}))
"""
    for home, action in (("a", "seed"), ("b", "join"), ("a", "edit"), ("b", "verify")):
        environment = {
            **os.environ,
            "HOME": str(tmp_path / home),
            "LOCALAPPDATA": str(tmp_path / home),
        }
        environment.pop("WLIB_DATA_DIR", None)
        environment.pop("XDG_DATA_HOME", None)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                worker,
                action,
                str(folder),
                "yes" if encrypted else "no",
            ],
            env=environment,
            text=True,
            capture_output=True,
            check=True,
        )
        assert json.loads(result.stdout)["success"]


@pytest.mark.parametrize(
    ("provider", "cls", "error_code"),
    [
        ("dropbox", DropboxLocation, "dropbox_auth_failed"),
        ("gdrive", GoogleDriveLocation, "gdrive_auth_failed"),
    ],
)
def test_repeated_401_reports_expired_signin(monkeypatch, provider, cls, error_code):
    if provider == "gdrive":
        monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test-secret")
    mock = MagicMock(
        side_effect=[
            response({"access_token": "a", "expires_in": 300}),
            http_error(401),
            response({"access_token": "b", "expires_in": 300}),
            http_error(401),
        ]
    )
    monkeypatch.setattr("urllib.request.urlopen", mock)
    with pytest.raises(SyncError) as error:
        cls("refresh").revision()
    assert error.value.error_code == error_code


def test_folder_concurrent_writes_serialize(tmp_path, monkeypatch):
    import threading

    location = FolderLocation(str(tmp_path))
    rev = location.write(b"base", None)
    real_replace = os.replace
    entered_replace = threading.Event()
    rival_started = threading.Event()

    def hooked_replace(src, dst):
        # Pause the first writer between its final revision check and the
        # rename long enough for an unserialized rival to slip into that window.
        if threading.current_thread().name == "first-writer":
            entered_replace.set()
            assert rival_started.wait(5)
            time.sleep(0.2)
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", hooked_replace)
    outcomes: dict[str, object] = {}

    def first() -> None:
        try:
            outcomes["first"] = location.write(b"AAA", rev)
        except Exception as error:
            outcomes["first"] = type(error).__name__

    def rival() -> None:
        assert entered_replace.wait(10)
        rival_started.set()
        try:
            outcomes["rival"] = FolderLocation(str(tmp_path)).write(b"BBB", rev)
        except SyncConflict:
            outcomes["rival"] = "conflict"

    first_thread = threading.Thread(target=first, name="first-writer")
    rival_thread = threading.Thread(target=rival, name="rival-writer")
    first_thread.start()
    rival_thread.start()
    first_thread.join(30)
    rival_thread.join(30)
    # Exactly one writer wins; the loser must see SyncConflict, never a
    # silent clobber (or a crash on the other writer's temp file).
    assert outcomes.get("rival") == "conflict"
    assert isinstance(outcomes.get("first"), str) and outcomes["first"] != "conflict"
    assert (tmp_path / "wlib-library.json").read_bytes() == b"AAA"
    assert list(tmp_path.glob("wlib-library.json.tmp.*")) == []


def test_folder_write_survives_unsupported_flock(tmp_path, monkeypatch):
    import core.library_sync as library_sync

    def no_flock(*_args):
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(
        library_sync,
        "_fcntl_module",
        types.SimpleNamespace(flock=no_flock, LOCK_EX=2, LOCK_UN=8),
    )
    location = FolderLocation(str(tmp_path))
    assert location.write(b"data", None) == location.revision()
    assert (tmp_path / "wlib-library.json").read_bytes() == b"data"


@pytest.mark.parametrize("lock", ["none", "refused"])
def test_folder_write_without_a_lock_file_still_checks_the_revision(
    tmp_path, monkeypatch, lock
):
    import core.library_sync as library_sync

    def no_flock(*_args):
        raise OSError(95, "Operation not supported")

    # Windows has no fcntl; some network drives refuse the lock.
    without = types.SimpleNamespace(flock=no_flock, LOCK_EX=2, LOCK_UN=8)
    monkeypatch.setattr(
        library_sync, "_fcntl_module", None if lock == "none" else without
    )
    location = FolderLocation(str(tmp_path))
    first = location.write(b"one", None)
    with pytest.raises(SyncConflict):
        location.write(b"other", None)
    assert location.write(b"two", first) == location.revision()
    with pytest.raises(SyncConflict):
        location.write(b"three", first)
    assert (tmp_path / "wlib-library.json").read_bytes() == b"two"


def test_merge_once_triggers_on_pull_and_records_ambiguous():
    pulled = False

    def on_pull():
        nonlocal pulled
        pulled = True

    remote = remote_backup("Ambiguous Game")
    database.add_game("Ambiguous Game", "/game1.exe")
    database.add_game("Ambiguous Game", "/game2.exe")
    for g in database.get_all_games():
        database.update_game(g["id"], {"developer": "Dev"})

    location = MemoryLocation(remote)
    sync = SyncManager(location, on_pull=on_pull)
    database.update_setting("sync_location", "folder")

    res = sync.run("merge-once")
    assert res["success"]
    assert pulled is True
    assert (
        "more than one local game"
        in (database.get_setting("sync_last_error") or "").lower()
    )


def test_set_passphrase_monotonic_with_clock_skew(monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    database.add_game("Game", "/path.exe")
    sync.run()
    database.update_setting("sync_last_synced_at", "2026-10-10T12:00:00.000Z")
    database.update_setting("sync_local_modified_at", "2026-10-10T12:00:00.000Z")

    monkeypatch.setattr("core.library_sync.utc_now", lambda: "2026-10-09T00:00:00.000Z")
    res = sync.set_passphrase("newpass")
    assert res["success"]
    local_mod = database.get_setting("sync_local_modified_at")
    assert local_mod > "2026-10-10T12:00:00.000Z"
    assert local_mod == "2026-10-10T12:00:00.001Z"


def test_start_run_status_not_stuck_at_syncing_when_lock_held():
    location = MemoryLocation()
    sync = manager(location)
    import threading

    held = threading.Event()
    release = threading.Event()

    def hold_lock():
        with sync._lock:
            held.set()
            release.wait(timeout=2)

    t = threading.Thread(target=hold_lock)
    t.start()
    held.wait(timeout=1)

    res = sync.start_run()
    assert res["state"] == "syncing"

    release.set()
    t.join()
    if sync._worker:
        sync._worker.join(timeout=2)

    status = sync.status()
    assert status["state"] == "idle"


def test_open_signin_clears_pending_on_browser_failure():
    api = Api()
    api.library_sync.server_available = True
    api.open_in_browser = MagicMock(
        return_value={"success": False, "error": "No browser"}
    )
    result = api.connect_dropbox()
    assert not result["success"]
    assert result["error_code"] == "browser_failed"
    assert api.library_sync.status()["connecting"] is False


def test_folder_read_missing_is_conflict(tmp_path):
    location = FolderLocation(str(tmp_path))
    with open(tmp_path / "wlib-library.json", "wb") as f:
        _ = f.write(b'{"a": 1}')
    assert location.revision() is not None
    (tmp_path / "wlib-library.json").unlink()
    with pytest.raises(SyncConflict):
        _ = location.read()


def test_folder_delete_race_recovers_via_push(tmp_path):
    folder = tmp_path / "shared"
    folder.mkdir()
    sync = SyncManager()
    sync.set_folder(str(folder))
    database.add_game("Local", "/local.exe")
    assert sync.run()["state"] == "idle"
    last_rev = database.get_setting("sync_last_revision")
    assert last_rev
    real = FolderLocation(str(folder))
    # Externally replace with newer remote content so next run must read.
    new_doc = remote_backup("Remote", "2026-10-10T10:00:00Z")
    rev_after_external = real.write(json.dumps(new_doc).encode(), real.revision())
    assert rev_after_external != last_rev

    class DeleteRace:
        def __init__(self, inner: FolderLocation) -> None:
            self.inner = inner
            self.deleted = False

        def revision(self):
            rev = self.inner.revision()
            if not self.deleted:
                self.deleted = True
                (folder / "wlib-library.json").unlink()
            return rev

        def read(self):
            return self.inner.read()

        def write(self, data, expected_revision):
            return self.inner.write(data, expected_revision)

    sync._location_override = DeleteRace(FolderLocation(str(folder)))
    result = sync.run()
    assert result["state"] == "idle"
    assert result["success"]
    assert (folder / "wlib-library.json").exists()


def test_dropbox_download_not_found_is_conflict(monkeypatch):
    def fake_urlopen(request, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        if "oauth2" in url or "api.dropboxapi.com/oauth2" in url:
            return response({"access_token": "a", "expires_in": 300})
        raise http_error(409, {"error_summary": "path/not_found/.."})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(SyncConflict):
        _ = DropboxLocation("refresh").read()


def test_dropbox_download_bad_json_is_request_failed(monkeypatch):
    def fake_urlopen(request, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        if "oauth2" in url or "token" in url:
            return response({"access_token": "a", "expires_in": 300})
        raise HTTPError(
            "https://content.dropboxapi.com/2/files/download",
            409,
            "error",
            {},
            io.BytesIO(b"<html>not json</html>"),
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(SyncError) as exc:
        _ = DropboxLocation("refresh").read()
    assert exc.value.error_code == "dropbox_request_failed"


def test_gdrive_404_is_conflict(monkeypatch):
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test-secret")

    def fake_urlopen(request, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        if "oauth2.googleapis.com/token" in url:
            return response({"access_token": "a", "expires_in": 300})
        if "drive/v3/files?" in url:
            return response({"files": [{"id": "f", "md5Checksum": "abc"}]})
        raise http_error(404, {"error": "not found"})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(SyncConflict):
        _ = GoogleDriveLocation("refresh").read()
    with pytest.raises(SyncConflict):
        _ = GoogleDriveLocation("refresh").write(b"data", "abc")


def test_token_non_json_is_not_auth_failed(monkeypatch):
    # A captive portal or proxy page says nothing about the sign-in; it must
    # not tell the user to sign in again.
    monkeypatch.setattr(
        "core.library_sync._form_post", lambda url, params: b"<html>nope</html>"
    )
    from core.library_sync import _token_request

    with pytest.raises(SyncError) as exc:
        _ = _token_request(
            "https://example.com/token", {"a": "b"}, "Dropbox", "dropbox_auth_failed"
        )
    assert exc.value.error_code == "location_unavailable"


def test_token_offline_is_not_auth_failed(monkeypatch):
    from core.library_sync import _token_request

    def offline(url, params):
        raise URLError("no route")

    monkeypatch.setattr("core.library_sync._form_post", offline)
    with pytest.raises(SyncError) as exc:
        _ = _token_request("https://x/token", {}, "Dropbox", "dropbox_auth_failed")
    assert exc.value.error_code == "location_unavailable"

    def refused(url, params):
        raise http_error(400, {"error": "invalid_grant"})

    monkeypatch.setattr("core.library_sync._form_post", refused)
    with pytest.raises(SyncError) as exc:
        _ = _token_request("https://x/token", {}, "Dropbox", "dropbox_auth_failed")
    assert exc.value.error_code == "dropbox_auth_failed"

    def limited(url, params):
        raise http_error(429, {}, {"Retry-After": "120"})

    monkeypatch.setattr("core.library_sync._form_post", limited)
    with pytest.raises(SyncError) as exc:
        _ = _token_request("https://x/token", {}, "Dropbox", "dropbox_auth_failed")
    assert exc.value.error_code == "rate_limited"
    assert exc.value.retry_after == 120


def test_dropbox_full_and_rate_limit_are_not_conflicts(monkeypatch):
    mock = MagicMock(
        side_effect=[
            response({"access_token": "a", "expires_in": 3600}),
            http_error(409, {"error_summary": "path/insufficient_space/.."}),
        ]
    )
    monkeypatch.setattr("urllib.request.urlopen", mock)
    location = DropboxLocation("refresh")
    with pytest.raises(SyncError) as exc:
        location.write(b"file", "r")
    assert exc.value.error_code == "dropbox_full"
    mock.side_effect = [http_error(429, {}, {"Retry-After": "30"})]
    with pytest.raises(SyncError) as exc:
        location.write(b"file", "r")
    assert exc.value.error_code == "rate_limited"
    assert exc.value.retry_after == 30


def test_failed_run_schedules_backoff_and_success_schedules_pull():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    before = time.monotonic()
    sync._error(SyncError("offline"))
    assert sync._next_full_run >= before + 60
    sync._error(SyncError("offline"))
    assert sync._next_full_run >= before + 120
    sync._error(SyncError("slow down", "rate_limited", 900))
    assert sync._next_full_run >= before + 900
    sync.run()
    assert sync._failures == 0
    assert sync._next_full_run >= before + 300


def test_reconnect_same_account_keeps_sync_state(monkeypatch):
    sync = SyncManager()
    sync.server_available = True
    database.update_settings(
        {
            "sync_location": "dropbox",
            "sync_dropbox_refresh_token": "old",
            "sync_dropbox_account": "Tester",
            "sync_last_revision": "rev-1",
            "sync_last_synced_at": "2026-01-01T00:00:00Z",
            "sync_encryption_key": "key",
        }
    )
    query = parse_qs(urlparse(sync.connect_dropbox()["url"]).query)
    monkeypatch.setattr(
        "core.library_sync._token_request",
        lambda *args: {"refresh_token": "new", "access_token": "access"},
    )
    monkeypatch.setattr(DropboxLocation, "account_name", lambda self: "Tester")
    revoke = MagicMock()
    monkeypatch.setattr(DropboxLocation, "revoke", revoke)
    assert sync.complete_dropbox("code", query["state"][0])["success"]
    assert database.get_setting("sync_dropbox_refresh_token") == "new"
    assert database.get_setting("sync_last_revision") == "rev-1"
    assert database.get_setting("sync_encryption_key") == "key"
    revoke.assert_not_called()


def test_choice_when_not_first_is_rejected():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    assert sync.run()["state"] == "idle"
    result = sync.run("use-remote")
    assert result["success"] is False
    assert result["error_code"] == "invalid_sync_choice"


def test_api_resolve_choice_when_not_needed():
    api = Api()
    location = MemoryLocation(remote_backup())
    api.library_sync._location_override = location
    # Make Api synchronous for the test without changing contracts.
    api.library_sync.start_run = api.library_sync.run  # type: ignore[method-assign]
    database.update_setting("sync_location", "folder")
    assert api.sync_now()["state"] == "idle"
    result = api.resolve_sync_choice("use-remote")
    assert result["success"] is False
    assert result["error_code"] == "invalid_sync_choice"


def test_first_use_remote_with_empty_remote_wipes_local():
    database.add_game("Local", "/local.exe")
    location = MemoryLocation(remote_backup("", "2026-10-09T10:00:00Z"))
    sync = manager(location)
    result = sync.run("use-remote")
    assert result["success"]
    assert database.get_all_games() == []
    assert location.writes == 0


def test_gdrive_404_outside_file_request_is_request_failed(monkeypatch):
    monkeypatch.setenv("WLIB_GDRIVE_CLIENT_SECRET", "test-secret")

    def fake_urlopen(request, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        if "oauth2.googleapis.com/token" in url:
            return response({"access_token": "a", "expires_in": 300})
        raise http_error(404, {"error": "not found"})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(SyncError) as exc:
        _ = GoogleDriveLocation("refresh").revision()
    assert exc.value.error_code == "gdrive_request_failed"


def test_journal_push_pull_combines_matched_sessions_and_skip_marks_local_change():
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Journal", "/game", version="0.7")
    first = database.start_play_session(game_id, "0.7")
    database.record_play_tick(game_id, first, 300, True)
    assert sync.run()["state"] == "idle"
    pushed = json.loads(location.data)
    state = pushed["games"][0]["user_state"]
    assert state["last_played_version"] == "0.7"
    assert len(state["play_sessions"]) == 1
    database.update_game(game_id, {"skipped_version": "0.8"})
    assert sync.local_changed()
    sync.run()
    pushed = json.loads(location.data)
    assert pushed["games"][0]["user_state"]["skipped_version"] == "0.8"
    state = pushed["games"][0]["user_state"]
    added = {**state["play_sessions"][0], "started_at": "2026-01-01T10:00:00+00:00"}
    state["play_sessions"] = [added]
    state["last_played_version"] = "0.6"
    pushed["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    location.change(pushed)
    assert sync.run()["state"] == "idle"
    # Both sides' sessions, although the file has only the other one.
    assert len(database.get_play_sessions(game_id)) == 2
    assert database.get_all_games()[0]["last_played_version"] == "0.6"
    assert database.get_all_games()[0]["playtime_seconds"] == 600


def test_save_path_override_never_syncs_and_survives_a_pull(tmp_path, monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    url = "https://f95zone.to/threads/saver.500/"
    game_id = database.add_game("Saver", "/saver.exe", f95_url=url)
    database.update_game(game_id, {"save_path_override": "/secret/saves"})
    assert "save_path_override" not in database.SYNC_GAME_COLUMNS
    assert sync.run()["state"] == "idle"
    assert "/secret/saves" not in location.data.decode()
    assert "save_path_override" not in location.data.decode()

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "other-library.db"))
    database.init_db()
    other = manager(location)
    assert other.run()["state"] == "idle"
    pulled = database.get_all_games()[0]
    assert pulled["title"] == "Saver" and pulled["save_path_override"] == ""
    database.update_game(pulled["id"], {"save_path_override": "/other/saves"})

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "library.db"))
    database.update_game(game_id, {"rating": "9"})
    assert sync.run()["state"] == "idle"

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "other-library.db"))
    assert other.run()["state"] == "idle"
    after = database.get_all_games()[0]
    assert after["rating"] == "9"
    assert after["save_path_override"] == "/other/saves"


def test_installed_catalog_stays_out_of_sync(tmp_path):
    database.add_game("Synced", "/synced.exe")
    database.update_setting("catalog_enabled", "1")
    (tmp_path / "catalog.db").write_bytes(b"CATALOG_DB_CONTENT")
    (tmp_path / "catalog.json").write_text(json.dumps({"last_error": "CATALOG_STATUS"}))
    location = MemoryLocation()
    manager(location).run()
    text = location.data.decode()
    assert "Synced" in text
    assert "catalog" not in text.lower()
    assert "CATALOG_DB_CONTENT" not in text and "CATALOG_STATUS" not in text


def test_newer_sync_replaces_matched_links_and_link_edits_mark_changed():
    game_id = database.add_game("Original", "")
    database.replace_game_links(game_id, "page", [{"url": "https://vndb.org/v1"}])
    remote = remote_backup("Renamed", modified="2099-01-01T00:00:00Z")
    remote["games"][0]["metadata"]["links"] = [
        {"source": "vndb", "id": "v1", "url": "https://vndb.org/v1"},
        {
            "source": "steam",
            "id": "123",
            "url": "https://store.steampowered.com/app/123/",
        },
    ]
    location = MemoryLocation(remote)
    sync = manager(location)
    assert sync.run()["state"] == "needs_choice"
    assert sync.run("use-remote")["state"] == "idle"
    assert len(database.get_all_games()) == 1
    assert len(database.get_game_links(game_id)) == 2
    assert not sync.local_changed()
    database.replace_game_links(game_id, "f95_post", [{"url": "https://vndb.org/v2"}])
    assert sync.local_changed()


def test_auto_push_due_waits_for_quiet_but_not_for_a_future_change_time():
    location = MemoryLocation()
    sync = manager(location)
    database.add_game("Clock", "/clock.exe")
    assert sync.run()["state"] == "idle"

    # A change that is already in the file is not pushed again.
    database.update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    assert not sync.local_changed()
    assert sync._auto_push_due() is False

    database.update_setting("sync_last_synced_at", "2000-01-01T00:00:00Z")
    database.update_setting("sync_local_modified_at", utc_now())
    assert sync.local_changed()
    assert sync._auto_push_due() is False

    # A pull from a device with a fast clock stores a change time ahead of
    # this machine's clock; auto-sync must not stall until it catches up.
    database.update_setting("sync_local_modified_at", "2099-01-01T00:00:00Z")
    assert timestamp(database.get_setting("sync_local_modified_at")) > time.time()
    assert sync._auto_push_due() is True


@pytest.mark.parametrize(
    ("local", "remote", "asks"),
    [
        (0, 0, False),
        (1, 0, True),
        (9, 1, False),
        (10, 4, True),
        (10, 5, False),
        (11, 5, True),
    ],
)
def test_a_file_that_removes_most_games_needs_a_choice(local, remote, asks):
    for number in range(local):
        database.add_game(f"Game {number}", "")
    backup = {"games": [{}] * remote}
    assert SyncManager._removes_most_games(backup) is asks
    # A damaged list counts as no games.
    assert SyncManager._removes_most_games({"games": "x" * local}) is (local > 0)


@pytest.mark.parametrize(
    ("pending", "expected"),
    [
        ({"modified_at": "2026-10-09T10:00:00Z", "device": "here"}, True),
        # Another device's file can have the same change time.
        ({"modified_at": "2026-10-09T10:00:00Z", "device": "other"}, False),
        ({"modified_at": "2026-10-09T09:00:00Z", "device": "here"}, False),
        ([], False),
        (None, False),
    ],
)
def test_only_the_upload_of_this_device_is_adopted(pending, expected):
    database.update_setting(
        "sync_pending_push", "broken" if pending is None else json.dumps(pending)
    )
    remote = {"modified_at": "2026-10-09T10:00:00Z", "device": "here"}
    assert manager(MemoryLocation())._is_unconfirmed_push(remote) is expected


def test_reselecting_the_same_folder_keeps_sync_state(tmp_path):
    sync = SyncManager()
    assert sync.set_folder(str(tmp_path))["success"]
    database.update_settings(
        {
            "sync_last_synced_at": "2026-10-01T00:00:00.000Z",
            "sync_last_revision": "rev",
            "sync_encryption_key": "a2V5",
            "sync_encryption_salt": "c2FsdA==",
        }
    )

    assert sync.set_folder(str(tmp_path))["success"]
    assert database.get_setting("sync_last_revision") == "rev"
    assert database.get_setting("sync_last_synced_at") == "2026-10-01T00:00:00.000Z"
    assert database.get_setting("sync_encryption_key") == "a2V5"

    other = tmp_path / "other"
    other.mkdir()
    assert sync.set_folder(str(other))["success"]
    assert database.get_setting("sync_last_revision") == ""
    assert database.get_setting("sync_encryption_key") == ""


def test_folder_write_returns_revision_of_the_written_bytes(tmp_path, monkeypatch):
    location = FolderLocation(str(tmp_path))
    rev = location.write(b"base", None)
    real_replace = os.replace

    def external_replace(src, dst):
        result = real_replace(src, dst)
        with open(dst, "rb") as current:
            if current.read() == b"ours":
                # A program that ignores the advisory lock (cloud client,
                # editor) replaces the file right after our rename.
                with open(dst, "wb") as rival:
                    _ = rival.write(b"theirs")
        return result

    monkeypatch.setattr(os, "replace", external_replace)
    written_rev = location.write(b"ours", rev)
    assert location.read()[0] == b"theirs"
    assert written_rev != location.revision()


def test_expired_pending_signin_is_not_connecting():
    sync = SyncManager()
    sync.server_available = True
    assert sync.connect_dropbox()["success"]
    assert sync.status()["connecting"] is True
    pending = sync._pending
    assert pending is not None
    sync._pending = (pending[0], pending[1], time.monotonic() - 1, pending[3])
    assert sync.status()["connecting"] is False


def test_rejected_folder_pick_keeps_the_working_connection(tmp_path):
    location = MemoryLocation()
    sync = manager(location)
    assert sync.run()["state"] == "idle"
    before = sync.status()

    not_a_folder = tmp_path / "not-a-folder.txt"
    not_a_folder.write_text("x", encoding="utf-8")
    result = sync.set_folder(str(not_a_folder))
    assert result["success"] is False
    assert result["error_code"] == "invalid_sync_folder"

    after = sync.status()
    assert before["state"] == after["state"] == "idle"
    assert after["location"] == "folder"
    assert after["last_error"] == ""
    assert not database.get_setting("sync_last_error")
    # A malformed bridge argument answers with the same payload, never raises.
    assert sync.set_folder(None)["error_code"] == "invalid_sync_folder"  # type: ignore[arg-type]
    assert sync.status()["state"] == "idle"


def test_cached_covers_never_export_or_import():
    from core import database
    from core.library_backup import (
        build_library_backup,
        build_sync_backup,
        apply_library_backup,
    )

    database.init_db()
    url = "https://attachments.f95zone.to/cache.png"
    game_id = database.add_game(
        "Device cache", "", "https://f95zone.to/threads/987654/", cover_image=url
    )
    name = "b" * 32 + ".png"
    assert database.set_game_cover_cache(game_id, url, name)
    before = database.get_setting("sync_local_modified_at")
    for payload in (build_library_backup(), build_sync_backup("now", "device")):
        assert "cover_cache" not in str(payload)
        assert name not in str(payload)
        apply_library_backup(payload, {"sections": ["metadata"]})
        assert database.get_game(game_id)["cover_cache"] == name
        assert database.get_game(game_id)["cover_cache_url"] == url
    assert database.get_setting("sync_local_modified_at") == before


def test_note_links_round_trip_between_libraries(tmp_path, monkeypatch):
    location = MemoryLocation()
    game_id = database.add_game("Links synced", "")
    links = [{"url": "https://example.com/guide", "label": "Guide"}]
    database.update_game(game_id, {"note_links": links})
    assert manager(location).run()["state"] == "idle"
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "other-links.db"))
    database.init_db()
    assert manager(location).run()["state"] == "idle"
    assert database.get_all_games()[0]["note_links"] == links


def test_dropbox_account_name_includes_email(monkeypatch):
    mock = MagicMock(
        side_effect=[
            response({"access_token": "a", "expires_in": 3600}),
            response({"name": {"display_name": "Sam"}, "email": "sam@example.com"}),
        ]
    )
    monkeypatch.setattr("urllib.request.urlopen", mock)
    assert DropboxLocation("refresh").account_name() == "Sam (sam@example.com)"


def test_restore_snapshot_undoes_a_pull_with_launch_paths(tmp_path, monkeypatch):
    from core import library_backup

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    kept = database.add_game("Kept", "/local/kept.exe")
    removed = database.add_game("Removed", "/local/removed.exe")
    assert kept is not None and removed is not None
    database.update_game(removed, {"rating": "7"})
    name = library_backup.write_sync_snapshot()
    assert name is not None
    database.delete_game(removed)
    database.update_game(kept, {"rating": "1"})

    sync = SyncManager()
    listed = sync.list_snapshots()["snapshots"]
    assert [snapshot["name"] for snapshot in listed] == [name]
    assert listed[0]["games"] == 2
    result = sync.restore_snapshot(name)
    assert result["success"], result
    games = {game["title"]: game for game in database.get_all_games()}
    assert games["Removed"]["exe_path"] == "/local/removed.exe"
    assert games["Removed"]["rating"] == "7"
    # The restore saved the library it replaced, so it can be undone too.
    assert len(sync.list_snapshots()["snapshots"]) == 2
    assert sync.restore_snapshot("../wlib.db")["error_code"] == "snapshot_not_found"


def test_sync_snapshots_keep_the_last_five(tmp_path, monkeypatch):
    from core import library_backup

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    folder = tmp_path / "sync"
    folder.mkdir()
    # The single copy older versions kept joins the list.
    (folder / "last-local.json").write_text("{}")
    assert library_backup.write_sync_snapshot() is None  # empty library
    assert not (folder / "last-local.json").exists()
    _ = database.add_game("Game", "/game.exe")
    for _ in range(6):
        assert library_backup.write_sync_snapshot()
    names = sorted(path.name for path in (folder / "snapshots").glob("*.json"))
    assert len(names) == library_backup.SYNC_SNAPSHOT_KEEP


def test_folder_write_removes_stale_temporary_files(tmp_path):
    import os
    import time

    from core.library_sync import FolderLocation

    stale = tmp_path / "wlib-library.json.tmp.1.a.b"
    fresh = tmp_path / "wlib-library.json.tmp.2.a.b"
    stale.write_bytes(b"x")
    fresh.write_bytes(b"x")
    old = time.time() - 2 * 60 * 60
    os.utime(stale, (old, old))
    _ = FolderLocation(str(tmp_path)).write(b"{}", None)
    assert not stale.exists()
    assert fresh.exists()


GENERIC_FAILURE = "Sync could not be completed"


@pytest.mark.parametrize(
    ("err", "code"),
    [
        (errno.ENOTCONN, "location_unavailable"),
        (errno.EIO, "location_unavailable"),
        (errno.ESTALE, "location_unavailable"),
        (errno.ENOSPC, "folder_full"),
        (errno.EACCES, "folder_not_writable"),
        (errno.EROFS, "folder_not_writable"),
    ],
)
def test_folder_os_errors_have_readable_codes(tmp_path, monkeypatch, err, code):
    location = FolderLocation(str(tmp_path))
    rev = location.write(b"one", None)

    def fail(*_args, **_kwargs):
        raise OSError(err, os.strerror(err))

    for call, patch in (
        (location.revision, "stat"),
        (location.read, "open"),
        (lambda: location.write(b"two", rev), "open"),
    ):
        with monkeypatch.context() as patched:
            patched.setattr(type(location.path), patch, fail)
            with pytest.raises(SyncError) as exc:
                call()
        assert exc.value.error_code == code
        assert GENERIC_FAILURE not in str(exc.value)
    if code == "location_unavailable":
        assert str(exc.value) == "The sync folder is unavailable. wLib will try again."

    # is_dir() itself can raise on a disconnected mount.
    monkeypatch.setattr(type(location.folder), "is_dir", fail)
    with pytest.raises(SyncError) as exc:
        location.revision()
    assert exc.value.error_code == code
    assert not location.available()


def test_unreachable_location_is_offline_and_recovers(tmp_path):
    folder = tmp_path / "sync"
    folder.mkdir()
    sync = manager(FolderLocation(str(folder)))
    database.add_game("Local", "/local.exe")
    assert sync.run()["state"] == "idle"
    shutil.rmtree(folder)
    status = sync.run()
    assert status["state"] == "offline"
    assert status["error_code"] == "location_unavailable"
    assert sync.status()["state"] == "offline"
    assert GENERIC_FAILURE not in str(status["last_error"])
    folder.mkdir()
    assert sync.run()["state"] == "idle"


def test_cloud_network_error_is_offline(monkeypatch):
    monkeypatch.setattr(
        "urllib.request.urlopen", MagicMock(side_effect=URLError("no network"))
    )
    sync = manager(DropboxLocation("refresh"))
    assert sync.run()["state"] == "offline"


@pytest.mark.parametrize(
    "code", ["folder_not_writable", "folder_full", "dropbox_auth_failed"]
)
def test_faults_the_user_must_fix_stay_errors(code):
    sync = manager(MemoryLocation())
    assert sync._error(SyncError("Broken", code))["state"] == "error"
    assert sync.status()["state"] == "error"


def started(sync, monkeypatch):
    calls = []
    monkeypatch.setattr(
        sync,
        "start_run",
        lambda choice=None, *, push_only=False: calls.append(push_only),
    )
    return calls


def test_offline_watch_tick_does_not_push(monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    sync.run()
    location.unavailable = True
    assert sync.run()["state"] == "offline"
    database.add_game("Local", "/local.exe")
    monkeypatch.setattr(sync, "_auto_push_due", lambda: True)
    calls = started(sync, monkeypatch)
    sync._watch_tick()
    assert calls == []


def test_offline_folder_that_comes_back_syncs_on_next_tick(tmp_path, monkeypatch):
    folder = tmp_path / "sync"
    folder.mkdir()
    sync = manager(FolderLocation(str(folder)))
    sync.run()
    folder.rmdir()
    assert sync.run()["state"] == "offline"
    calls = started(sync, monkeypatch)
    sync._watch_tick()
    assert calls == []
    folder.mkdir()
    sync._watch_tick()
    assert calls == [False]


def test_offline_cloud_location_waits_for_backoff(monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    location.unavailable = True
    assert sync.run()["state"] == "offline"
    calls = started(sync, monkeypatch)
    sync._watch_tick()
    assert calls == []
    sync._next_full_run = 0.0
    sync._watch_tick()
    assert calls == [False]


def test_pause_blocks_every_start_point(monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Local", "/local.exe")
    sync.run()
    assert sync.pause()["state"] == "paused"
    assert sync.status()["paused"] is True
    database.update_game(game_id, {"rating": "9"})
    assert sync.start_run()["state"] == "paused"
    assert sync._worker is None
    api = Api()
    api.library_sync = sync
    assert api.sync_now()["state"] == "paused"
    sync._next_full_run = 0.0
    monkeypatch.setattr(sync, "_auto_push_due", lambda: True)
    sync._watch_tick()
    assert sync._worker is None
    sync.finish()
    assert location.writes == 1
    # The pause is stored on this device, so a restart keeps it.
    assert SyncManager(location).status()["state"] == "paused"


def test_pause_lets_a_running_sync_finish():
    import threading

    location = MemoryLocation()
    sync = manager(location)
    database.add_game("Local", "/local.exe")
    entered, release = threading.Event(), threading.Event()
    original = location.revision

    def slow_revision():
        entered.set()
        release.wait(timeout=2)
        return original()

    location.revision = slow_revision
    sync.start_run()
    assert entered.wait(timeout=2)
    status = sync.pause()
    assert status["state"] == "syncing" and status["paused"] is True
    release.set()
    sync._worker.join(timeout=2)
    assert location.writes == 1
    assert sync.status()["state"] == "paused"


def test_resume_runs_a_full_sync_and_pushes_local_changes(monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Local", "/local.exe")
    sync.run()
    sync.pause()
    database.update_game(game_id, {"rating": "9"})
    sync._failures, sync._next_full_run = 4, time.monotonic() + 999
    runs = []
    original = sync.run

    def run(choice=None, *, push_only=False, wait=False):
        runs.append(push_only)
        return original(choice, push_only=push_only, wait=wait)

    monkeypatch.setattr(sync, "run", run)
    sync.resume()
    sync._worker.join(timeout=2)
    assert runs == [False]
    assert sync._failures == 0
    assert location.writes == 2
    assert sync.status()["state"] == "idle"
    assert sync.status()["paused"] is False


def test_disconnect_and_new_folder_clear_the_pause(tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    sync = SyncManager()
    sync.set_folder(str(first))
    sync.pause()
    # Re-selecting the same folder keeps the pause.
    sync.set_folder(str(first))
    assert sync.status()["state"] == "paused"
    sync.set_folder(str(second))
    assert sync.status()["paused"] is False
    sync.pause()
    sync.disconnect()
    sync.set_folder(str(first))
    assert sync.status()["paused"] is False


def test_pause_is_not_exported_or_imported():
    from core.library_backup import (
        SECTION_SETTINGS_GENERAL,
        apply_library_backup,
        build_library_backup,
    )

    database.update_setting("sync_paused", "1")
    exported = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    assert "sync_paused" not in json.dumps(exported)
    synced = build_sync_backup(utc_now(), "this-device")
    assert "sync_paused" not in json.dumps(synced)

    database.update_setting("sync_paused", "")
    exported["settings"]["general"]["sync_paused"] = "1"
    apply_library_backup(exported, {"sections": [SECTION_SETTINGS_GENERAL]})
    assert not database.get_setting("sync_paused")
    synced["settings"]["general"]["sync_paused"] = "1"
    sync = manager(MemoryLocation(synced))
    sync.run()
    assert not database.get_setting("sync_paused")
    assert sync.status()["paused"] is False


def test_download_queue_is_not_synced():
    from core.downloads import queue_settings

    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Local", "/local.exe")
    assert sync.run()["state"] == "idle"
    writes = location.writes
    database.insert_download_job(
        {
            "id": "QUEUEDJOB",
            "kind": "torrent",
            "game_id": game_id,
            "state": "queued",
            "source": '{"rpdl_id": 7, "info_hash": "QUEUEDHASH"}',
        }
    )
    database.update_setting(queue_settings.LIMIT_KEY, "1234")
    database.update_setting(queue_settings.MAX_ACTIVE_KEY, "3")
    # Neither the queue nor its settings count as a library change.
    assert not sync.local_changed()
    database.update_game(game_id, {"rating": "9"})
    _ = sync.run()
    assert location.writes == writes + 1
    pushed = location.data.decode()
    assert "QUEUED" not in pushed
    for key in queue_settings.KEYS:
        assert key not in pushed


def test_upload_with_a_lost_reply_is_not_a_conflict():
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Local", "/local.exe")
    assert sync.run()["state"] == "idle"
    write = location.write

    def write_then_time_out(data, expected_revision):
        _ = write(data, expected_revision)
        raise SyncError("Dropbox could not be reached. wLib will try again later.")

    location.write = write_then_time_out
    database.update_game(game_id, {"rating": "9"})
    assert sync.run()["state"] in ("error", "offline")
    assert location.writes == 2
    location.write = write

    # The remote file is this device's own upload: no "both sides changed".
    status = sync.run()
    assert status["state"] == "idle", status
    assert location.writes == 2
    assert database.get_setting("sync_last_revision") == location.rev
    assert not sync.local_changed()

    # An edit after the lost reply is still pushed.
    database.update_game(game_id, {"rating": "3"})
    location.write = write_then_time_out
    assert sync.run()["state"] in ("error", "offline")
    location.write = write
    database.update_game(game_id, {"rating": "4"})
    database.update_setting("sync_local_modified_at", "2099-01-01T00:00:00Z")
    assert sync.run()["state"] == "idle"
    assert location.writes == 4
    assert json.loads(location.data)["games"][0]["user_state"]["rating"] == "4"


def test_half_written_sync_file_is_retried():
    location = MemoryLocation(remote_backup())
    complete = location.data
    location.data = complete[: len(complete) // 2]
    sync = manager(location)
    status = sync.run()
    assert status["error_code"] == "invalid_sync_file"

    # The cloud client finished the file; the watcher tries again.
    location.data = complete
    sync._next_full_run = 0.0
    sync._watch_tick()
    worker = sync._worker
    assert worker is not None
    worker.join(5)
    assert sync.status()["state"] == "idle"
    assert database.get_all_games()[0]["title"] == "Remote"


def test_failed_pull_keeps_the_saved_snapshots(monkeypatch):
    from core import library_backup

    _ = database.add_game("Local", "/local.exe")
    for _ in range(library_backup.SYNC_SNAPSHOT_KEEP):
        assert library_backup.write_sync_snapshot()
    folder = library_backup.sync_snapshot_dir()
    before = sorted(os.listdir(folder))

    def fail(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(library_backup, "_import_setting_groups", fail)
    for _ in range(3):
        with pytest.raises(OSError):
            _ = library_backup.apply_library_backup(
                remote_backup(),
                {"sections": library_backup.SYNC_SECTIONS},
                mirror=True,
                sync=True,
            )
    assert sorted(os.listdir(folder)) == before


def test_first_upload_with_a_lost_reply_does_not_ask_for_a_library():
    location = MemoryLocation()
    sync = manager(location)
    _ = database.add_game("Local", "/local.exe")
    write = location.write

    def write_then_time_out(data, expected_revision):
        _ = write(data, expected_revision)
        raise SyncError("Dropbox could not be reached. wLib will try again later.")

    location.write = write_then_time_out
    assert sync.run()["state"] in ("error", "offline")
    location.write = write

    status = sync.run()
    assert status["state"] == "idle", status
    assert location.writes == 1
    assert database.get_setting("sync_last_revision") == location.rev


def test_pending_push_marker_from_another_device_still_asks():
    location = MemoryLocation(remote_backup())
    sync = manager(location)
    sync.run()
    game = database.get_all_games()[0]
    database.update_game(game["id"], {"rating": "9"})
    database.update_setting("sync_local_modified_at", "2026-10-09T12:00:00Z")
    # A failed push left a marker; another device then wrote the file.
    database.update_setting(
        "sync_pending_push",
        json.dumps({"modified_at": "2026-10-09T12:00:00Z", "device": "this-device"}),
    )
    location.change(remote_backup(modified="2026-10-09T13:00:00Z"))
    status = sync.run()
    assert status["state"] == "needs_choice"
    assert status["choice_reason"] == "conflict"


def test_folder_sync_matches_lc_thread_between_devices(tmp_path, monkeypatch):
    lc = "https://lewdcorner.com/threads/21/"
    local_db = database.DB_PATH
    local_id = database.add_game("Local title", "/local.sh", lc_url=lc)
    local_uid = database.get_game(local_id)["sync_uid"]
    cursors = ("lc_feed_read_at", "lc_feed_read_at_ai", "lc_feed_read_at_ai_plus")
    for key in cursors:
        database.update_setting(key, "2026-11-01T00:00:00Z")
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "other-device.db"))
    database.init_db()
    remote_id = database.add_game("Other title", "", lc_url=lc, lc_mode="off")
    versions = {
        "latest_version": "0.6",
        "f95_latest_version": "0.5",
        "f95_latest_at": "2026-11-01T00:00:00Z",
        "lc_latest_version": "0.6",
        "lc_latest_at": "2026-11-10T00:00:00Z",
        "latest_site": "lc",
    }
    database.update_game(remote_id, versions)
    for key in cursors:
        database.update_setting(key, versions["lc_latest_at"])
    remote_uid = database.get_game(remote_id)["sync_uid"]
    assert remote_uid != local_uid
    backup = build_sync_backup(utc_now(), "other-device")
    monkeypatch.setattr(database, "DB_PATH", local_db)
    sync = manager(MemoryLocation(backup))
    assert sync.run()["state"] == "needs_choice"
    assert sync.run("merge-once")["state"] == "idle"
    assert len(database.get_all_games()) == 1
    assert "lc_feed_read_at" not in json.dumps(backup)
    assert {database.get_setting(key) for key in cursors} == {"2026-11-01T00:00:00Z"}
    assert {key: database.get_game(local_id)[key] for key in versions} == versions
    assert database.get_game(local_id)["lc_mode"] == "off"
    assert database.get_game(local_id)["exe_path"] == "/local.sh"


def test_synced_lc_dismissal_prevents_automatic_fill(tmp_path, monkeypatch):
    f95_url, lc = (
        "https://f95zone.to/threads/101/",
        "https://lewdcorner.com/threads/21/",
    )
    local_db = database.DB_PATH
    local_id = database.add_game("Existing", "", f95_url, lc_url=lc)
    snapshot = build_sync_backup(utc_now(), "original")
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "lc-peer.db"))
    database.init_db()
    sync = manager(MemoryLocation(snapshot))
    assert sync.run()["state"] == "idle"
    remote_id = database.get_all_games()[0]["id"]
    database.update_game(remote_id, {"lc_url": ""})
    database.update_setting("lc_enabled", "1")
    remote = build_sync_backup(utc_now(), "peer")
    monkeypatch.setattr(database, "DB_PATH", local_db)
    assert manager(MemoryLocation(remote)).run("merge-once")["state"] == "idle"
    assert database.get_game(local_id)["lc_dismissed"] == "21"
    assert database.get_game(local_id)["lc_url"] == ""
    # The cleared thread is not suggested again on this device.
    from core.sources.game_sources import sources_for_games_detailed

    monkeypatch.setattr(
        "core.game_lookup.catalog_group_partners",
        lambda identities: {("f95", "101"): [("lc", "21")]},
    )
    game = database.get_game(local_id)
    detail = sources_for_games_detailed([game])[local_id]
    assert all(ref.site != "lc" for ref in detail.sources)


def test_thread_states_sync_between_data_directories(tmp_path, monkeypatch):
    folder = tmp_path / "shared-states"
    folder.mkdir()
    db_a, db_b = tmp_path / "a" / "wlib.db", tmp_path / "b" / "wlib.db"
    db_a.parent.mkdir()
    db_b.parent.mkdir()
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    database.init_db()
    alpha = database.add_game(
        "Alpha", "", f95_url="https://f95zone.to/threads/alpha.61/"
    )
    database.add_game("Beta", "", f95_url="https://f95zone.to/threads/beta.62/")
    database.update_game(alpha, {"thread_onhold": 0, "thread_abandoned": 1})
    a = SyncManager()
    a.set_folder(str(folder))
    a.run()

    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    database.init_db()
    b = SyncManager()
    b.set_folder(str(folder))
    b.run()
    states = {
        g["title"]: (g["thread_onhold"], g["thread_abandoned"])
        for g in database.get_all_games()
    }
    assert states == {"Alpha": (0, 1), "Beta": (None, None)}

    # The developer revives the thread on B; A picks up the change.
    alpha_b = next(g for g in database.get_all_games() if g["title"] == "Alpha")
    database.update_game(int(str(alpha_b["id"])), {"thread_abandoned": 0})
    b.run()
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    a.run()
    assert database.get_game(alpha)["thread_abandoned"] == 0


def _old_sync_payload(lc_plus):
    from core.library_backup import build_sync_backup

    payload = build_sync_backup("2026-11-19T10:00:00Z", "older-device")
    general = payload["settings"]["general"]
    general.pop("lc_plus_mode", None)
    general["lc_plus"] = lc_plus
    return payload


@pytest.mark.parametrize(
    ("local", "old", "expected"),
    [
        ("no", "0", "no"),
        ("yes", "0", "yes"),
        ("auto", "0", "auto"),
        ("no", "1", "yes"),
        ("auto", "1", "yes"),
    ],
)
def test_sync_from_an_older_device_applies_only_lc_plus_on(local, old, expected):
    from core.library_backup import apply_library_backup

    database.update_setting("lc_plus_mode", local)
    database.update_setting("lc_plus", "1" if local == "yes" else "0")
    payload = _old_sync_payload(old)
    apply_library_backup(
        payload, {"sections": ["settings_general"]}, mirror=True, sync=True
    )
    assert database.get_setting("lc_plus_mode") == expected
    assert database.get_setting("lc_plus") == ("1" if expected == "yes" else "0")


def test_sync_keeps_the_detected_tier_on_this_device():
    from core.library_backup import apply_library_backup, build_sync_backup

    database.update_setting("lc_plus_detected", "plus")
    payload = build_sync_backup("2026-11-19T10:00:00Z", "device-a")
    assert "lc_plus_detected" not in json.dumps(payload)
    database.update_setting("lc_plus_detected", "")
    apply_library_backup(
        payload, {"sections": ["settings_general"]}, mirror=True, sync=True
    )
    assert database.get_setting("lc_plus_detected") == ""
    assert database.get_setting("lc_plus_mode") == "auto"
    assert database.lc_plus_effective() is False


def test_sync_onboarding_one_way_and_device_local_step(tmp_path, monkeypatch):
    from core.library_backup import apply_library_backup, build_sync_backup

    # Device A finishes onboarding; device B pulls and becomes finished while
    # keeping onboarding_step out of the sync file.
    database.update_setting("onboarding", "done")
    database.update_setting("onboarding_step", "catalog")
    payload_done = build_sync_backup("2026-11-26T10:00:00Z", "device-a")
    assert payload_done["settings"]["general"]["onboarding"] == "done"
    assert "onboarding_step" not in json.dumps(payload_done)

    db_b = tmp_path / "device-b.db"
    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    database.init_db()
    database.update_setting("onboarding_step", "import")
    apply_library_backup(
        payload_done, {"sections": ["settings_general"]}, mirror=True, sync=True
    )
    assert database.get_setting("onboarding") == "done"
    assert database.get_setting("onboarding_step") == "import"

    # A mirror sync from an unfinished device or a different finished state
    # never resets or alters device B's finished state.
    payload_unfinished = build_sync_backup("2026-11-26T11:00:00Z", "device-c")
    payload_unfinished["settings"]["general"]["onboarding"] = ""
    apply_library_backup(
        payload_unfinished, {"sections": ["settings_general"]}, mirror=True, sync=True
    )
    assert database.get_setting("onboarding") == "done"

    payload_skipped = build_sync_backup("2026-11-26T12:00:00Z", "device-d")
    payload_skipped["settings"]["general"]["onboarding"] = "skipped"
    apply_library_backup(
        payload_skipped, {"sections": ["settings_general"]}, mirror=True, sync=True
    )
    assert database.get_setting("onboarding") == "done"


def test_source_choices_survive_sync_merge_and_exclude_state(tmp_path, monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game(
        "Synced Source Choices",
        "/games/synced.exe",
        f95_url="https://f95zone.to/threads/synced.701/",
    )
    assert game_id is not None
    database.update_game(
        game_id,
        {"primary_source": "dlsite", "ignored_sources": ["vndb:v100"]},
    )
    with database.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO game_source_state
                (game_id, source, external_id, origin, field_values, values_at)
            VALUES (?, 'dlsite', 'RJ01', 'group', '{"title":"LOCAL_CACHE_ONLY"}', '2026-01-01T00:00:00Z')
            """,
            (game_id,),
        )
        conn.commit()
    assert sync.run()["state"] == "idle"
    assert b"LOCAL_CACHE_ONLY" not in location.data

    # Another device with the same game merges via merge-once (fill_missing) and gets the choices.
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "device-b.db"))
    database.init_db()
    database.add_game(
        "Synced Source Choices",
        "/games/other.exe",
        f95_url="https://f95zone.to/threads/synced.701/",
    )
    other = manager(location)
    assert other.run()["state"] == "needs_choice"
    assert other.run("merge-once")["state"] == "idle"
    merged = database.get_all_games()[0]
    assert merged["primary_source"] == "dlsite"
    assert merged["ignored_sources"] == ["vndb:v100"]

    # Changing primary_source on device B marks local_changed and pushes to remote.
    database.update_game(int(str(merged["id"])), {"primary_source": "lc"})
    assert other.local_changed()
    assert other.run()["state"] == "idle"
    pushed = json.loads(location.data)
    assert pushed["games"][0]["metadata"]["primary_source"] == "lc"
    assert pushed["games"][0]["metadata"]["ignored_sources"] == ["vndb:v100"]


def test_match_review_choices_sync_and_survive_files_without_them(
    tmp_path, monkeypatch
):
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Local Choice", "/games/local.exe")
    assert game_id is not None
    database.update_game(
        game_id, {"match_excluded": True, "match_rejections": ["f95:1001"]}
    )
    assert sync.run()["state"] == "idle"
    pushed = json.loads(location.data)
    assert pushed["games"][0]["metadata"]["match_excluded"] is True
    assert pushed["games"][0]["metadata"]["match_rejections"] == ["f95:1001"]

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "device-b.db"))
    database.init_db()
    database.add_game("Local Choice", "/games/other.exe")
    other = manager(location)
    assert other.run()["state"] == "needs_choice"
    assert other.run("merge-once")["state"] == "idle"
    merged = database.get_all_games()[0]
    assert merged["match_excluded"] is True
    assert merged["match_rejections"] == ["f95:1001"]

    # A rejection on device B is a change that syncs.
    database.update_game(
        int(str(merged["id"])), {"match_rejections": ["f95:1001", "dlsite:RJ01"]}
    )
    assert other.local_changed()
    assert other.run()["state"] == "idle"
    assert json.loads(location.data)["games"][0]["metadata"]["match_rejections"] == [
        "f95:1001",
        "dlsite:RJ01",
    ]

    # An older wLib writes the file without the keys: local choices stay.
    older = json.loads(location.data)
    for game in older["games"]:
        del game["metadata"]["match_excluded"]
        del game["metadata"]["match_rejections"]
        game["metadata"]["title"] = "Local Choice Renamed"
    older["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    location.change(older)
    assert other.run()["state"] == "idle"
    kept = database.get_all_games()[0]
    assert kept["title"] == "Local Choice Renamed"
    assert kept["match_excluded"] is True
    assert kept["match_rejections"] == ["f95:1001", "dlsite:RJ01"]


_RJ01 = "https://www.dlsite.com/maniax/work/=/product_id/RJ01000001.html"


def _sync_game(uid: str, title: str, f95: str = "", links: tuple[str, ...] = ()):
    return {
        "uid": uid,
        "metadata": {
            "title": title,
            "f95_url": f95,
            "links": [{"url": url} for url in links],
        },
        "user_state": {},
    }


def _sync_payload(games):
    from core.library_backup import build_sync_backup

    payload = build_sync_backup("2030-01-01T00:00:00Z", "peer")
    payload["games"] = games
    return payload


def test_sync_identity_settles_an_identity_conflict():
    from core.library_backup import apply_library_backup

    game_a = database.add_game("A", "", "https://f95zone.to/threads/a.100/")
    game_b = database.add_game("B", "")
    assert game_a is not None and game_b is not None
    database.replace_game_links(game_b, "page", [{"url": _RJ01}])
    uid_a = str(database.get_game(game_a)["sync_uid"])
    remote = _sync_game(
        uid_a, "A from peer", "https://f95zone.to/threads/a.100/", (_RJ01,)
    )
    result = apply_library_backup(
        _sync_payload([remote]), {"sections": ["metadata"]}, sync=True
    )
    assert (result["updated"], result["created"], result["ambiguous"]) == (1, 0, 0)
    assert database.get_game(game_a)["title"] == "A from peer"
    assert database.get_game(game_b)["title"] == "B"


def test_sync_identity_conflict_without_uid_is_left_unmerged():
    from core.library_backup import apply_library_backup

    database.add_game("A", "", "https://f95zone.to/threads/a.100/")
    game_b = database.add_game("B", "")
    assert game_b is not None
    database.replace_game_links(game_b, "page", [{"url": _RJ01}])
    remote = _sync_game(
        "f" * 32, "Remote", "https://f95zone.to/threads/a.100/", (_RJ01,)
    )
    result = apply_library_backup(
        _sync_payload([remote]), {"sections": ["metadata"]}, sync=True
    )
    assert result["ambiguous"] == 1
    assert (result["updated"], result["created"]) == (0, 0)
    assert {game["title"] for game in database.get_all_games()} == {"A", "B"}


def test_two_synced_games_on_one_row_stay_two_games():
    from core.library_backup import apply_library_backup

    game_a = database.add_game("A", "", "https://f95zone.to/threads/a.100/")
    assert game_a is not None
    database.replace_game_links(game_a, "page", [{"url": _RJ01}])
    first = _sync_game("1" * 32, "Only thread", "https://f95zone.to/threads/a.100/")
    second = _sync_game("2" * 32, "Only DLsite", "", (_RJ01,))
    result = apply_library_backup(
        _sync_payload([first, second]), {"sections": ["metadata"]}, sync=True
    )
    assert (result["updated"], result["created"]) == (1, 1)
    titles = {game["title"] for game in database.get_all_games()}
    assert titles == {"Only thread", "Only DLsite"}


def test_merge_once_keeps_two_synced_games_with_one_store_link():
    from core.library_backup import _build_import_plan, apply_library_backup

    game_a = database.add_game("Game", "")
    assert game_a is not None
    database.replace_game_links(game_a, "page", [{"url": _RJ01}])
    first = _sync_game("1" * 32, "Game", "", (_RJ01,))
    second = _sync_game("2" * 32, "Game Deluxe", "", (_RJ01,))
    payload = _sync_payload([first, second])
    # Neither UID is A's, so both claim A by the store link; the duplicate
    # claim step keeps one and adds the other (one library can hold two games
    # with one DLsite code).
    plan = _build_import_plan(payload, sync=True)
    assert sorted(str(item["status"]) for item in plan) == ["matched", "new"]
    # A merge-once sync merge (no mirror).
    result = apply_library_backup(payload, {"sections": ["metadata"]}, sync=True)
    assert (result["updated"], result["created"]) == (1, 1)
    games = database.get_all_games()
    assert sorted((game["title"], game["sync_uid"]) for game in games) == [
        ("Game", "1" * 32),
        ("Game Deluxe", "2" * 32),
    ]


def test_sync_threads_decide_when_two_synced_games_share_a_store_link():
    from core.library_backup import apply_library_backup

    database.update_setting("lc_enabled", "true")
    game_a = database.add_game("Local A", "")
    assert game_a is not None
    database.update_game(game_a, {"lc_url": "https://lewdcorner.com/threads/5/"})
    database.replace_game_links(game_a, "page", [{"url": _RJ01}])
    with_thread = _sync_game("1" * 32, "With LC thread", "", (_RJ01,))
    with_thread["metadata"]["lc_url"] = "https://lewdcorner.com/threads/5/"
    only_link = _sync_game("2" * 32, "Only DLsite", "", (_RJ01,))
    result = apply_library_backup(
        _sync_payload([with_thread, only_link]), {"sections": ["metadata"]}, sync=True
    )
    assert (result["updated"], result["created"]) == (1, 1)
    games = database.get_all_games()
    assert sorted((game["title"], game["sync_uid"]) for game in games) == [
        ("Only DLsite", "2" * 32),
        ("With LC thread", "1" * 32),
    ]


def test_series_survive_a_file_from_wlib_1_1_0_and_clears_travel(tmp_path, monkeypatch):
    location = MemoryLocation()
    sync = manager(location)
    game_id = database.add_game("Saga One", "/saga.exe")
    database.update_game(game_id, {"series": "Saga", "series_order": "1"})
    assert sync.run()["state"] == "idle"
    pushed = json.loads(location.data)
    assert pushed["games"][0]["user_state"]["series"] == "Saga"

    # A wLib 1.1.0 device rewrites the file without the series keys and
    # changes the play status: the change arrives, the series stays.
    old = json.loads(location.data)
    old["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    old["sync"]["device"] = "old-device"
    for game in old["games"]:
        game["user_state"].pop("series")
        game["user_state"].pop("series_order")
        game["user_state"]["play_status"] = "Completed"
    location.change(old)
    assert sync.run()["state"] == "idle"
    game = database.get_game(game_id) or {}
    assert game["play_status"] == "Completed"
    assert (game["series"], game["series_order"]) == ("Saga", "1")

    # Cleared on another new device: the empty value replaces the series.
    cleared = json.loads(location.data)
    cleared["sync"]["modified_at"] = "2099-02-01T00:00:00Z"
    cleared["sync"]["device"] = "new-device"
    for game in cleared["games"]:
        game["user_state"]["series"] = ""
        game["user_state"]["series_order"] = ""
    location.change(cleared)
    assert sync.run()["state"] == "idle"
    game = database.get_game(game_id) or {}
    assert (game["series"], game["series_order"]) == ("", "")


def test_sync_merge_propagates_migrated_unlink_and_replace(tmp_path, monkeypatch):
    from core.library_backup import apply_library_backup, build_sync_backup

    # Device A starts with two games holding removed F95 threads.
    db_a = str(tmp_path / "device_a.db")
    db_b = str(tmp_path / "device_b.db")

    monkeypatch.setattr(database, "DB_PATH", db_a)
    database.init_db()
    ryuu_url = "https://www.ryuugames.com/?p=4242"
    g_unlink_a = database.add_game(
        "Unlink Target", "", "https://f95zone.to/threads/dead1.1001/"
    )
    assert g_unlink_a is not None
    database.replace_game_links(g_unlink_a, "page", [{"url": ryuu_url}])
    g_replace_a = database.add_game(
        "Replace Target", "", "https://f95zone.to/threads/dead2.1002/"
    )
    assert g_replace_a is not None
    initial_payload = build_sync_backup("2026-12-01T00:00:00Z", "device-a")

    # Device B imports the initial library so both devices share sync_uids.
    monkeypatch.setattr(database, "DB_PATH", db_b)
    database.init_db()
    apply_library_backup(
        initial_payload, {"sections": ["metadata", "user_state"]}, sync=True
    )

    # Device A unlinks g_unlink_a's dead F95 thread and replaces g_replace_a's thread.
    monkeypatch.setattr(database, "DB_PATH", db_a)
    database.update_game(g_unlink_a, {"f95_url": ""})
    database.update_game(
        g_replace_a, {"f95_url": "https://f95zone.to/threads/new-thread.2002/"}
    )
    migrated_payload = build_sync_backup("2026-12-02T00:00:00Z", "device-a")

    # Device B merges the sync file and ends with Device A's thread fields.
    monkeypatch.setattr(database, "DB_PATH", db_b)
    result = apply_library_backup(
        migrated_payload, {"sections": ["metadata", "user_state"]}, sync=True
    )
    assert result["updated"] == 2
    by_title = {str(g["title"]): g for g in database.get_all_games()}
    assert by_title["Unlink Target"]["f95_url"] == ""
    assert any(
        link["source"] == "ryuugames" and link["id"] == "4242"
        for link in by_title["Unlink Target"]["links"]
    )
    assert (
        by_title["Replace Target"]["f95_url"]
        == "https://f95zone.to/threads/new-thread.2002/"
    )


def test_sync_ownership_round_trip_both_directions_with_existing_uids(
    tmp_path, monkeypatch
):
    from contextlib import closing
    from core.library_backup import apply_library_backup, build_sync_backup

    db_a = str(tmp_path / "device_a.db")
    db_b = str(tmp_path / "device_b.db")

    # Device A has a finished legacy installed game (raw ownership = '') and an Unknown game.
    monkeypatch.setattr(database, "DB_PATH", db_a)
    database.init_db()
    finished_id = database.add_game(
        "Finished Legacy",
        "/games/finished/game.exe",
        "https://f95zone.to/threads/finished-sync.8001/",
    )
    assert finished_id is not None
    database.update_game(finished_id, {"play_status": "Completed"})
    with closing(database.get_connection()) as conn:
        conn.execute("UPDATE games SET ownership = '' WHERE id = ?", (finished_id,))
        conn.commit()
    unknown_id = database.add_game(
        "Unknown Sync",
        "/games/unknown-sync/game.exe",
        "https://f95zone.to/threads/unknown-sync.8002/",
        ownership="unknown",
    )
    assert unknown_id is not None

    payload_from_a = build_sync_backup("2026-12-01T00:00:00Z", "device-a")
    exported_by_title = {g["metadata"]["title"]: g for g in payload_from_a["games"]}
    assert exported_by_title["Finished Legacy"]["user_state"]["ownership"] == "owned"
    assert exported_by_title["Unknown Sync"]["user_state"]["ownership"] == "unknown"

    # Device B pulls without executables: Finished Legacy is Owned + Not installed + Completed,
    # Unknown Sync stays Unknown + Not installed.
    monkeypatch.setattr(database, "DB_PATH", db_b)
    database.init_db()
    apply_library_backup(
        payload_from_a, {"sections": ["metadata", "user_state"]}, sync=True
    )
    b_games = {str(g["title"]): g for g in database.get_all_games()}
    assert b_games["Finished Legacy"]["ownership"] == "owned"
    assert b_games["Finished Legacy"]["exe_path"] == ""
    assert b_games["Finished Legacy"]["play_status"] == "Completed"
    assert b_games["Unknown Sync"]["ownership"] == "unknown"
    assert b_games["Unknown Sync"]["exe_path"] == ""

    # Older client sync payload (missing ownership key) leaves Device B's Owned and Unknown intact.
    older_payload = {
        **payload_from_a,
        "games": [
            {
                **g,
                "user_state": {
                    k: v for k, v in g["user_state"].items() if k != "ownership"
                },
            }
            for g in payload_from_a["games"]
        ],
    }
    apply_library_backup(
        older_payload, {"sections": ["metadata", "user_state"]}, sync=True
    )
    b_after_old = {str(g["title"]): g for g in database.get_all_games()}
    assert b_after_old["Finished Legacy"]["ownership"] == "owned"
    assert b_after_old["Unknown Sync"]["ownership"] == "unknown"

    # Device B changes Finished Legacy to Unknown and syncs back to Device A (same UID).
    b_finished_id = int(str(b_after_old["Finished Legacy"]["id"]))
    database.update_game(b_finished_id, {"ownership": "unknown"})
    payload_from_b = build_sync_backup("2026-12-02T00:00:00Z", "device-b")

    monkeypatch.setattr(database, "DB_PATH", db_a)
    result = apply_library_backup(
        payload_from_b, {"sections": ["metadata", "user_state"]}, sync=True
    )
    assert result["updated"] == 2
    a_after = {str(g["title"]): g for g in database.get_all_games()}
    # Ownership follows sync; Device A keeps its local executables.
    assert a_after["Finished Legacy"]["ownership"] == "unknown"
    assert a_after["Finished Legacy"]["exe_path"] == "/games/finished/game.exe"
    assert a_after["Unknown Sync"]["ownership"] == "unknown"
    assert a_after["Unknown Sync"]["exe_path"] == "/games/unknown-sync/game.exe"


def test_sync_manual_details_round_trip_absent_keys_and_repeated_titles(
    tmp_path, monkeypatch
):
    from core.library_backup import apply_library_backup, build_sync_backup

    db_a = str(tmp_path / "manual_a.db")
    db_b = str(tmp_path / "manual_b.db")

    monkeypatch.setattr(database, "DB_PATH", db_a)
    database.init_db()
    first = database.add_game("Shared Name", "/games/a1/run.sh", ownership="owned")
    second = database.add_game("Shared Name", "", ownership="wishlist")
    assert first is not None and second is not None
    database.update_game(
        first,
        {
            "publisher": "Pub One",
            "release_date": "2024-02-29",
            "translation_status": "official",
            "development_status": "completed",
            "user_screenshots": ["https://cdn.example.com/a1.png"],
            "progress": "First copy note",
        },
    )
    database.update_game(
        second,
        {
            "publisher": "Pub Two",
            "release_date": "2026-01-15",
            "translation_status": "untranslated",
            "development_status": "ongoing",
            "user_screenshots": ["https://cdn.example.com/a2.png"],
            "progress": "Second copy note",
        },
    )
    a_rows = {int(str(g["id"])): g for g in database.get_all_games()}
    uid_first = str(a_rows[first]["sync_uid"])
    uid_second = str(a_rows[second]["sync_uid"])

    payload = build_sync_backup("2026-12-16T10:00:00Z", "device-a")
    monkeypatch.setattr(database, "DB_PATH", db_b)
    database.init_db()
    pull1 = apply_library_backup(
        payload, {"sections": ["metadata", "user_state"]}, sync=True
    )
    assert (pull1["created"], pull1["updated"], pull1["ambiguous"]) == (2, 0, 0)
    b_by_uid = {str(g["sync_uid"]): g for g in database.get_all_games()}
    assert b_by_uid[uid_first]["publisher"] == "Pub One"
    assert b_by_uid[uid_first]["release_date"] == "2024-02-29"
    assert b_by_uid[uid_first]["translation_status"] == "official"
    assert b_by_uid[uid_first]["development_status"] == "completed"
    assert b_by_uid[uid_first]["user_screenshots"] == ["https://cdn.example.com/a1.png"]
    assert b_by_uid[uid_first]["exe_path"] == ""
    assert b_by_uid[uid_second]["publisher"] == "Pub Two"
    assert b_by_uid[uid_second]["progress"] == "Second copy note"

    # Older client sync payload without the five new keys preserves Device B's manual details.
    older_sync = {
        **payload,
        "games": [
            {
                **g,
                "metadata": {
                    k: v
                    for k, v in g["metadata"].items()
                    if k
                    not in {
                        "publisher",
                        "release_date",
                        "translation_status",
                        "development_status",
                        "user_screenshots",
                    }
                },
            }
            for g in payload["games"]
        ],
    }
    pull2 = apply_library_backup(
        older_sync, {"sections": ["metadata", "user_state"]}, sync=True
    )
    assert (pull2["created"], pull2["updated"], pull2["ambiguous"]) == (0, 2, 0)
    b_after_old = {str(g["sync_uid"]): g for g in database.get_all_games()}
    assert b_after_old[uid_first]["publisher"] == "Pub One"
    assert b_after_old[uid_first]["user_screenshots"] == [
        "https://cdn.example.com/a1.png"
    ]
    assert b_after_old[uid_second]["development_status"] == "ongoing"


def test_source_listing_sync_distinguishes_older_omission_from_clear(
    tmp_path, monkeypatch
):
    location = MemoryLocation()
    game_id = database.add_game(
        "Editions", "", f95_url="https://f95zone.to/threads/fixture.75/"
    )
    choices = {"animesharing": "2100000", "dlsite": "RJ01748604"}
    database.update_game(game_id, {"source_listings": choices})
    assert manager(location).run()["state"] == "idle"
    assert (
        json.loads(location.data)["games"][0]["metadata"]["source_listings"] == choices
    )

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "second.db"))
    database.init_db()
    other = manager(location)
    assert other.run()["state"] == "idle"
    assert database.get_all_games()[0]["source_listings"] == choices

    older = json.loads(location.data)
    del older["games"][0]["metadata"]["source_listings"]
    older["games"][0]["metadata"]["title"] = "Renamed on older device"
    older["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    location.change(older)
    assert other.run()["state"] == "idle"
    game = database.get_all_games()[0]
    assert game["title"] == "Renamed on older device"
    assert game["source_listings"] == choices
    assert database.get_game_links(game["id"]) == []

    older["games"][0]["metadata"]["source_listings"] = {}
    older["sync"]["modified_at"] = "2099-01-02T00:00:00Z"
    location.change(older)
    assert other.run()["state"] == "idle"
    assert database.get_all_games()[0]["source_listings"] == {}


def test_update_checks_off_sync(tmp_path, monkeypatch):
    location = MemoryLocation()
    first = manager(location)
    original = database.DB_PATH
    game_id = database.add_game("Choice", "/game")
    database.update_game(game_id, {"update_checks_off": True})
    assert first.run()["state"] == "idle"
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "second.db"))
    database.init_db()
    database.add_game("Choice", "/other")
    second = manager(location)
    assert second.run()["state"] == "needs_choice"
    assert second.run("merge-once")["state"] == "idle"
    game = database.get_all_games()[0]
    assert game["update_checks_off"] is True
    database.update_game(game["id"], {"update_checks_off": False})
    assert second.run()["state"] == "idle"
    monkeypatch.setattr(database, "DB_PATH", original)
    assert first.run()["state"] == "idle"
    assert database.get_all_games()[0]["update_checks_off"] is False
    database.update_game(game_id, {"update_checks_off": True})
    assert first.run()["state"] == "idle"
    older = json.loads(location.data)
    del older["games"][0]["user_state"]["update_checks_off"]
    older["games"][0]["metadata"]["title"] = "Renamed"
    older["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    location.change(older)
    assert first.run()["state"] == "idle"
    kept = database.get_all_games()[0]
    assert kept["title"] == "Renamed"
    assert kept["update_checks_off"] is True


def test_new_game_collection_syncs_between_data_directories(tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    paths = {name: tmp_path / name / "wlib.db" for name in ("a", "b")}
    managers = {name: SyncManager() for name in paths}

    def use(name):
        monkeypatch.setattr(database, "DB_PATH", str(paths[name]))
        return managers[name]

    def sync(name):
        assert use(name).run()["success"]

    for name, path in paths.items():
        path.parent.mkdir()
        manager = use(name)
        database.init_db()
        manager.set_folder(str(folder))
    _ = use("a")
    database.create_collection("Backlog", database.add_game("Sorted", ""))
    database.create_collection("Inbox")
    database.update_setting("new_game_collection", "Inbox")
    sync("a")
    sync("b")
    assert database.get_new_game_collection() == "Inbox"
    # A game that sync brings keeps its own collections.
    assert database.get_all_games()[0]["collections"] == ["Backlog"]
    database.add_game("From B", "", collections=[])
    sync("b")
    sync("a")
    games = {game["title"]: game["collections"] for game in database.get_all_games()}
    assert games == {"Sorted": ["Backlog"], "From B": []}

    # None on one device reaches the other.
    assert Api().save_settings({"new_game_collection": ""})["success"]
    sync("a")
    sync("b")
    assert database.get_setting("new_game_collection") == ""

    # A file of an older wLib does not carry the choice.
    database.update_setting("new_game_collection", "Inbox")
    sync("b")
    payload = build_sync_backup("2099-01-01T00:00:00Z", "older-device")
    del payload["settings"]["general"]["new_game_collection"]
    (sync_file,) = folder.glob("*.json")
    sync_file.write_text(json.dumps(payload), encoding="utf-8")
    sync("b")
    assert database.get_setting("sync_last_device") == "older-device"
    assert database.get_new_game_collection() == "Inbox"


def test_hidden_list_syncs_between_data_directories(tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    db_a, db_b = tmp_path / "a" / "wlib.db", tmp_path / "b" / "wlib.db"
    db_a.parent.mkdir()
    db_b.parent.mkdir()

    def hidden(developers, tags=()):
        return {"games": [], "developers": list(developers), "tags": list(tags)}

    def save(value):
        database.update_setting("discover_hidden", json.dumps(value))

    def read():
        return json.loads(database.get_setting("discover_hidden"))

    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    database.init_db()
    database.add_game("Alpha", "/a/alpha.exe")
    save(hidden(["Studio A"], ["netorare"]))
    a = SyncManager()
    a.set_folder(str(folder))
    a.run()

    # A first sync that merges keeps the entries of both devices.
    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    database.init_db()
    database.add_game("Beta", "/b/beta.exe")
    save(hidden(["Studio B"]))
    b = SyncManager()
    b.set_folder(str(folder))
    assert b.run()["state"] == "needs_choice"
    assert b.run("merge-once")["state"] == "idle"
    assert read() == hidden(["Studio B", "Studio A"], ["netorare"])

    # A newer file replaces the list: a removal and an emptied list arrive.
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    a.run()
    assert read() == hidden(["Studio B", "Studio A"], ["netorare"])
    for value in (hidden(["Studio B", "Studio A"]), hidden([])):
        save(value)
        a.run()
        monkeypatch.setattr(database, "DB_PATH", str(db_b))
        assert b.run()["state"] == "idle"
        assert read() == value
        monkeypatch.setattr(database, "DB_PATH", str(db_a))


def test_saved_searches_sync_between_data_directories(tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    db_a, db_b = tmp_path / "a" / "wlib.db", tmp_path / "b" / "wlib.db"
    db_a.parent.mkdir()
    db_b.parent.mkdir()
    key = "discover_saved_searches"

    def searches(*names, default=""):
        return {
            "searches": [
                {"name": name, "search": name, "filters": {"includeSites": ["newsite"]}}
                for name in names
            ],
            "default": default,
        }

    def save(value):
        database.update_setting(key, json.dumps(value))

    def read():
        return json.loads(database.get_setting(key))

    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    database.init_db()
    database.add_game("Alpha", "/a/alpha.exe")
    save(searches("My VNs", "Sandbox", default="Sandbox"))
    a = SyncManager()
    a.set_folder(str(folder))
    a.run()

    # A first sync that merges keeps the saved searches of both devices.
    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    database.init_db()
    database.add_game("Beta", "/b/beta.exe")
    save(searches("Local"))
    b = SyncManager()
    b.set_folder(str(folder))
    assert b.run()["state"] == "needs_choice"
    assert b.run("merge-once")["state"] == "idle"
    both = searches("Local", "My VNs", "Sandbox", default="Sandbox")
    assert read() == both

    # A newer file replaces them: a deletion and an emptied list arrive.
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    a.run()
    assert read() == both
    for value in (searches("Local", "My VNs", default="Local"), searches()):
        save(value)
        a.run()
        monkeypatch.setattr(database, "DB_PATH", str(db_b))
        assert b.run()["state"] == "idle"
        assert read() == value
        monkeypatch.setattr(database, "DB_PATH", str(db_a))

    # A newer file of an older wLib has no key: nothing changes.
    kept = searches("Kept", default="Kept")
    save(kept)
    a.run()
    payload = build_sync_backup("2099-01-01T00:00:00Z", "older-device")
    del payload["settings"]["general"][key]
    (sync_file,) = folder.glob("*.json")
    sync_file.write_text(json.dumps(payload), encoding="utf-8")
    a.run()
    assert database.get_setting("sync_last_device") == "older-device"
    assert read() == kept


def test_taste_choices_sync_between_data_directories(tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    db_a, db_b = tmp_path / "a" / "wlib.db", tmp_path / "b" / "wlib.db"
    db_a.parent.mkdir()
    db_b.parent.mkdir()
    key = "discover_taste"

    def save(boost, ignore):
        database.update_setting(key, json.dumps({"boost": boost, "ignore": ignore}))

    def read():
        taste = json.loads(database.get_setting(key))
        return taste["boost"], taste["ignore"]

    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    database.init_db()
    database.add_game("Alpha", "/a/alpha.exe")
    save(["strategy"], ["sandbox"])
    a = SyncManager()
    a.set_folder(str(folder))
    a.run()

    # A first sync that merges keeps the choices of both devices.
    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    database.init_db()
    database.add_game("Beta", "/b/beta.exe")
    save(["sandbox"], [])
    b = SyncManager()
    b.set_folder(str(folder))
    assert b.run()["state"] == "needs_choice"
    assert b.run("merge-once")["state"] == "idle"
    assert read() == (["sandbox", "strategy"], [])

    # A newer file replaces them: a removal and emptied lists arrive.
    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    a.run()
    assert read() == (["sandbox", "strategy"], [])
    for value in ((["strategy"], ["puzzle"]), ([], [])):
        save(*value)
        a.run()
        monkeypatch.setattr(database, "DB_PATH", str(db_b))
        assert b.run()["state"] == "idle"
        assert read() == value
        monkeypatch.setattr(database, "DB_PATH", str(db_a))

    # A newer file of an older wLib has no key: nothing changes.
    save(["strategy"], [])
    a.run()
    payload = build_sync_backup("2099-01-01T00:00:00Z", "older-device")
    del payload["settings"]["general"][key]
    (sync_file,) = folder.glob("*.json")
    sync_file.write_text(json.dumps(payload), encoding="utf-8")
    a.run()
    assert database.get_setting("sync_last_device") == "older-device"
    assert read() == (["strategy"], [])


def test_the_seen_date_syncs_between_data_directories(tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    db_a, db_b = tmp_path / "a" / "wlib.db", tmp_path / "b" / "wlib.db"
    db_a.parent.mkdir()
    db_b.parent.mkdir()
    key = "discover_seen_until"
    day_1, day_2, day_3, start = (f"2026-12-{day}T06:00:22Z" for day in range(10, 14))

    def on(db):
        monkeypatch.setattr(database, "DB_PATH", str(db))

    def read():
        return database.get_setting(key)

    on(db_a)
    database.init_db()
    database.add_game("Alpha", "/a/alpha.exe")
    database.update_setting(key, day_1)
    a = SyncManager()
    a.set_folder(str(folder))
    a.run()

    # A fresh device has only a start date, which is later: it takes the date
    # of the other device and sends nothing of its own.
    on(db_b)
    database.init_db()
    database.update_setting("discover_seen_start", start)
    b = SyncManager()
    b.set_folder(str(folder))
    assert b.run()["state"] == "idle"
    assert read() == day_1
    database.add_game("Beta", "/b/beta.exe")
    assert b.run()["state"] == "idle"
    for file in folder.rglob("*.json"):
        text = file.read_text(encoding="utf-8")
        assert "discover_seen_start" not in text and start not in text
    on(db_a)
    assert a.run()["state"] == "idle"
    assert read() == day_1

    # Marked on A: B follows.
    database.update_setting(key, day_3)
    a.run()
    on(db_b)
    assert b.run()["state"] == "idle"
    assert read() == day_3
    assert database.get_setting("discover_seen_start") == start

    # A newer file with an earlier date, or without one, changes nothing.
    on(db_a)
    for year, name, general in (
        (2098, "early", {key: day_2}),
        (2099, "older-wlib", {}),
    ):
        payload = build_sync_backup(f"{year}-01-01T00:00:00Z", name)
        del payload["settings"]["general"][key]
        payload["settings"]["general"].update(general)
        (sync_file,) = folder.glob("*.json")
        sync_file.write_text(json.dumps(payload), encoding="utf-8")
        a.run()
        assert database.get_setting("sync_last_device") == name
        assert read() == day_3


def test_a_sync_from_another_device_keeps_added_screenshot_files(tmp_path, monkeypatch):
    """A pull brings the other device's links; the files stay between them."""
    from core.library_backup import apply_library_backup, build_sync_backup
    from core.user_screenshots import add_images, arrange, own_items

    a, b, c = (f"https://img.example/{letter}.png" for letter in "abc")
    home = database.DB_PATH
    database.init_db()
    game_id = database.add_game("Own", "")
    assert game_id is not None
    database.update_game(game_id, {"user_screenshots": [a, b]})
    first = build_sync_backup("2026-12-16T10:00:00Z", "device-a")

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "other.db"))
    database.init_db()
    _ = apply_library_backup(first, {"sections": ["metadata", "user_state"]}, sync=True)
    [other] = database.get_all_games()
    database.update_game(int(str(other["id"])), {"user_screenshots": [c, b, a]})
    second = build_sync_backup("2026-12-17T10:00:00Z", "device-b")

    monkeypatch.setattr(database, "DB_PATH", home)
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    [item] = add_images(game_id, [("shot", png)]).added
    arrange(game_id, [a, item, b], ())
    _ = apply_library_backup(
        second, {"sections": ["metadata", "user_state"]}, mirror=True, sync=True
    )
    stored = database.get_own_screenshots(game_id)
    assert stored is not None
    assert [own.item_id for own in own_items(game_id, *stored)] == [c, item, b, a]


def test_the_last_error_is_kept_in_every_language(in_language):
    class Full(MemoryLocation):
        def revision(self):
            raise folder_error(OSError(errno.ENOSPC, "full"))

    database.update_setting("sync_location", "folder")
    english = "The disk with the sync folder is full."
    assert SyncManager(Full(None)).run()["error"] == english
    assert database.get_setting("sync_last_error") == english
    shown = in_language()
    # As after a restart of wLib.
    assert shown(SyncManager(Full(None)).status())["last_error"] == f"⟦{english}⟧"
    # An older wLib wrote another error and knows no record.
    database.update_setting("sync_last_error", "Something else.")
    assert shown(SyncManager(Full(None)).status())["last_error"] == "Something else."
