# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
import lzma
import os
import sqlite3
import sys
import threading
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from catalog_server.snapshot import build_snapshot
from catalog_server.store import CatalogStore
from core import catalog as catalog_module
from core.catalog import CatalogClient


class CatalogServer:
    """Serves /v1/manifest.json and snapshots from memory, recording requests."""

    def __init__(self):
        self.files = {}
        self.redirects = {}
        self.requests = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                server.requests.append(
                    {"path": self.path, "headers": dict(self.headers)}
                )
                location = server.redirects.get(self.path)
                if location is not None:
                    self.send_response(302)
                    self.send_header("Location", location)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = server.files.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def publish(self, tmp_path, stamp, titles=("A",), schema_version=1, corrupt=False):
        folder = tmp_path / f"build-{stamp.replace(':', '')}"
        folder.mkdir()
        store = CatalogStore(str(folder / "catalog.sqlite"))
        store.upsert(
            "f95_threads",
            "thread_id",
            [
                {"thread_id": index, "title": title, "url": "u"}
                for index, title in enumerate(titles)
            ],
            stamp,
        )
        snapshot = build_snapshot(store, str(folder / "out"), stamp)
        store.close()
        data = open(snapshot.path, "rb").read()
        path = f"v1/snapshots/{snapshot.name}"
        self.files["/" + path] = data + (b"x" if corrupt else b"")
        manifest = {
            "schema_version": schema_version,
            "generated_at": stamp,
            "snapshot": {
                "path": path,
                "size": len(data) + (1 if corrupt else 0),
                "sha256": hashlib.sha256(data).hexdigest(),
                "uncompressed_size": snapshot.uncompressed_size,
            },
            "sources": {"f95": {"count": len(titles), "updated_at": stamp}},
        }
        self.files["/v1/manifest.json"] = json.dumps(manifest).encode()
        return manifest

    def publish_patch(self, tmp_path, base_manifest, target_manifest):
        """Build a core patch from the base manifest's core to the target's
        with the builder, serve it and advertise it in the live manifest."""
        from catalog_server.core_patch import BaseCore, build_core_patch
        from catalog_server.publish import patch_descriptor

        raws = []
        for manifest in (base_manifest, target_manifest):
            data = lzma.decompress(self.files["/" + manifest["snapshot"]["path"]])
            path = tmp_path / f"raw-{hashlib.sha256(data).hexdigest()[:12]}.sqlite"
            path.write_bytes(data)
            raws.append((str(path), hashlib.sha256(data).hexdigest(), len(data)))
        (base_raw, base_sha, base_size), (target_raw, target_sha, _) = raws
        snapshot = base_manifest["snapshot"]
        base = BaseCore(
            base_raw, snapshot["path"], snapshot["sha256"], base_sha, base_size
        )
        patch = build_core_patch(
            base,
            (snapshot["path"], snapshot["sha256"]),
            target_path=target_raw,
            target_core_sha256=target_manifest["snapshot"]["sha256"],
            target_sha256=target_sha,
            full_size=target_manifest["snapshot"]["size"],
            out_dir=str(tmp_path / "patches"),
        )
        assert patch is not None
        descriptor = patch_descriptor(patch)
        with open(patch.path, "rb") as handle:
            self.files["/" + descriptor["path"]] = handle.read()
        target_manifest["core_patches"] = [descriptor]
        self.files["/v1/manifest.json"] = json.dumps(target_manifest).encode()
        return descriptor

    def serve_patch(self, manifest, data, decoded_size=None):
        """Advertise other patch bytes under a matching descriptor (a damaged
        or hostile build whose digests are right)."""
        descriptor = manifest["core_patches"][0]
        digest = hashlib.sha256(data).hexdigest()
        descriptor.update(
            path=f"v1/patches/core-{digest}.patch.xz",
            size=len(data),
            sha256=digest,
            uncompressed_size=decoded_size
            if decoded_size is not None
            else len(lzma.decompress(data)),
        )
        self.files["/" + descriptor["path"]] = data
        self.files["/v1/manifest.json"] = json.dumps(manifest).encode()

    def paths(self):
        return [request["path"] for request in self.requests]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server(monkeypatch):
    instance = CatalogServer()
    monkeypatch.setenv("WLIB_CATALOG_MANIFEST_URL", instance.base + "v1/manifest.json")
    yield instance
    instance.close()


shutil_usage = namedtuple("shutil_usage", "total used free")


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


def _client(tmp_path, clock=None, enabled=lambda: True):
    return CatalogClient(
        str(tmp_path / "data"),
        app_version="9.9.9",
        enabled=enabled,
        clock=clock or Clock(),
    )


def _titles(client):
    conn = sqlite3.connect(f"file:{client.catalog_path}?mode=ro", uri=True)
    try:
        return [
            row[0]
            for row in conn.execute("SELECT title FROM f95_threads ORDER BY thread_id")
        ]
    finally:
        conn.close()


MANY = tuple(f"Game {index} with a reasonably long title" for index in range(300))


def _installed_pair(tmp_path, server, *, extra=("New",), **client_args):
    """Install A in full, then publish B with a patch from A."""
    first = server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=MANY)
    client = CatalogClient(
        str(tmp_path / "data"), app_version="9.9.9", clock=Clock(), **client_args
    )
    assert client.check() == {"success": True, "updated": True}
    second = server.publish(tmp_path, "2026-10-28T05:00:00Z", titles=MANY + extra)
    descriptor = server.publish_patch(tmp_path, first, second)
    server.requests.clear()
    return client, first, second, descriptor


def _target_bytes(server, manifest):
    return lzma.decompress(server.files["/" + manifest["snapshot"]["path"]])


def _sidecar(client):
    with open(client.sidecar_path, encoding="utf-8") as handle:
        return json.load(handle)


def _leftovers(client):
    return [
        name for name in os.listdir(client.data_dir) if name.startswith(".catalog-")
    ]


def test_installs_a_snapshot_and_reports_status(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("A", "B"))
    client = _client(tmp_path)
    assert client.check() == {"success": True, "updated": True}
    assert _titles(client) == ["A", "B"]
    status = client.status()
    assert status["installed"] is True
    assert status["built_at"] == "2026-10-27T05:00:00Z"
    assert status["sources"] == {
        "f95": {"count": 2, "updated_at": "2026-10-27T05:00:00Z"}
    }
    assert status["last_check"] and status["last_error"] is None
    assert _leftovers(client) == []


def test_data_dir_with_uri_characters_can_install(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("A",))
    client = CatalogClient(
        # Windows forbids "?" in file names; "%" still exercises URI escaping there.
        str(tmp_path / ("data #1 %3F2" if sys.platform == "win32" else "data #1 ?2")),
        app_version="9.9.9",
    )
    assert client.check() == {"success": True, "updated": True}
    assert client.status()["installed"] is True


def test_snapshot_data_is_flushed_before_the_replace(tmp_path, server, monkeypatch):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    client = _client(tmp_path)
    calls = []
    real_fsync = os.fsync
    real_replace = os.replace

    def fsync(fd):
        calls.append("fsync")
        real_fsync(fd)

    def replace(source, target):
        if target == client.catalog_path:
            calls.append("replace")
        real_replace(source, target)

    monkeypatch.setattr(catalog_module.os, "fsync", fsync)
    monkeypatch.setattr(catalog_module.os, "replace", replace)
    assert client.check()["updated"] is True
    # A rename is only crash-safe once the data it points at has reached disk.
    assert "fsync" in calls and "replace" in calls
    assert calls.index("fsync") < calls.index("replace")


def test_turning_off_during_the_install_leaves_no_catalog(
    tmp_path, server, monkeypatch
):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    enabled = {"on": True}
    client = _client(tmp_path, enabled=lambda: enabled["on"])
    real_replace = os.replace
    entered = threading.Event()
    release = threading.Event()

    def replace(source, target):
        if target == client.catalog_path:
            entered.set()
            assert release.wait(5)
        real_replace(source, target)

    monkeypatch.setattr(catalog_module.os, "replace", replace)
    outcome = {}
    thread = threading.Thread(
        target=lambda: outcome.setdefault("result", client.check(force=True))
    )
    thread.start()
    try:
        assert entered.wait(5)
        enabled["on"] = False
        client.remove()
        release.set()
        thread.join(5)
        assert not thread.is_alive()
        assert outcome["result"]["success"] is True
        assert not os.path.exists(client.catalog_path)
        assert not os.path.exists(client.sidecar_path)
    finally:
        release.set()
        thread.join(5)


