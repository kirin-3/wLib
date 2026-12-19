# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import shutil
import tempfile

import pytest

from tests.test_catalog_client import CatalogServer, _client, _leftovers, _titles

# Sidecar key that holds the SHA-256 of the installed catalog.db.
SIDECAR_DB_SHA256 = "catalog_sha256"


@pytest.fixture
def server(monkeypatch):
    instance = CatalogServer()
    monkeypatch.setenv("WLIB_CATALOG_MANIFEST_URL", instance.base + "v1/manifest.json")
    yield instance
    instance.close()


def test_older_valid_catalog_under_the_current_manifest_is_replaced(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("old",))
    client = _client(tmp_path)
    assert client.check() == {"success": True, "updated": True}
    old_copy = tmp_path / "old-catalog.db"
    shutil.copy2(client.catalog_path, old_copy)

    server.publish(tmp_path, "2026-10-28T05:00:00Z", titles=("new",))
    assert client.check(force=True) == {"success": True, "updated": True}
    assert _titles(client) == ["new"]

    # The user restores the older, valid database and keeps catalog.json.
    shutil.copy2(old_copy, client.catalog_path)
    server.requests.clear()

    assert client.check(force=True) == {"success": True, "updated": True}
    assert _titles(client) == ["new"]
    assert len(server.requests) == 2


def test_unchanged_catalog_is_not_downloaded_again(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("A",))
    client = _client(tmp_path)
    client.check()
    server.requests.clear()

    assert client.check(force=True) == {"success": True, "updated": False}
    assert [request["path"] for request in server.requests] == ["/v1/manifest.json"]


def test_sidecar_without_fingerprint_keeps_the_catalog_and_records_it(tmp_path, server):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("A",))
    client = _client(tmp_path)
    client.check()
    with open(client.sidecar_path, encoding="utf-8") as handle:
        data = json.load(handle)
    recorded = data.pop(SIDECAR_DB_SHA256)
    with open(client.sidecar_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    server.requests.clear()

    assert client.check(force=True) == {"success": True, "updated": False}
    assert [request["path"] for request in server.requests] == ["/v1/manifest.json"]
    with open(client.sidecar_path, encoding="utf-8") as handle:
        assert json.load(handle)[SIDECAR_DB_SHA256] == recorded


def test_failed_second_temp_file_closes_and_removes_the_first(
    tmp_path, server, monkeypatch
):
    server.publish(tmp_path, "2026-10-27T05:00:00Z", titles=("A",))
    client = _client(tmp_path)
    real_mkstemp = tempfile.mkstemp
    opened = []

    def mkstemp(*args, **kwargs):
        if kwargs.get("suffix") == ".db":
            raise OSError(28, "No space left on device")
        fd, path = real_mkstemp(*args, **kwargs)
        if kwargs.get("suffix") == ".xz":
            info = os.fstat(fd)
            opened.append((fd, info.st_dev, info.st_ino))
        return fd, path

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)

    result = client.check()

    assert result["success"] is False
    assert _leftovers(client) == []
    assert len(opened) == 1
    fd, dev, ino = opened[0]
    # Another thread can reuse the number, so check that it no longer names the temp file.
    try:
        info = os.fstat(fd)
    except OSError:
        return
    assert (info.st_dev, info.st_ino) != (dev, ino)


# Core patches --------------------------------------------------------------

import hashlib  # noqa: E402
import lzma  # noqa: E402

from core.catalog_format import (  # noqa: E402
    PATCH_OP_END,
    core_patch_copy,
    core_patch_header,
    core_patch_literal,
)
from tests.test_catalog_client import (  # noqa: E402
    _installed_pair,
    _sidecar,
    _target_bytes,
)