def test_unchanged_hash_downloads_only_the_manifest(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    client = _client(tmp_path)
    client.check()
    server.requests.clear()
    assert client.check(force=True) == {"success": True, "updated": False}
    assert [request["path"] for request in server.requests] == ["/v1/manifest.json"]


def test_checks_after_the_clock_was_set_back(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    clock = Clock()
    client = _client(tmp_path, clock)
    client.check()
    server.requests.clear()
    clock.now -= 30 * 24 * 3600
    assert client.check() == {"success": True, "updated": False}
    assert client.check()["skipped"] == "recent"
    assert len(server.requests) == 1


def test_asks_rarely_when_it_cannot_store_the_time(tmp_path, server, monkeypatch):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    clock = Clock()
    client = _client(tmp_path, clock)
    client.check()
    server.requests.clear()
    clock.now += 7 * 3600

    def full(_sidecar):
        raise OSError("No space left on device")

    monkeypatch.setattr(client, "_write_sidecar", full)
    # The schedule asks every minute.
    for _ in range(60):
        client._run_check(False)
        clock.now += 60
    assert len(server.requests) == 4


def test_checks_at_most_every_6_hours_unless_forced(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    clock = Clock()
    _client(tmp_path, clock).check()
    server.requests.clear()
    # Restarted 5 hours later: a new client reads the sidecar and skips.
    clock.now += 5 * 3600
    assert _client(tmp_path, clock).check()["skipped"] == "recent"
    assert server.requests == []
    # 7 hours after the last check it fetches the manifest again.
    clock.now += 2 * 3600
    _client(tmp_path, clock).check()
    assert len(server.requests) == 1
    # A forced check never waits.
    clock.now += 60
    assert _client(tmp_path, clock).check(force=True)["success"] is True
    assert len(server.requests) == 2


def test_corrupt_installed_catalog_is_replaced_even_when_manifest_is_unchanged(
    tmp_path, server
):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("A",))
    client = _client(tmp_path)
    client.check()
    with open(client.catalog_path, "wb") as handle:
        _ = handle.write(b"not a database")
    server.requests.clear()

    assert client.check(force=True) == {"success": True, "updated": True}
    assert _titles(client) == ["A"]
    assert [request["path"] for request in server.requests] == [
        "/v1/manifest.json",
        "/v1/snapshots/catalog-20261027T050000Z.sqlite.xz",
    ]


def test_newer_snapshot_replaces_the_old_one(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("old",))
    client = _client(tmp_path)
    client.check()
    server.publish(tmp_path, "2026-10-27T17:00:00Z", titles=("new",))
    assert client.check(force=True)["updated"] is True
    assert _titles(client) == ["new"]
    assert client.status()["built_at"] == "2026-10-27T17:00:00Z"


def test_the_error_of_the_last_check_is_kept_in_every_language(
    tmp_path, server, in_language
):
    manifest = server.publish(tmp_path, "2026-10-27T05:00:00Z")
    manifest["snapshot"]["sha256"] = "0" * 64
    server.files["/v1/manifest.json"] = json.dumps(manifest).encode()
    client = _client(tmp_path)
    english = client.check()["error"]
    sidecar = Path(client.sidecar_path)
    assert json.loads(sidecar.read_text("utf-8"))["last_error"] == english
    shown = in_language()
    # As after a restart of wLib: from the file.
    assert shown(_client(tmp_path).status())["last_error"] == f"⟦{english}⟧"
    # An older wLib wrote another error and knows no record.
    data = {**json.loads(sidecar.read_text("utf-8")), "last_error": "timed out"}
    sidecar.write_text(json.dumps(data), encoding="utf-8")
    assert shown(_client(tmp_path).status())["last_error"] == "timed out"


def test_hash_mismatch_keeps_the_old_catalog(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("old",))
    client = _client(tmp_path)
    client.check()
    manifest = server.publish(tmp_path, "2026-10-27T17:00:00Z", titles=("new",))
    manifest["snapshot"]["sha256"] = "0" * 64
    server.files["/v1/manifest.json"] = json.dumps(manifest).encode()
    result = client.check(force=True)
    assert result["success"] is False and "checksum" in result["error"]
    assert _titles(client) == ["old"]
    status = client.status()
    assert status["built_at"] == "2026-10-27T05:00:00Z"
    assert "checksum" in status["last_error"]
    assert _leftovers(client) == []


def test_oversized_download_is_rejected(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", corrupt=True)
    manifest = json.loads(server.files["/v1/manifest.json"])
    manifest["snapshot"]["size"] -= 1
    server.files["/v1/manifest.json"] = json.dumps(manifest).encode()
    client = _client(tmp_path)
    assert client.check()["success"] is False
    assert not os.path.exists(client.catalog_path)


def test_unsupported_schema_is_not_downloaded(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("old",))
    client = _client(tmp_path)
    client.check()
    server.publish(tmp_path, "2026-10-27T17:00:00Z", schema_version=2)
    server.requests.clear()
    result = client.check(force=True)
    assert result["success"] is False and "newer version of wLib" in result["error"]
    assert [request["path"] for request in server.requests] == ["/v1/manifest.json"]
    assert _titles(client) == ["old"]


def test_failure_before_replace_leaves_the_old_file(tmp_path, server, monkeypatch):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("old",))
    client = _client(tmp_path)
    client.check()
    before = open(client.catalog_path, "rb").read()
    server.publish(tmp_path, "2026-10-27T17:00:00Z", titles=("new",))

    def crash(path):
        raise RuntimeError("simulated crash")

    monkeypatch.setattr(client, "_verify", crash)
    assert client.check(force=True)["success"] is False
    assert open(client.catalog_path, "rb").read() == before
    assert _leftovers(client) == []


def test_library_database_is_not_modified(tmp_path, server, monkeypatch):
    from core import database

    library = tmp_path / "data" / "wlib.db"
    library.parent.mkdir(parents=True)
    monkeypatch.setattr(database, "DB_PATH", str(library))
    database.init_db()
    database.add_game("Kept", "/games/kept")
    before = hashlib.sha256(library.read_bytes()).hexdigest()
    mtime = library.stat().st_mtime_ns
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    _client(tmp_path).check()
    assert hashlib.sha256(library.read_bytes()).hexdigest() == before
    assert library.stat().st_mtime_ns == mtime


def test_requests_carry_no_query_cookies_or_library_data(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    _client(tmp_path).check()
    assert len(server.requests) == 2
    for request in server.requests:
        assert "?" not in request["path"]
        headers = {key.lower(): value for key, value in request["headers"].items()}
        assert "cookie" not in headers and "authorization" not in headers
        assert headers["user-agent"].startswith("wLib/9.9.9")
        assert set(headers) <= {"host", "user-agent", "accept-encoding", "connection"}


def test_unreachable_address_is_recorded_without_raising(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "WLIB_CATALOG_MANIFEST_URL", "http://127.0.0.1:9/v1/manifest.json"
    )
    client = _client(tmp_path)
    result = client.check()
    assert result["success"] is False
    assert client.status()["last_error"]
    assert client.status()["installed"] is False


def test_disabled_makes_no_requests_and_remove_deletes_files(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    enabled = {"on": True}
    client = _client(tmp_path, enabled=lambda: enabled["on"])
    client.check()
    assert os.path.exists(client.catalog_path) and os.path.exists(client.sidecar_path)
    enabled["on"] = False
    client.remove()
    server.requests.clear()
    assert client.check(force=True)["skipped"] == "disabled"
    assert server.requests == []
    assert not os.path.exists(client.catalog_path)
    assert not os.path.exists(client.sidecar_path)


def test_default_url_and_override(monkeypatch):
    monkeypatch.delenv("WLIB_CATALOG_MANIFEST_URL", raising=False)
    assert (
        catalog_module.manifest_url() == "https://wlib-db.thekirin.net/v1/manifest.json"
    )
    assert (
        catalog_module.snapshot_url(
            catalog_module.manifest_url(), "v1/snapshots/catalog-1.sqlite.xz"
        )
        == "https://wlib-db.thekirin.net/v1/snapshots/catalog-1.sqlite.xz"
    )
    monkeypatch.setenv(
        "WLIB_CATALOG_MANIFEST_URL", "http://127.0.0.1:8000/v1/manifest.json"
    )
    assert catalog_module.manifest_url() == "http://127.0.0.1:8000/v1/manifest.json"
    with pytest.raises(catalog_module.CatalogError):
        catalog_module.snapshot_url(catalog_module.manifest_url(), "../../etc/passwd")
    with pytest.raises(catalog_module.CatalogError):
        catalog_module.snapshot_url(
            catalog_module.manifest_url(), "https://evil.example/x.sqlite.xz"
        )


def test_background_check_stays_available_when_a_thread_cannot_start(
    tmp_path, monkeypatch
):
    class FailingThread:
        def __init__(self, *args, **kwargs):
            _ = (args, kwargs)

        def start(self):
            raise OSError("no threads")

    monkeypatch.setattr(catalog_module.threading, "Thread", FailingThread)
    client = _client(tmp_path)
    assert client.start_background() is False
    # A later attempt is not blocked by a stuck "checking" flag.
    assert client.status()["checking"] is False


def test_background_check_does_not_block(tmp_path, server, monkeypatch):
    # conftest disables start_background for Api(); exercise the real one here.
    monkeypatch.undo()
    monkeypatch.setenv("WLIB_CATALOG_MANIFEST_URL", server.base + "v1/manifest.json")
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    client = _client(tmp_path)
    assert client.start_background() is True
    for _ in range(200):
        if not client.status()["checking"]:
            break
        threading.Event().wait(0.02)
    assert client.status()["installed"] is True


def test_failed_check_is_retried_after_15_minutes(tmp_path, server):
    clock = Clock()
    assert _client(tmp_path, clock).check()["success"] is False
    server.requests.clear()
    clock.now += 600
    assert _client(tmp_path, clock).check()["skipped"] == "recent"
    clock.now += 301
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    assert _client(tmp_path, clock).check()["success"] is True


def test_startup_removes_stale_catalog_temp_files(tmp_path):
    import os
    import time

    data = tmp_path / "data"
    data.mkdir()
    stale = data / ".catalog-abc.xz"
    fresh = data / ".catalog-def.db"
    other = data / "keep.db"
    for path in (stale, fresh, other):
        path.write_bytes(b"x")
    old = time.time() - 2 * 60 * 60
    os.utime(stale, (old, old))
    os.utime(other, (old, old))
    _ = CatalogClient(str(data), app_version="9.9.9")
    assert not stale.exists()
    assert fresh.exists()
    assert other.exists()


def test_catalog_replace_waits_for_a_reader_on_windows(tmp_path, monkeypatch):
    from core import catalog

    source = tmp_path / "new.db"
    target = tmp_path / "catalog.db"
    source.write_text("new")
    target.write_text("old")
    real_replace = os.replace
    attempts = []

    def replace(src, dst):
        attempts.append(src)
        if len(attempts) < 3:
            raise PermissionError(5, "Access is denied")
        real_replace(src, dst)

    monkeypatch.setattr(catalog, "_ON_WINDOWS", True)
    monkeypatch.setattr(catalog.os, "replace", replace)
    monkeypatch.setattr(catalog.time, "sleep", lambda _s: None)
    catalog.replace_retrying(str(source), str(target))
    assert target.read_text() == "new" and len(attempts) == 3

    # Elsewhere a refusal is not a transient reader, so it fails at once.
    monkeypatch.setattr(catalog, "_ON_WINDOWS", False)
    attempts.clear()
    source.write_text("again")
    with pytest.raises(PermissionError):
        catalog.replace_retrying(str(source), str(target))
    assert len(attempts) == 1


def test_on_installed_runs_only_after_a_new_snapshot_installs(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    clock = Clock()
    calls: list[str] = []
    client = _client(tmp_path, clock)
    client.on_installed = lambda: calls.append(client.installed_sha256())

    assert client.installed_sha256() == ""
    assert client.check()["updated"] is True
    assert len(calls) == 1 and calls[0]
    # Same hash in the manifest: nothing new installs.
    assert client.check(force=True)["updated"] is False
    # Within the check interval: skipped.
    assert client.check()["skipped"] == "recent"
    assert len(calls) == 1


def test_on_installed_error_does_not_fail_the_check(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    client = _client(tmp_path)

    def broken() -> None:
        raise RuntimeError("boom")

    client.on_installed = broken
    assert client.check() == {"success": True, "updated": True}
    assert client.status()["last_error"] is None


def test_first_background_run_calls_back_for_an_installed_snapshot(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z")
    clock = Clock()
    _client(tmp_path, clock).check()
    calls: list[int] = []
    client = _client(tmp_path, clock)
    client.on_installed = lambda: calls.append(1)

    client._run_check(False)  # the check itself is "recent" and skipped
    client._run_check(False)
    assert calls == [1]


def test_first_background_run_without_a_catalog_does_not_call_back(tmp_path):
    calls: list[int] = []
    client = CatalogClient(
        str(tmp_path / "data"), app_version="9.9.9", enabled=lambda: False
    )
    client.on_installed = lambda: calls.append(1)
    client._run_check(False)
    assert calls == []


def test_snapshot_with_lc_data_installs_and_old_lookups_still_work(
    tmp_path, server, monkeypatch
):
    """A snapshot with LC tables and title links keeps schema 1 and the F95/DLsite reads."""
    from catalog_fakes import fixture_json

    from catalog_server.links import rebuild_links
    from catalog_server.runner import manifest_sources
    from catalog_server.sources.lc import parse_page
    from catalog_server.store import StateStore
    from core import database
    from core.game_lookup import f95_thread_cover, resolve_page

    stamp = "2026-11-18T05:00:00Z"
    folder = tmp_path / "build"
    folder.mkdir()
    store = CatalogStore(str(folder / "catalog.sqlite"))
    state = StateStore(str(folder / "state.sqlite"))
    lc_rows, names, *_ = parse_page(fixture_json("lc_latest_page.json"))
    store.upsert("lc_threads", "thread_id", lc_rows, stamp)
    store.upsert_lc_prefix_names(names)
    store.upsert(
        "f95_threads",
        "thread_id",
        [
            {
                "thread_id": 100,
                "title": "Dirty Fame",
                "creator": "Vixwood Games",
                "cover_url": "https://attachments.f95zone.to/cover.png",
                "url": "https://f95zone.to/threads/100/",
            }
        ],
        stamp,
    )
    store.upsert(
        "dlsite_works",
        "product_id",
        [
            {
                "product_id": "RJ123",
                "title": "Work",
                "circle": "Circle",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html",
            }
        ],
        stamp,
    )
    assert rebuild_links(store) == 1
    for name in ("f95", "lc", "dlsite"):
        state.record_source(state.start_run(stamp), name, "ok", 1, 1, None, stamp)
    sources = manifest_sources(store, state)
    snapshot = build_snapshot(store, str(folder / "out"), stamp)
    store.close()
    state.close()
    data = open(snapshot.path, "rb").read()
    path = f"v1/snapshots/{snapshot.name}"
    server.files["/" + path] = data
    server.files["/v1/manifest.json"] = json.dumps(
        {
            "schema_version": 1,
            "generated_at": stamp,
            "snapshot": {
                "path": path,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "uncompressed_size": snapshot.uncompressed_size,
            },
            "sources": sources,
        }
    ).encode()

    client = _client(tmp_path)
    assert client.check() == {"success": True, "updated": True}
    status = client.status()
    assert status["sources"]["lc"] == {"count": 90, "updated_at": stamp}
    assert list(status["sources"])[:2] == ["f95", "lc"]
    conn = sqlite3.connect(f"file:{client.catalog_path}?mode=ro", uri=True)
    try:
        assert conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone() == ("1",)
        assert conn.execute("SELECT * FROM links").fetchall() == [
            ("lc", "25050", "f95", "100", "title")
        ]
    finally:
        conn.close()

    # The app's existing reads ignore LC tables and LC links.
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "data" / "wlib.db"))
    database.init_db()
    assert f95_thread_cover("100") == "https://attachments.f95zone.to/cover.png"
    dlsite = resolve_page("https://www.dlsite.com/maniax/work/=/product_id/RJ123.html")
    assert dlsite["catalog_entry"]["title"] == "Work"
    # The title link gives an F95 page no LC identity: the app has no LC links yet.
    f95 = resolve_page("https://f95zone.to/threads/100/")
    assert all(link["source"] != "lc" for link in f95["ids"])


class _ServerStorage:
    """The builder's `Storage`, writing into the local test server."""

    def __init__(self, server):
        self.server = server

    def put_file(self, key, path, content_type, cache_control):
        with open(path, "rb") as handle:
            self.server.files["/" + key] = handle.read()

    def put_bytes(self, key, data, content_type, cache_control):
        self.server.files["/" + key] = data

    def list_keys(self, prefix):
        return sorted(k[1:] for k in self.server.files if k[1:].startswith(prefix))

    def delete(self, key):
        self.server.files.pop("/" + key, None)

    def get_bytes(self, key):
        return self.server.files.get("/" + key)


def _publish_itch(tmp_path, server, stamp, *, new_data):
    """Build and publish a v1 snapshot with one itch.io game, as the builder
    does; with `new_data`, the game has platforms and dates and the builder
    state holds staged screenshots and sweep outcomes."""
    from catalog_server.groups import rebuild_groups
    from catalog_server.publish import publish, publish_refusal, published_sources
    from catalog_server.runner import manifest_sources
    from catalog_server.store import open_stores

    folder = tmp_path / f"itch-{stamp.replace(':', '')}"
    catalog, state = open_stores(str(folder))
    row = {
        "id": "studio/game",
        "title": "Itch Game",
        "developers": ["Studio"],
        "url": "https://studio.itch.io/game",
    }
    if new_data:
        row |= {
            "platforms": ["windows", "linux"],
            "updated_at": "2026-12-09T22:11:02Z",
            "created_at": "2026-12-02T00:46:23Z",
        }
        state.put_itch_gallery(
            "studio/game",
            "2026-12-09T22:11:02Z",
            ["https://img.itch.zone/s/game-0.png"],
            stamp,
        )
        state.record_outcome("itch", stamp, "named", "studio/game", "ok", stamp)
        state.put("itch", "sweep_named_after", "studio/game")
    catalog.upsert("itch_games", "id", [row], stamp)
    rebuild_groups(catalog)
    storage = _ServerStorage(server)
    sources = manifest_sources(catalog, state)
    assert publish_refusal(published_sources(storage), sources) == ""
    snapshot = build_snapshot(catalog, str(folder / "out"), stamp)
    manifest = publish(storage, snapshot, sources)
    catalog.close()
    state.close()
    return manifest


def _itch_row(client):
    conn = sqlite3.connect(f"file:{client.catalog_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        row = conn.execute(
            "SELECT id, developers, platforms, created_at, updated_at FROM itch_games"
        ).fetchall()
        return tables, row
    finally:
        conn.close()


def test_itch_data_publishes_and_installs_under_the_v1_format(tmp_path, server):
    from core.catalog_discover import build_index

    manifest = _publish_itch(tmp_path, server, "2026-12-17T05:00:00Z", new_data=False)
    assert manifest["schema_version"] == 1
    assert manifest["sources"]["itch"]["count"] == 1
    client = _client(tmp_path)
    assert client.check()["updated"] is True
    tables, row = _itch_row(client)
    assert row == [("studio/game", '["Studio"]', "[]", None, None)]

    _publish_itch(tmp_path, server, "2026-12-18T05:00:00Z", new_data=True)
    assert client.check(force=True)["updated"] is True
    tables, row = _itch_row(client)
    assert row == [
        (
            "studio/game",
            '["Studio"]',
            '["windows", "linux"]',
            "2026-12-02T00:46:23Z",
            "2026-12-09T22:11:02Z",
        )
    ]
    # The builder's staged screenshots and cursors never reach the app.
    assert not tables & {"itch_gallery", "sweep_outcomes", "kv"}
    with open(client.catalog_path, "rb") as handle:
        raw = handle.read()
    assert b"img.itch.zone/s/" not in raw and b"sweep_named_after" not in raw
    assert build_index(client.catalog_path, tmp_path / "index.sqlite").entries == 1

    # A broken later publish leaves the installed catalog as it was.
    manifest = _publish_itch(tmp_path, server, "2026-12-19T05:00:00Z", new_data=True)
    manifest["snapshot"]["sha256"] = "0" * 64
    server.files["/v1/manifest.json"] = json.dumps(manifest).encode()
    result = client.check(force=True)
    assert result["success"] is False and "checksum" in result["error"]
    assert client.status()["built_at"] == "2026-12-18T05:00:00Z"
    assert _itch_row(client)[1][0][3] == "2026-12-02T00:46:23Z"
    assert _leftovers(client) == []


def _publish_listings(tmp_path, server, stamp, *, new_data):
    """Build and publish a v1 snapshot with one work, its newest Anime-Sharing
    thread and an older English one; without `new_data` the snapshot has no
    `listing_relations` table, as an older builder made it."""
    from catalog_server.groups import rebuild_groups
    from catalog_server.links import rebuild_links
    from catalog_server.publish import publish, publish_refusal, published_sources
    from catalog_server.runner import manifest_sources
    from catalog_server.store import open_stores

    folder = tmp_path / f"listings-{stamp.replace(':', '')}"
    catalog, state = open_stores(str(folder))
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [{"product_id": "RJ01748604", "title": "Work", "url": "d", "site": "maniax"}],
        stamp,
    )
    catalog.upsert(
        "animesharing_threads",
        "thread_id",
        [
            {
                "thread_id": thread_id,
                "raw_title": title,
                "title": title,
                "dlsite_codes": ["RJ01748604"],
                "fanza_codes": [],
                "language": language,
                "url": f"https://www.anime-sharing.com/threads/{thread_id}/",
            }
            for thread_id, title, language in (
                (2144998, "JP", "Japanese"),
                (2100000, "EN", "English"),
            )
        ],
        stamp,
    )
    rebuild_links(catalog)
    rebuild_groups(catalog)
    if not new_data:
        with catalog.conn:
            _ = catalog.conn.execute("DROP TABLE listing_relations")
    storage = _ServerStorage(server)
    sources = manifest_sources(catalog, state)
    assert publish_refusal(published_sources(storage), sources) == ""
    snapshot = build_snapshot(catalog, str(folder / "out"), stamp)
    manifest = publish(storage, snapshot, sources)
    catalog.close()
    state.close()
    return manifest


def _groups_and_relations(client):
    conn = sqlite3.connect(f"file:{client.catalog_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        groups = conn.execute(
            "SELECT src, id, group_key FROM game_groups ORDER BY src, id"
        ).fetchall()
        return tables, groups
    finally:
        conn.close()


def test_listing_relations_publish_and_install_under_the_v1_format(
    tmp_path, server, monkeypatch
):
    from core import database, game_lookup
    from core.catalog_discover import build_index

    client = _client(tmp_path)
    os.makedirs(client.data_dir, exist_ok=True)
    monkeypatch.setattr(database, "DB_PATH", os.path.join(client.data_dir, "wlib.db"))
    database.init_db()
    work = ("dlsite", "RJ01748604")

    manifest = _publish_listings(
        tmp_path, server, "2026-12-17T05:00:00Z", new_data=False
    )
    assert manifest["schema_version"] == 1
    assert client.check()["updated"] is True
    tables, old_groups = _groups_and_relations(client)
    assert "listing_relations" not in tables
    # An older snapshot gives no alternatives; groups still work.
    assert game_lookup.catalog_related_listings([work]) == {}
    assert ("animesharing", "2144998") in game_lookup.catalog_group_partners([work])[
        work
    ]
    old_index = build_index(client.catalog_path, tmp_path / "old-index.sqlite")

    _publish_listings(tmp_path, server, "2026-12-18T05:00:00Z", new_data=True)
    assert client.check(force=True)["updated"] is True
    tables, groups = _groups_and_relations(client)
    assert "listing_relations" in tables
    # The v1 projection that released apps read is the same.
    assert groups == old_groups
    related = game_lookup.catalog_related_listings([work])[work]
    assert [(item.external_id, item.language) for item in related] == [
        ("2100000", "English")
    ]
    new_index = build_index(client.catalog_path, tmp_path / "new-index.sqlite")
    assert new_index.entries == old_index.entries

    # A broken later publish keeps the installed catalog and its relations.
    manifest = _publish_listings(
        tmp_path, server, "2026-12-19T05:00:00Z", new_data=True
    )
    manifest["snapshot"]["sha256"] = "0" * 64
    server.files["/v1/manifest.json"] = json.dumps(manifest).encode()
    result = client.check(force=True)
    assert result["success"] is False and "checksum" in result["error"]
    assert client.status()["built_at"] == "2026-12-18T05:00:00Z"
    assert game_lookup.catalog_related_listings([work])
    assert _leftovers(client) == []

    # Rolling the builder back (no table) turns relation reads off again.
    _publish_listings(tmp_path, server, "2026-12-20T05:00:00Z", new_data=False)
    assert client.check(force=True)["updated"] is True
    assert game_lookup.catalog_related_listings([work]) == {}


# Optional packages ----------------------------------------------------------


def _gallery(tmp_path, name, urls=("https://img.itch.zone/a.png",)):
    from catalog_server.packages import GalleryListing, build_gallery_package

    package = build_gallery_package(
        [GalleryListing("itch", "studio/game", "2026-12-01T00:00:00Z", tuple(urls))],
        str(tmp_path / f"pkg-{name}"),
    )
    assert package is not None
    return package


def _publish_with_package(
    server, tmp_path, stamp, package, *, core_sha256=None, edit=None
):
    manifest = server.publish(tmp_path, stamp)
    path = f"v1/packages/{package.name}"
    server.files["/" + path] = open(package.path, "rb").read()
    descriptor = {
        "kind": "gallery",
        "format": 1,
        "core_sha256": core_sha256 or manifest["snapshot"]["sha256"],
        "path": path,
        "size": package.size,
        "sha256": package.sha256,
        "uncompressed_size": package.uncompressed_size,
        "rows": package.rows,
    }
    if edit is not None:
        edit(descriptor)
    manifest["packages"] = [descriptor]
    server.files["/v1/manifest.json"] = json.dumps(manifest).encode()
    return manifest


class Switch:
    def __init__(self, on=True):
        self.on = on

    def __call__(self):
        return self.on


def _optional_client(tmp_path, switch, clock=None, opener=None):
    kwargs = {} if opener is None else {"opener": opener}
    return CatalogClient(
        str(tmp_path / "data"),
        app_version="9.9.9",
        clock=clock or Clock(),
        optional_enabled=switch,
        **kwargs,
    )


def _package_paths(server):
    return [r["path"] for r in server.requests if r["path"].startswith("/v1/packages/")]


def test_optional_package_is_off_by_default(tmp_path, server):
    _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a")
    )
    client = _client(tmp_path)
    assert client.check() == {"success": True, "updated": True}
    assert _package_paths(server) == []
    assert not os.path.exists(os.path.join(client.data_dir, "catalog-packages"))
    assert client.status()["optional"]["packages"] == {}


def test_optional_package_installs_and_is_bound_to_the_core(tmp_path, server):
    package = _gallery(tmp_path, "a")
    manifest = _publish_with_package(server, tmp_path, "2026-12-18T05:00:00Z", package)
    client = _optional_client(tmp_path, Switch())
    result = client.check()
    assert result["updated"] is True
    assert result["optional"] == {"success": True, "installed": ["gallery"]}
    path = catalog_module.package_file(client.data_dir, "gallery")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    assert conn.execute("SELECT url FROM gallery_assets").fetchall() == [
        ("https://img.itch.zone/a.png",)
    ]
    conn.close()
    entry = catalog_module.installed_packages(client.data_dir)["gallery"]
    assert entry["core_sha256"] == manifest["snapshot"]["sha256"]
    status = client.status()["optional"]
    assert status["enabled"] is True and status["last_error"] is None
    assert status["packages"]["gallery"]["active"] is True
    assert status["packages"]["gallery"]["rows"] == 1
    # Unchanged on the next check: no download of core or package.
    server.requests.clear()
    assert client.check(force=True)["updated"] is False
    assert _package_paths(server) == []
    assert [n for n in os.listdir(client.packages_dir) if n.startswith(".")] == []


def test_identical_package_rebinds_to_a_new_core_without_download(tmp_path, server):
    package = _gallery(tmp_path, "a")
    _publish_with_package(server, tmp_path, "2026-12-18T05:00:00Z", package)
    client = _optional_client(tmp_path, Switch())
    _ = client.check()
    server.requests.clear()
    manifest = _publish_with_package(server, tmp_path, "2026-12-19T05:00:00Z", package)
    assert client.check(force=True)["updated"] is True
    assert _package_paths(server) == []
    entry = catalog_module.installed_packages(client.data_dir)["gallery"]
    assert entry["core_sha256"] == manifest["snapshot"]["sha256"]


def test_package_for_another_core_is_not_installed_or_read(tmp_path, server):
    _publish_with_package(
        server,
        tmp_path,
        "2026-12-18T05:00:00Z",
        _gallery(tmp_path, "a"),
        core_sha256="f" * 64,
    )
    client = _optional_client(tmp_path, Switch())
    assert client.check()["optional"] == {"success": True, "installed": []}
    assert _package_paths(server) == []
    assert client.status()["optional"]["packages"] == {}


def test_withdrawn_package_is_removed(tmp_path, server):
    _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a")
    )
    client = _optional_client(tmp_path, Switch())
    _ = client.check()
    server.publish(tmp_path, "2026-12-19T05:00:00Z")  # core only
    _ = client.check(force=True)
    assert catalog_module.installed_packages(client.data_dir) == {}
    assert not os.path.exists(catalog_module.package_file(client.data_dir, "gallery"))


@pytest.mark.parametrize(
    ("edit", "error"),
    [
        (lambda d: d.update(size=d["size"] - 1), "larger than the manifest says"),
        (lambda d: d.update(size=d["size"] + 1), "incomplete"),
        (lambda d: d.update(uncompressed_size=10), "larger than allowed"),
    ],
)
def test_bad_package_keeps_the_core_and_records_the_error(
    tmp_path, server, edit, error
):
    _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a"), edit=edit
    )
    client = _optional_client(tmp_path, Switch())
    result = client.check()
    assert result["success"] is True and result["updated"] is True
    assert result["optional"]["success"] is False
    assert error in result["optional"]["error"]
    assert _titles(client) == ["A"]
    assert catalog_module.installed_packages(client.data_dir) == {}
    assert error in client.status()["optional"]["last_error"]
    assert [n for n in os.listdir(client.packages_dir) if n.startswith(".")] == []


def test_corrupt_package_fails_its_checksum(tmp_path, server):
    package = _gallery(tmp_path, "a")
    _publish_with_package(server, tmp_path, "2026-12-18T05:00:00Z", package)
    data = server.files[f"/v1/packages/{package.name}"]
    server.files[f"/v1/packages/{package.name}"] = bytes([data[0] ^ 1]) + data[1:]
    client = _optional_client(tmp_path, Switch())
    assert "checksum" in client.check()["optional"]["error"]


def test_package_of_the_wrong_kind_is_refused(tmp_path, server):
    import lzma

    package = _gallery(tmp_path, "a")
    # Rewrite the package's kind, then publish it under a matching digest.
    raw = tmp_path / "wrong.db"
    raw.write_bytes(lzma.decompress(open(package.path, "rb").read()))
    conn = sqlite3.connect(raw)
    conn.execute("UPDATE meta SET value = 'other' WHERE key = 'package_kind'")
    conn.commit()
    conn.close()
    data = lzma.compress(raw.read_bytes())
    digest = hashlib.sha256(data).hexdigest()
    path = f"v1/packages/gallery-{digest}.sqlite.xz"
    manifest = server.publish(tmp_path, "2026-12-18T05:00:00Z")
    server.files["/" + path] = data
    manifest["packages"] = [
        {
            "kind": "gallery",
            "format": 1,
            "core_sha256": manifest["snapshot"]["sha256"],
            "path": path,
            "size": len(data),
            "sha256": digest,
            "uncompressed_size": raw.stat().st_size,
        }
    ]
    server.files["/v1/manifest.json"] = json.dumps(manifest).encode()
    client = _optional_client(tmp_path, Switch())
    assert "does not match" in client.check()["optional"]["error"]
    assert catalog_module.installed_packages(client.data_dir) == {}


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d.update(path="v1/packages/../snapshots/x.sqlite.xz"),
        lambda d: d.update(
            path="https://evil.test/v1/packages/gallery-" + d["sha256"] + ".sqlite.xz"
        ),
        lambda d: d.update(path="v1/packages/gallery-" + "0" * 64 + ".sqlite.xz"),
        lambda d: d.update(size=200 * 1024 * 1024),
        lambda d: d.update(kind="artwork"),
        lambda d: d.update(format=2),
        lambda d: d.update(core_sha256="nope"),
    ],
)
def test_invalid_descriptors_are_skipped_before_any_request(tmp_path, server, edit):
    _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a"), edit=edit
    )
    client = _optional_client(tmp_path, Switch())
    result = client.check()
    assert result["updated"] is True
    assert result["optional"] == {"success": True, "installed": []}
    assert _package_paths(server) == []


def test_too_many_descriptors_are_bounded(tmp_path, server):
    manifest = _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a")
    )
    good = manifest["packages"][0]
    manifest["packages"] = [{"kind": "x"}] * 4 + [good]
    assert catalog_module.package_descriptors(manifest) == []


def test_off_origin_redirect_is_refused():
    handler = catalog_module._SameOriginRedirects(
        catalog_module._origin("https://wlib-db.example/v1/manifest.json")
    )
    from urllib.request import Request

    request = Request("https://wlib-db.example/v1/packages/x")
    with pytest.raises(catalog_module.CatalogError, match="another host"):
        handler.redirect_request(request, None, 302, "Found", {}, "https://evil.test/x")
    same = handler.redirect_request(
        request, None, 302, "Found", {}, "https://wlib-db.example/v1/other"
    )
    assert same is not None and same.full_url == "https://wlib-db.example/v1/other"


def test_switching_off_during_download_stops_the_install(tmp_path, server):
    package = _gallery(tmp_path, "a")
    _publish_with_package(server, tmp_path, "2026-12-18T05:00:00Z", package)
    switch = Switch()
    real_open = catalog_module._urllib_open

    def opener(url, headers):
        response = real_open(url, headers)
        if "/v1/packages/" in url:
            switch.on = False  # the user switches it off mid-download
        return response

    client = _optional_client(tmp_path, switch, opener=opener)
    result = client.check()
    assert result["updated"] is True and _titles(client) == ["A"]
    assert result["optional"]["cancelled"] is True
    assert catalog_module.installed_packages(client.data_dir) == {}
    assert not os.path.exists(catalog_module.package_file(client.data_dir, "gallery"))