def test_patch_installs_exactly_the_full_snapshot(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    assert descriptor["size"] < second["snapshot"]["size"]

    assert client.check(force=True) == {"success": True, "updated": True}

    # Only the manifest and the patch: the full snapshot is not downloaded.
    assert server.paths() == ["/v1/manifest.json", "/" + descriptor["path"]]
    with open(client.catalog_path, "rb") as handle:
        assert handle.read() == _target_bytes(server, second)
    sidecar = _sidecar(client)
    assert sidecar["manifest"] == second
    assert sidecar[SIDECAR_DB_SHA256] == descriptor["target_sha256"]
    assert sidecar["last_delivery"] == {"method": "patch", "patch_error": None}
    assert _leftovers(client) == []
    # The same check again finds the target installed.
    server.requests.clear()
    assert client.check(force=True) == {"success": True, "updated": False}
    assert server.paths() == ["/v1/manifest.json"]


def _assert_full_fallback(client, server, second, reason):
    assert client.check(force=True) == {"success": True, "updated": True}
    with open(client.catalog_path, "rb") as handle:
        assert handle.read() == _target_bytes(server, second)
    delivery = _sidecar(client)["last_delivery"]
    assert delivery["method"] == "full"
    assert reason in delivery["patch_error"]
    assert server.paths()[-1] == "/" + second["snapshot"]["path"]
    assert len(server.requests) <= 3
    assert _leftovers(client) == []


def _hand_patch(server, second, descriptor, body, *, end=True):
    base_sha, target_sha = descriptor["base_sha256"], descriptor["target_sha256"]
    data = core_patch_header(
        descriptor["base_size"], descriptor["target_size"], base_sha, target_sha
    )
    data += body + (PATCH_OP_END if end else b"")
    server.serve_patch(second, lzma.compress(data, format=lzma.FORMAT_XZ))


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (lambda d: core_patch_copy(d["base_size"] - 10, 4096), "outside its bounds"),
        (lambda d: core_patch_copy(2**64 - 100, 200), "outside its bounds"),
        (lambda d: core_patch_copy(0, 0), "outside its bounds"),
        (
            lambda d: core_patch_literal(d["target_size"] + 1) + b"x" * 64,
            "outside its bounds",
        ),
        (lambda d: b"Z", "unknown instruction"),
        (lambda d: core_patch_copy(0, d["target_size"]), "checksum"),
        (lambda d: core_patch_copy(0, 4096), "wrong length"),
    ],
)
def test_bad_patch_instructions_fall_back_to_the_full_snapshot(
    tmp_path, server, body, reason
):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    _hand_patch(server, second, descriptor, body(descriptor))
    _assert_full_fallback(client, server, second, reason)


def test_decompression_past_the_declared_size_falls_back(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    data = server.files["/" + descriptor["path"]]
    # The stream decodes to more than the descriptor allows.
    server.serve_patch(second, data, decoded_size=descriptor["uncompressed_size"] - 1)
    _assert_full_fallback(client, server, second, "larger than declared")


def test_corrupt_patch_transfer_falls_back(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    path = "/" + descriptor["path"]
    data = bytearray(server.files[path])
    data[len(data) // 2] ^= 0xFF
    server.files[path] = bytes(data)
    _assert_full_fallback(client, server, second, "patch failed its checksum")


def test_truncated_patch_transfer_falls_back(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    path = "/" + descriptor["path"]
    server.files[path] = server.files[path][:-5]
    _assert_full_fallback(client, server, second, "patch download was incomplete")


def test_oversized_patch_descriptor_is_skipped_before_any_request(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    for key, value in (
        ("size", 200 * 1024 * 1024 + 1),
        ("uncompressed_size", 2**40),
        ("target_size", 2**40),
        ("base_size", 0),
    ):
        broken = dict(descriptor, **{key: value})
        second["core_patches"] = [broken]
        server.files["/v1/manifest.json"] = json.dumps(second).encode()
        assert client.catalog_path  # same installed base every time
        assert (
            client._usable_patch(  # noqa: SLF001
                second,
                (
                    _sidecar(client)["manifest"]["snapshot"]["sha256"],
                    _sidecar(client)[SIDECAR_DB_SHA256],
                ),
                second["snapshot"]["sha256"],
                second["snapshot"]["size"],
                second["snapshot"]["uncompressed_size"],
            )
            is None
        )
    assert client.check(force=True) == {"success": True, "updated": True}
    assert server.paths() == [
        "/v1/manifest.json",
        "/" + second["snapshot"]["path"],
    ]


def test_patch_that_saves_nothing_is_not_used(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    second["core_patches"][0]["size"] = second["snapshot"]["size"]
    server.files["/v1/manifest.json"] = json.dumps(second).encode()
    assert client.check(force=True) == {"success": True, "updated": True}
    assert "/" + descriptor["path"] not in server.paths()


def test_wrong_installed_base_downloads_no_patch(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    # The file changed behind the sidecar's back (a restore, a bad sector).
    with open(client.catalog_path, "r+b") as handle:
        handle.seek(200)
        byte = handle.read(1)[0]
        handle.seek(200)
        handle.write(bytes([byte ^ 0xFF]))
    _assert_full_fallback(client, server, second, "not the patch base")
    assert "/" + descriptor["path"] not in server.paths()


def test_patch_for_another_target_is_not_used(tmp_path, server):
    client, _, second, descriptor = _installed_pair(tmp_path, server)
    second["core_patches"][0]["target_core_sha256"] = hashlib.sha256(b"x").hexdigest()
    server.files["/v1/manifest.json"] = json.dumps(second).encode()
    assert client.check(force=True) == {"success": True, "updated": True}
    assert server.paths() == ["/v1/manifest.json", "/" + second["snapshot"]["path"]]