def test_new_core_during_download_discards_the_package(tmp_path, server):
    package = _gallery(tmp_path, "a")
    _publish_with_package(server, tmp_path, "2026-12-18T05:00:00Z", package)
    real_open = catalog_module._urllib_open
    holder = {}

    def opener(url, headers):
        if "/v1/packages/" in url:
            # Another core lands while the package downloads.
            sidecar = holder["client"]._read_sidecar()
            sidecar["manifest"]["snapshot"]["sha256"] = "e" * 64
            holder["client"]._write_sidecar(sidecar)
        return real_open(url, headers)

    client = _optional_client(tmp_path, Switch(), opener=opener)
    holder["client"] = client
    result = client.check()
    assert result["optional"]["cancelled"] is True
    assert catalog_module.installed_packages(client.data_dir) == {}


def test_local_only_blocks_package_requests(tmp_path, server):
    _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a")
    )
    allowed = Switch()
    client = CatalogClient(
        str(tmp_path / "data"),
        app_version="9.9.9",
        clock=Clock(),
        optional_enabled=lambda: True,
        network_allowed=allowed,
    )
    real = client._update

    def update_then_block(*args, **kwargs):
        out = real(*args, **kwargs)
        allowed.on = False  # Local only switched on after the core installed
        return out

    client._update = update_then_block
    result = client.check()
    assert result.get("skipped") == "local_only"
    assert _db_state(client)[2] == hashlib.sha256(_db_state(client)[0]).hexdigest()
    assert _package_paths(server) == []


def test_offline_keeps_the_installed_package(tmp_path, server):
    _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a")
    )
    client = _optional_client(tmp_path, Switch())
    _ = client.check()
    server.files.clear()
    assert client.check(force=True)["success"] is False
    assert client.status()["optional"]["packages"]["gallery"]["active"] is True


def test_remove_packages_keeps_the_core_and_remove_takes_both(tmp_path, server):
    _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a")
    )
    client = _optional_client(tmp_path, Switch())
    _ = client.check()
    client.remove_packages()
    assert not os.path.exists(client.packages_dir)
    assert _titles(client) == ["A"]
    _ = client.check(force=True)
    assert catalog_module.installed_packages(client.data_dir)
    client.remove()
    assert not os.path.exists(client.packages_dir)
    assert not os.path.exists(client.catalog_path)


def test_leftover_package_files_go_at_start(tmp_path, server):
    _publish_with_package(
        server, tmp_path, "2026-12-18T05:00:00Z", _gallery(tmp_path, "a")
    )
    client = _optional_client(tmp_path, Switch())
    _ = client.check()
    os.remove(client.packages_sidecar_path)  # a removal that left the file
    old = os.path.join(client.packages_dir, ".package-stale.xz")
    open(old, "wb").close()
    os.utime(old, (1, 1))
    _ = _optional_client(tmp_path, Switch())
    assert os.listdir(client.packages_dir) == []


def test_package_activation_failure_keeps_previous_gallery(
    tmp_path, server, monkeypatch
):
    stamp = "2026-12-18T05:00:00Z"
    _publish_with_package(server, tmp_path, stamp, _gallery(tmp_path, "first"))
    client = _optional_client(tmp_path, Switch())
    assert client.check()["optional"]["success"]
    previous = catalog_module.active_package_path(client.data_dir, "gallery")
    before = catalog_module._file_sha256(previous)
    (tmp_path / "second").mkdir()
    _publish_with_package(
        server,
        tmp_path / "second",
        stamp,
        _gallery(tmp_path, "next", ("https://img.itch.zone/b.png",)),
    )

    def fail_write(*args):
        raise OSError("disk full")

    monkeypatch.setattr(client, "_write_package_sidecar", fail_write)
    result = client.check(force=True)
    assert result["success"] and not result["optional"]["success"]
    assert catalog_module.active_package_path(client.data_dir, "gallery") == previous
    assert catalog_module._file_sha256(previous) == before
    assert _titles(client) == ["A"]


def test_short_expanded_package_rejected(tmp_path, server):
    _publish_with_package(
        server,
        tmp_path,
        "2026-12-18T05:00:00Z",
        _gallery(tmp_path, "a"),
        edit=lambda d: d.update(uncompressed_size=d["uncompressed_size"] + 1),
    )
    client = _optional_client(tmp_path, Switch())
    result = client.check()
    assert result["success"] and not result["optional"]["success"]
    assert not catalog_module.active_package_path(client.data_dir, "gallery")


def test_unrelated_files_survive_start_and_removal(tmp_path, server):
    client = _optional_client(tmp_path, Switch())
    os.makedirs(client.packages_dir)
    personal = tmp_path / "data" / "catalog-packages" / "unrelated.db"
    personal.write_bytes(b"personal")
    client = _optional_client(tmp_path, Switch())
    client.remove_packages()
    assert personal.read_bytes() == b"personal"


def test_rebinding_rechecks_permission(tmp_path, server, monkeypatch):
    gallery = _gallery(tmp_path, "a")
    _publish_with_package(server, tmp_path, "2026-12-18T05:00:00Z", gallery)
    switch = Switch()
    client = _optional_client(tmp_path, switch)
    assert client.check()["optional"]["success"]
    _publish_with_package(server, tmp_path, "2026-12-19T05:00:00Z", gallery)
    original = catalog_module._file_sha256

    def disable(path):
        value = original(path)
        if os.path.dirname(path) == client.packages_dir:
            switch.on = False
            client.remove_packages()
        return value

    monkeypatch.setattr(catalog_module, "_file_sha256", disable)
    assert client.check(force=True)["optional"].get("cancelled")
    assert not os.path.exists(client.packages_sidecar_path)


# Core patches: fallback, activation and recovery --------------------------


def _corrupt_patch(server, descriptor):
    path = "/" + descriptor["path"]
    data = bytearray(server.files[path])
    data[len(data) // 2] ^= 0xFF
    server.files[path] = bytes(data)


def _db_state(client):
    with open(client.catalog_path, "rb") as handle:
        data = handle.read()
    with open(client.sidecar_path, encoding="utf-8") as handle:
        sidecar = json.load(handle)
    return data, sidecar["manifest"], sidecar["catalog_sha256"]


def test_patch_failure_falls_back_once_and_refreshes_once(tmp_path, server):
    calls = []
    client, _, second, descriptor = _installed_pair(
        tmp_path, server, on_installed=lambda: calls.append(1)
    )
    _corrupt_patch(server, descriptor)
    assert client.check(force=True) == {"success": True, "updated": True}
    assert server.paths() == [
        "/v1/manifest.json",
        "/" + descriptor["path"],
        "/" + second["snapshot"]["path"],
    ]
    # One install callback for the first full install, one for this update.
    assert len(calls) == 2
    assert _titles(client)[-1] == "New"


def test_patch_success_refreshes_readers_once(tmp_path, server):
    calls = []
    client, _, _, _ = _installed_pair(
        tmp_path, server, on_installed=lambda: calls.append(1)
    )
    calls.clear()
    assert client.check(force=True)["updated"] is True
    assert calls == [1]


def test_patch_and_full_failure_keep_the_previous_catalog(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    before = _db_state(client)
    _corrupt_patch(server, descriptor)
    del server.files["/" + second["snapshot"]["path"]]

    result = client.check(force=True)

    assert result["success"] is False
    assert _db_state(client) == before
    assert _titles(client)[-1] == MANY[-1]
    assert _leftovers(client) == []
    # Exactly one patch and one full attempt; no retry loop.
    assert len(server.requests) == 3
    # The next check waits for the failed-check retry interval.
    server.requests.clear()
    assert client.check() == {"success": True, "skipped": "recent"}
    assert server.requests == []


def test_revoked_permission_stops_the_fallback(tmp_path, server):
    allowed = {"on": True}
    client, _, second, descriptor = _installed_pair(
        tmp_path, server, network_allowed=lambda: allowed["on"]
    )
    before = _db_state(client)
    _corrupt_patch(server, descriptor)
    real = client._opener

    def opener(url, headers):
        response = real(url, headers)
        if "/v1/patches/" in url:
            allowed["on"] = False  # Local only came on during the patch
        return response

    client._opener = opener
    assert client.check(force=True) == {"success": True, "skipped": "local_only"}
    assert "/" + second["snapshot"]["path"] not in server.paths()
    assert _db_state(client) == before


def test_disabled_catalog_does_not_activate_a_staged_patch(tmp_path, server):
    enabled = {"on": True}
    client, _, _, _ = _installed_pair(tmp_path, server, enabled=lambda: enabled["on"])
    before = _db_state(client)
    real_verify = client._verify

    def verify(path):
        real_verify(path)
        enabled["on"] = False  # turned off between verification and activation

    client._verify = verify
    assert client.check(force=True)["updated"] is False
    assert _db_state(client) == before
    assert _leftovers(client) == []


def test_interrupted_patch_install_keeps_the_previous_catalog(
    tmp_path, server, monkeypatch
):
    client, _, _, _ = _installed_pair(tmp_path, server)
    before = _db_state(client)

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(catalog_module, "apply_core_patch", interrupted)
    with pytest.raises(KeyboardInterrupt):
        client.check(force=True)
    assert _db_state(client) == before
    assert _leftovers(client) == []


@pytest.mark.skipif(sys.platform != "linux", reason="reads /proc/self/fd")
def test_patch_base_is_closed_before_replacement(tmp_path, server, monkeypatch):
    client, _, _, _ = _installed_pair(tmp_path, server)
    real_replace = os.replace
    open_at_replace = []

    def replace(source, target):
        if target == client.catalog_path:
            folder = "/proc/self/fd"
            for name in os.listdir(folder):
                try:
                    if os.readlink(os.path.join(folder, name)) == target:
                        open_at_replace.append(name)
                except OSError:
                    pass
        real_replace(source, target)

    monkeypatch.setattr(os, "replace", replace)
    assert client.check(force=True)["updated"] is True
    assert open_at_replace == []


def test_patch_install_waits_out_a_windows_reader(tmp_path, server, monkeypatch):
    client, _, second, _ = _installed_pair(tmp_path, server)
    monkeypatch.setattr(catalog_module, "_ON_WINDOWS", True)
    real_replace = os.replace
    refusals = {"left": 3}

    def replace(source, target):
        if target == client.catalog_path and refusals["left"]:
            refusals["left"] -= 1
            raise PermissionError(13, "The file is in use by another process")
        real_replace(source, target)

    monkeypatch.setattr(catalog_module.os, "replace", replace)
    assert client.check(force=True)["updated"] is True
    assert refusals["left"] == 0
    assert _db_state(client)[1] == second


def test_locked_catalog_keeps_the_previous_install(tmp_path, server, monkeypatch):
    client, _, _, _ = _installed_pair(tmp_path, server)
    before = _db_state(client)
    monkeypatch.setattr(catalog_module, "_ON_WINDOWS", True)
    monkeypatch.setattr(catalog_module, "REPLACE_RETRY_SECONDS", 0.2)
    real_replace = os.replace

    def replace(source, target):
        if target == client.catalog_path:
            raise PermissionError(13, "The file is in use by another process")
        real_replace(source, target)

    monkeypatch.setattr(catalog_module.os, "replace", replace)
    result = client.check(force=True)
    assert result["success"] is False
    # The patch failed to activate; the full fallback met the same lock.
    assert len(server.requests) == 3
    assert _db_state(client) == before
    assert _leftovers(client) == []


def test_unchanged_core_with_a_patch_needs_only_the_manifest(tmp_path, server):
    client, _, _, _ = _installed_pair(tmp_path, server)
    assert client.check(force=True)["updated"] is True
    server.requests.clear()
    assert client.check(force=True) == {"success": True, "updated": False}
    assert server.paths() == ["/v1/manifest.json"]


def test_legacy_manifest_installs_the_full_snapshot(tmp_path, server):
    client, _, second, _ = _installed_pair(tmp_path, server)
    del second["core_patches"]
    server.files["/v1/manifest.json"] = json.dumps(second).encode()
    assert client.check(force=True)["updated"] is True
    assert server.paths() == ["/v1/manifest.json", "/" + second["snapshot"]["path"]]


def test_client_without_the_base_downloads_the_full_snapshot(tmp_path, server):
    first = server.publish(tmp_path, "2026-10-26T05:00:00Z", titles=("Older",))
    client = _client(tmp_path)
    assert client.check()["updated"] is True  # installs an older core
    middle = server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=MANY)
    second = server.publish(tmp_path, "2026-10-28T05:00:00Z", titles=MANY + ("N",))
    descriptor = server.publish_patch(tmp_path, middle, second)
    server.requests.clear()
    assert client.check(force=True)["updated"] is True
    assert server.paths() == ["/v1/manifest.json", "/" + second["snapshot"]["path"]]
    assert "/" + descriptor["path"] not in server.paths()
    assert first != middle
    # A fresh client has no base at all.
    fresh = CatalogClient(str(tmp_path / "fresh"), app_version="9.9.9")
    server.requests.clear()
    assert fresh.check()["updated"] is True
    assert server.paths() == ["/v1/manifest.json", "/" + second["snapshot"]["path"]]


@pytest.mark.parametrize(
    "path",
    [
        "v1/patches/../snapshots/core-{d}.patch.xz",
        "https://other.test/v1/patches/core-{d}.patch.xz",
        "//other.test/v1/patches/core-{d}.patch.xz",
        "v1/patches/core-{d}.patch.xz?x=1",
        "/v1/patches/core-{d}.patch.xz",
        "v1/patches/core-{e}.patch.xz",  # names another digest
    ],
)
def test_malformed_patch_path_is_never_requested(tmp_path, server, path):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    second["core_patches"][0]["path"] = path.format(d=descriptor["sha256"], e="0" * 64)
    server.files["/v1/manifest.json"] = json.dumps(second).encode()
    assert client.check(force=True)["updated"] is True
    assert server.paths() == ["/v1/manifest.json", "/" + second["snapshot"]["path"]]


def test_patch_redirect_to_another_host_is_refused(tmp_path, server):
    other = CatalogServer()
    try:
        client, _, second, descriptor = _installed_pair(tmp_path, server)
        other.files["/" + descriptor["path"]] = server.files["/" + descriptor["path"]]
        server.redirects["/" + descriptor["path"]] = other.base + descriptor["path"]
        assert client.check(force=True)["updated"] is True
        assert other.requests == []
        assert server.paths() == [
            "/v1/manifest.json",
            "/" + descriptor["path"],
            "/" + second["snapshot"]["path"],
        ]
        assert "another host" in _sidecar(client)["last_delivery"]["patch_error"]
    finally:
        other.close()


def test_concurrent_install_wins_over_a_stale_patch(tmp_path, server):
    client, first, second, descriptor = _installed_pair(tmp_path, server)
    # Another check installs a newer catalog while this one downloads.
    newer = server.publish(tmp_path, "2026-10-29T05:00:00Z", titles=("Newest",))
    newer_bytes = lzma.decompress(server.files["/" + newer["snapshot"]["path"]])
    server.files["/v1/manifest.json"] = json.dumps(second).encode()
    real = client._opener

    def opener(url, headers):
        if "/v1/patches/" in url:
            # Installed the way a check does it: a new file renamed over.
            staged = client.catalog_path + ".other"
            with open(staged, "wb") as handle:
                handle.write(newer_bytes)
            os.replace(staged, client.catalog_path)
            with open(client.sidecar_path, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "manifest": newer,
                        "catalog_sha256": hashlib.sha256(newer_bytes).hexdigest(),
                    },
                    handle,
                )
        return real(url, headers)

    client._opener = opener
    result = client.check(force=True)
    assert result == {
        "success": False,
        "error": "Another catalog update finished first",
    }
    # Reopening the base detects the replacement before replay.
    assert "patch_error" not in str(result)
    assert _titles(client) == ["Newest"]
    assert _db_state(client)[1] == newer
    # The stale check started no full download either.
    assert "/" + second["snapshot"]["path"] not in server.paths()
    assert _leftovers(client) == []


def test_space_exhaustion_starts_no_transfer(tmp_path, server, monkeypatch):
    client, _, _, _ = _installed_pair(tmp_path, server)
    before = _db_state(client)
    monkeypatch.setattr(
        catalog_module.shutil,
        "disk_usage",
        lambda path: shutil_usage(total=10**9, used=10**9, free=1024),
    )
    result = client.check(force=True)
    assert result == {
        "success": False,
        "error": "Not enough free disk space to update the catalog",
    }
    assert server.paths() == ["/v1/manifest.json"]
    assert _db_state(client) == before


def test_disk_full_while_writing_falls_back_once(tmp_path, server, monkeypatch):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    before = _db_state(client)
    real_open = open
    failures = {"left": 2}

    def fake_open(path, mode="r", *args, **kwargs):
        handle = real_open(path, mode, *args, **kwargs)
        if (
            "w" in mode
            and os.path.basename(str(path)).startswith(".catalog-")
            and str(path).endswith(".db")
            and failures["left"]
        ):
            failures["left"] -= 1
            handle.close()
            raise OSError(28, "No space left on device")
        return handle

    monkeypatch.setattr("builtins.open", fake_open)
    result = client.check(force=True)
    monkeypatch.undo()
    assert result["success"] is False
    assert "No space left" in result["error"]
    assert len(server.requests) == 3
    assert _db_state(client) == before
    assert _leftovers(client) == []


def test_patch_install_invalidates_the_index_and_old_packages(tmp_path, server):
    from core.catalog_discover import build_index, index_is_current

    client, _, _, _ = _installed_pair(tmp_path, server)
    index = tmp_path / "index.db"
    old_core = client.installed_sha256()
    build_index(client.catalog_path, str(index), catalog_sha256=old_core)
    assert index_is_current(index, old_core)
    os.makedirs(client.packages_dir, exist_ok=True)
    package = catalog_module._package_path(client.data_dir, "gallery", "a" * 64)
    with open(package, "wb") as handle:
        handle.write(b"x" * 10)
    client._write_package_sidecar(
        {
            "installed": {
                "gallery": {
                    "sha256": "a" * 64,
                    "core_sha256": old_core,
                    "uncompressed_size": 10,
                }
            }
        }
    )
    assert catalog_module.active_package_path(client.data_dir, "gallery") == package

    assert client.check(force=True)["updated"] is True

    new_core = client.installed_sha256()
    assert new_core != old_core
    assert not index_is_current(index, new_core)
    # A package bound to the replaced core is never read for the new one.
    assert catalog_module.active_package_path(client.data_dir, "gallery") == ""


def test_overwritten_base_during_a_patch_starts_no_stale_fallback(tmp_path, server):
    """A concurrent in-place write must not start a stale fallback."""
    client, _, second, _ = _installed_pair(tmp_path, server)
    newer = server.publish(tmp_path, "2026-10-29T05:00:00Z", titles=("Newest",))
    newer_bytes = lzma.decompress(server.files["/" + newer["snapshot"]["path"]])
    server.files["/v1/manifest.json"] = json.dumps(second).encode()
    real = client._opener

    def opener(url, headers):
        if "/v1/patches/" in url:
            with open(client.catalog_path, "wb") as handle:
                handle.write(newer_bytes)
            with open(client.sidecar_path, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "manifest": newer,
                        "catalog_sha256": hashlib.sha256(newer_bytes).hexdigest(),
                    },
                    handle,
                )
        return real(url, headers)

    client._opener = opener
    assert client.check(force=True)["success"] is False
    assert "/" + second["snapshot"]["path"] not in server.paths()
    assert _titles(client) == ["Newest"]
    assert _leftovers(client) == []


def test_patch_http_interruption_uses_full_fallback(tmp_path, server):
    from http.client import IncompleteRead

    client, _, second, _ = _installed_pair(tmp_path, server)
    real = client._opener

    def opener(url, headers):
        if "/patches/" in url:
            raise IncompleteRead(b"")
        return real(url, headers)

    client._opener = opener
    assert client.check(force=True)["updated"] is True
    assert server.paths() == ["/v1/manifest.json", "/" + second["snapshot"]["path"]]
    assert _db_state(client)[1] == second
    assert _leftovers(client) == []


def test_windows_retry_rechecks_local_only(tmp_path, server, monkeypatch):
    allowed = {"on": True}
    client, _, _, _ = _installed_pair(
        tmp_path, server, network_allowed=lambda: allowed["on"]
    )
    before = _db_state(client)
    real = os.replace
    monkeypatch.setattr(catalog_module, "_ON_WINDOWS", True)

    def replace(source, target):
        if target == client.catalog_path and allowed["on"]:
            allowed["on"] = False
            raise PermissionError("reader in use")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    assert client.check(force=True) == {"success": True, "skipped": "local_only"}
    assert _db_state(client) == before
    assert _leftovers(client) == []


def test_failed_fallback_keeps_concurrent_install_sidecar(tmp_path, server):
    client, _, _, descriptor = _installed_pair(tmp_path, server)
    _corrupt_patch(server, descriptor)
    real = client._opener
    other = CatalogClient(client.data_dir, app_version="9.9.9")
    winner = {}

    def opener(url, headers):
        if "/snapshots/" in url:
            server.publish(tmp_path, "2026-10-29T05:00:00Z", titles=("Newest",))
            assert other.check(force=True)["updated"]
            winner.update(_sidecar(other))
            raise OSError("interrupted")
        return real(url, headers)

    client._opener = opener
    assert client.check(force=True)["success"] is False
    assert _titles(client) == ["Newest"]
    assert _sidecar(client) == winner
    assert _leftovers(client) == []


def test_disabled_during_base_hash_starts_no_download(tmp_path, server, monkeypatch):
    enabled = {"on": True}
    client, _, _, _ = _installed_pair(tmp_path, server, enabled=lambda: enabled["on"])
    real = catalog_module._handle_sha256

    def disable(handle):
        enabled["on"] = False
        return real(handle)

    monkeypatch.setattr(catalog_module, "_handle_sha256", disable)
    client.check(force=True)
    assert server.paths() == ["/v1/manifest.json"]
    assert _leftovers(client) == []


def test_bad_full_path_rejects_the_entire_patch_target(tmp_path, server):
    client, _, second, _ = _installed_pair(tmp_path, server)
    before = _db_state(client)
    second["snapshot"]["path"] = "../other.sqlite.xz"
    server.files["/v1/manifest.json"] = json.dumps(second).encode()
    assert client.check(force=True)["success"] is False
    assert server.paths() == ["/v1/manifest.json"]
    assert _db_state(client) == before


def test_short_full_fallback_preserves_previous_install(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    before = _db_state(client)
    _corrupt_patch(server, descriptor)
    second["snapshot"]["uncompressed_size"] += 1
    second["core_patches"][0]["target_size"] += 1
    server.files["/v1/manifest.json"] = json.dumps(second).encode()
    result = client.check(force=True)
    assert result["success"] is False and "wrong size" in result["error"]
    assert len(server.requests) == 3
    assert _db_state(client) == before
    assert _leftovers(client) == []


@pytest.mark.parametrize("links", [True, False])
def test_failed_sidecar_commit_rolls_back_core(tmp_path, server, monkeypatch, links):
    client, _, _, _ = _installed_pair(tmp_path, server)
    before = _db_state(client)
    real_replace = os.replace
    callbacks = []
    client.on_installed = lambda: callbacks.append(True)

    def replace(source, target):
        if target == client.sidecar_path:
            raise OSError("cannot save catalog sidecar")
        real_replace(source, target)

    def unsupported(*args):
        raise OSError("no hard links")

    if not links:
        monkeypatch.setattr(os, "link", unsupported)
    monkeypatch.setattr(os, "replace", replace)
    result = client.check(force=True)
    assert result["success"] is False
    assert _db_state(client) == before
    assert callbacks == []
    assert _leftovers(client) == []


@pytest.mark.parametrize("disable_during_wait", [False, True])
def test_cached_catalog_waits_once_and_rechecks_enabled(
    tmp_path, monkeypatch, disable_during_wait
):
    ready = threading.Event()
    enabled = True
    events = []

    def wait(timeout):
        nonlocal enabled
        events.append(("wait", timeout))
        enabled = not disable_during_wait
        return False  # The bounded wait expired without a renderer report.

    client = CatalogClient(
        str(tmp_path),
        app_version="1.3.0",
        startup_ready=ready,
        enabled=lambda: enabled,
        on_installed=lambda: events.append("installed"),
    )
    monkeypatch.setattr(ready, "wait", wait)
    monkeypatch.setattr(client, "installed_sha256", lambda: "cached")
    monkeypatch.setattr(client, "check", lambda **kwargs: events.append("check"))
    client._run_check(False)
    client._run_check(False)
    expected = [("wait", 3.0)]
    if not disable_during_wait:
        expected.append("installed")
    assert events == [*expected, "check", "check"]


@pytest.mark.parametrize(
    "force,once,cached",
    [(True, False, True), (False, True, True), (False, False, False)],
)
def test_manual_or_missing_catalog_does_not_wait(
    tmp_path, monkeypatch, force, once, cached
):
    ready = threading.Event()
    events = []
    client = CatalogClient(
        str(tmp_path),
        app_version="1.3.0",
        startup_ready=ready,
        on_installed=lambda: events.append("installed"),
    )
    monkeypatch.setattr(ready, "wait", lambda **kwargs: events.append("wait"))
    monkeypatch.setattr(client, "installed_sha256", lambda: "cached" if cached else "")
    monkeypatch.setattr(client, "check", lambda **kwargs: events.append("check"))
    client._run_check(force, once)
    assert events == (["installed", "check"] if cached else ["check"])
