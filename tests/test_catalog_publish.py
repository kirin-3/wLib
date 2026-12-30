# SPDX-License-Identifier: GPL-3.0-or-later
import json
import logging
from pathlib import Path

import pytest

from catalog_server.config import R2Config, r2_config_from_env
from catalog_server.publish import publish
from catalog_server.snapshot import build_snapshot
from catalog_server.store import CatalogStore


class MemoryStorage:
    def __init__(self, fail_on=None):
        self.objects = {}
        self.order = []
        self.fail_on = fail_on

    def _put(self, key, data, content_type, cache_control):
        if self.fail_on and key.startswith(self.fail_on):
            raise ConnectionError("upload interrupted")
        self.objects[key] = {"data": data, "type": content_type, "cache": cache_control}
        self.order.append(key)

    def put_file(self, key, path, content_type, cache_control):
        with open(path, "rb") as handle:
            self._put(key, handle.read(), content_type, cache_control)

    def put_bytes(self, key, data, content_type, cache_control):
        self._put(key, data, content_type, cache_control)

    def list_keys(self, prefix):
        return [key for key in self.objects if key.startswith(prefix)]

    def delete(self, key):
        del self.objects[key]

    def get_bytes(self, key):
        item = self.objects.get(key)
        return None if item is None else item["data"]


def _snapshot(tmp_path, stamp="2026-10-27T05:12:09Z"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    return build_snapshot(catalog, str(tmp_path / "out"), stamp)


SOURCES = {"f95": {"count": 1, "updated_at": "2026-10-27T05:00:00Z"}}


def test_snapshot_then_manifest_with_relative_path(tmp_path):
    storage = MemoryStorage()
    snapshot = _snapshot(tmp_path)
    manifest = publish(storage, snapshot, SOURCES)
    assert storage.order == [
        "v1/snapshots/catalog-20261027T051209Z.sqlite.xz",
        "v1/manifest.json",
    ]
    assert (
        storage.objects[storage.order[0]]["cache"]
        == "public, max-age=31536000, immutable"
    )
    assert storage.objects["v1/manifest.json"]["cache"] == "public, max-age=300"
    stored = json.loads(storage.objects["v1/manifest.json"]["data"])
    assert stored == manifest
    assert stored["schema_version"] == 1
    assert stored["generated_at"] == "2026-10-27T05:12:09Z"
    assert (
        stored["snapshot"]["path"] == "v1/snapshots/catalog-20261027T051209Z.sqlite.xz"
    )
    assert not stored["snapshot"]["path"].startswith(("/", "http"))
    assert stored["snapshot"]["sha256"] == snapshot.sha256
    assert stored["snapshot"]["size"] == snapshot.size
    assert stored["sources"] == SOURCES


def test_manifest_states_the_number_of_games(tmp_path, monkeypatch):
    import catalog_server.publish as publish_module

    storage = MemoryStorage()
    assert "games" not in publish(storage, _snapshot(tmp_path / "a"), SOURCES)
    assert publish(storage, _snapshot(tmp_path / "b"), SOURCES, games=7)["games"] == 7
    # Also when the packages are dropped because the manifest got too large.
    snapshot = _snapshot(tmp_path / "c")
    core = publish_module.build_manifest(snapshot, SOURCES, games=7)
    limit = len(publish_module._encode(core))
    monkeypatch.setattr(publish_module, "MAX_MANIFEST_BYTES", limit)
    manifest = publish(
        storage,
        snapshot,
        SOURCES,
        packages=[_package(tmp_path)],
        games=7,
    )
    assert "packages" not in manifest and manifest["games"] == 7


def test_failed_snapshot_upload_leaves_the_manifest_alone(tmp_path):
    storage = MemoryStorage(fail_on="v1/snapshots/")
    storage.objects["v1/manifest.json"] = {"data": b"previous", "type": "", "cache": ""}
    with pytest.raises(ConnectionError):
        publish(storage, _snapshot(tmp_path), SOURCES)
    assert storage.objects["v1/manifest.json"]["data"] == b"previous"


def test_retention_keeps_the_eight_newest(tmp_path):
    storage = MemoryStorage()
    stamps = [f"2026-10-2{day}T05:00:00Z" for day in range(1, 10)]
    for index, stamp in enumerate(stamps):
        publish(storage, _snapshot(tmp_path / str(index), stamp), SOURCES)
    kept = sorted(storage.list_keys("v1/snapshots/"))
    assert len(kept) == 8
    assert "v1/snapshots/catalog-20261021T050000Z.sqlite.xz" not in kept
    assert "v1/snapshots/catalog-20261022T050000Z.sqlite.xz" in kept
    current = json.loads(storage.objects["v1/manifest.json"]["data"])["snapshot"][
        "path"
    ]
    assert current == kept[-1]


def test_current_snapshot_survives_a_backwards_clock(tmp_path):
    storage = MemoryStorage()
    for stamp in (
        "2026-10-24T05:00:00Z",
        "2026-10-25T05:00:00Z",
        "2026-10-26T05:00:00Z",
        "2026-10-27T05:00:00Z",
    ):
        publish(storage, _snapshot(tmp_path / stamp.replace(":", ""), stamp), SOURCES)
    manifest = publish(
        storage,
        _snapshot(tmp_path / "older", "2026-10-20T05:00:00Z"),
        SOURCES,
    )
    current = manifest["snapshot"]["path"]
    assert current in storage.objects
    assert len(storage.list_keys("v1/snapshots/")) == 5


def test_logs_name_keys_and_sizes_but_no_credentials(tmp_path, caplog, monkeypatch):
    monkeypatch.setenv("R2_ACCOUNT_ID", "acct123")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "AKIDSECRETVALUE")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "SUPERSECRETKEY")
    config = r2_config_from_env()
    assert isinstance(config, R2Config) and config.bucket == "wlib-db"
    with caplog.at_level(logging.DEBUG):
        publish(MemoryStorage(), _snapshot(tmp_path), SOURCES)
    text = caplog.text
    assert "v1/manifest.json" in text and "bytes" in text
    for secret in ("AKIDSECRETVALUE", "SUPERSECRETKEY"):
        assert secret not in text


def test_publish_refusal_rules():
    from catalog_server.publish import publish_refusal

    def counts(**values):
        return {name: {"count": value} for name, value in values.items()}

    assert publish_refusal(None, counts(f95=0, dlsite=0)) == "the catalog is empty"
    assert publish_refusal(None, counts(f95=10)) == ""
    assert (
        publish_refusal(counts(f95=1000, dlsite=50), counts(f95=600, dlsite=50)) == ""
    )
    assert (
        publish_refusal(counts(f95=28000, dlsite=50), counts(f95=8100, dlsite=50))
        == "f95 dropped from 28000 to 8100 rows"
    )
    # A source that was never published can't drop.
    assert publish_refusal(counts(f95=100), counts(f95=100, dlsite=0)) == ""


def _package(tmp_path, urls=("https://img.itch.zone/a.png",)):
    from catalog_server.packages import GalleryListing, build_gallery_package

    package = build_gallery_package(
        [GalleryListing("itch", "studio/game", "2026-12-01T00:00:00Z", tuple(urls))],
        str(tmp_path / "packages"),
    )
    assert package is not None
    return package


def test_packages_upload_before_the_manifest(tmp_path):
    storage = MemoryStorage()
    snapshot = _snapshot(tmp_path)
    package = _package(tmp_path)
    manifest = publish(storage, snapshot, SOURCES, packages=[package])
    package_key = f"v1/packages/{package.name}"
    assert storage.order == [
        "v1/snapshots/catalog-20261027T051209Z.sqlite.xz",
        package_key,
        "v1/generations/catalog-20261027T051209Z.json",
        "v1/manifest.json",
    ]
    assert (
        storage.objects[package_key]["cache"] == "public, max-age=31536000, immutable"
    )
    assert manifest["packages"] == [
        {
            "kind": "gallery",
            "format": 1,
            "core_sha256": snapshot.sha256,
            "path": package_key,
            "size": package.size,
            "sha256": package.sha256,
            "uncompressed_size": package.uncompressed_size,
            "rows": 1,
        }
    ]
    # The manifest carries descriptors only: no staging state or references.
    text = storage.objects["v1/manifest.json"]["data"].decode()
    assert "img.itch.zone" not in text and "itch_gallery" not in text
    assert len(text) < 64 * 1024


def test_failed_package_upload_still_publishes_the_core(tmp_path, caplog):
    storage = MemoryStorage(fail_on="v1/packages/")
    snapshot = _snapshot(tmp_path)
    with caplog.at_level(logging.ERROR):
        manifest = publish(storage, snapshot, SOURCES, packages=[_package(tmp_path)])
    assert "packages" not in manifest
    assert storage.order == [
        "v1/snapshots/catalog-20261027T051209Z.sqlite.xz",
        "v1/manifest.json",
    ]
    assert json.loads(storage.objects["v1/manifest.json"]["data"]) == manifest


def test_failed_generation_record_advertises_no_package(tmp_path):
    storage = MemoryStorage(fail_on="v1/generations/")
    snapshot = _snapshot(tmp_path)
    manifest = publish(storage, snapshot, SOURCES, packages=[_package(tmp_path)])
    assert "packages" not in manifest
    # The unadvertised upload is not protected and goes at the prune.
    assert not storage.list_keys("v1/packages/")


def test_manifest_says_who_may_use_the_server(tmp_path):
    storage = MemoryStorage()
    _ = publish(storage, _snapshot(tmp_path), SOURCES)
    # The raw object: a person or an AI agent reads this, not the app.
    notice = json.loads(storage.objects["v1/manifest.json"]["data"])["notice"]
    assert "only for wLib" in notice
    assert "Open Database License" in notice
    terms = notice.rsplit("/", 1)[1]
    assert (Path(__file__).parents[1] / terms).is_file()


def test_oversized_manifest_drops_packages(tmp_path, monkeypatch):
    import catalog_server.publish as publish_module

    storage = MemoryStorage()
    snapshot = _snapshot(tmp_path)
    limit = len(
        publish_module._encode(publish_module.build_manifest(snapshot, SOURCES))
    )
    monkeypatch.setattr(publish_module, "MAX_MANIFEST_BYTES", limit)
    manifest = publish(storage, snapshot, SOURCES, packages=[_package(tmp_path)])
    assert "packages" not in manifest


def test_identical_package_is_reused_for_a_new_core(tmp_path):
    storage = MemoryStorage()
    package = _package(tmp_path)
    first = publish(
        storage,
        _snapshot(tmp_path / "a", "2026-10-27T05:00:00Z"),
        SOURCES,
        packages=[package],
    )
    storage.order.clear()
    second_snapshot = _snapshot(tmp_path / "b", "2026-10-28T05:00:00Z")
    second = publish(storage, second_snapshot, SOURCES, packages=[package])
    # No second upload; the new manifest declares the same bytes for its core.
    assert f"v1/packages/{package.name}" not in storage.order
    assert second["packages"][0]["sha256"] == first["packages"][0]["sha256"]
    assert second["packages"][0]["core_sha256"] == second_snapshot.sha256


def test_package_retention_follows_retained_snapshots(tmp_path, monkeypatch):
    import catalog_server.publish as publish_module

    monkeypatch.setattr(publish_module, "SNAPSHOTS_TO_KEEP", 2)
    storage = MemoryStorage()
    names = []
    for day in (1, 2, 3):
        package = _package(tmp_path / f"p{day}", [f"https://img.itch.zone/{day}.png"])
        names.append(f"v1/packages/{package.name}")
        stamp = f"2026-10-0{day}T05:00:00Z"
        _ = publish(
            storage,
            _snapshot(tmp_path / f"s{day}", stamp),
            SOURCES,
            packages=[package],
        )
    # Day 1's snapshot left retention, so did its package and record.
    assert sorted(storage.list_keys("v1/packages/")) == sorted(names[1:])
    assert sorted(storage.list_keys("v1/generations/")) == [
        "v1/generations/catalog-20261002T050000Z.json",
        "v1/generations/catalog-20261003T050000Z.json",
    ]
    # A core-only publish keeps the packages earlier retained snapshots need.
    _ = publish(storage, _snapshot(tmp_path / "s4", "2026-10-04T05:00:00Z"), SOURCES)
    assert storage.list_keys("v1/packages/") == [names[2]]


def test_unreadable_generation_record_keeps_every_package(tmp_path):
    storage = MemoryStorage()
    package = _package(tmp_path)
    _ = publish(
        storage,
        _snapshot(tmp_path / "a", "2026-10-01T05:00:00Z"),
        SOURCES,
        packages=[package],
    )
    storage.objects["v1/generations/catalog-20261001T050000Z.json"]["data"] = b"{"
    storage.objects["v1/packages/gallery-" + "0" * 64 + ".sqlite.xz"] = {"data": b""}
    _ = publish(storage, _snapshot(tmp_path / "b", "2026-10-02T05:00:00Z"), SOURCES)
    assert len(storage.list_keys("v1/packages/")) == 2


def test_baseline_reader_accepts_a_manifest_with_packages(tmp_path, monkeypatch):
    """The released reader ignores unknown keys: a manifest with packages
    installs the core exactly as before."""
    from core.catalog import CatalogClient

    storage = MemoryStorage()
    snapshot = _snapshot(tmp_path)
    _ = publish(storage, snapshot, SOURCES, packages=[_package(tmp_path)], games=7)

    class _Body:
        def __init__(self, data):
            self.data, self.at = data, 0

        def read(self, amt=None):
            end = len(self.data) if amt is None else self.at + amt
            chunk, self.at = self.data[self.at : end], min(end, len(self.data))
            return chunk

        def close(self):
            pass

    requested = []

    def opener(url, headers):
        requested.append(url)
        return _Body(storage.objects[url.split("/", 3)[3]]["data"])

    monkeypatch.setenv("WLIB_CATALOG_MANIFEST_URL", "https://cdn.test/v1/manifest.json")
    client = CatalogClient(str(tmp_path / "app"), app_version="test", opener=opener)
    assert client.check()["updated"] is True
    # Optional data is off by default: only the manifest and the core.
    assert requested == [
        "https://cdn.test/v1/manifest.json",
        "https://cdn.test/v1/snapshots/catalog-20261027T051209Z.sqlite.xz",
    ]


def test_oversized_core_manifest_preserves_previous_generation(tmp_path, monkeypatch):
    import catalog_server.publish as publish_module

    storage = MemoryStorage()
    publish(storage, _snapshot(tmp_path / "old"), SOURCES)
    before = storage.get_bytes("v1/manifest.json")
    monkeypatch.setattr(publish_module, "MAX_MANIFEST_BYTES", 100)
    with pytest.raises(ValueError, match="size limit"):
        publish(storage, _snapshot(tmp_path / "new", "2026-10-28T05:00:00Z"), SOURCES)
    assert storage.get_bytes("v1/manifest.json") == before


# Core patches ------------------------------------------------------------


def _raw_snapshot(tmp_path, stamp, titles=("A",)):
    tmp_path.mkdir(parents=True, exist_ok=True)
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": i, "title": t, "url": "u"} for i, t in enumerate(titles)],
        stamp,
    )
    snapshot = build_snapshot(catalog, str(tmp_path / "out"), stamp, keep_raw=True)
    catalog.close()
    return snapshot


def _published_pair(tmp_path, storage):
    """Publish A, keep it as the base, build B and a patch from A to B."""
    from catalog_server.core_patch import build_core_patch, keep_base, load_base
    from catalog_server.publish import published_core

    first = _raw_snapshot(tmp_path / "a", "2026-10-27T05:00:00Z", ("A", "B"))
    publish(storage, first, SOURCES)
    work = str(tmp_path / "work")
    keep_base(
        work,
        first.raw_path,
        "v1/snapshots/" + first.name,
        first.sha256,
        first.db_sha256,
    )
    second = _raw_snapshot(tmp_path / "b", "2026-10-28T05:00:00Z", ("A", "C"))
    patch = build_core_patch(
        load_base(work),
        published_core(storage),
        target_path=second.raw_path,
        target_core_sha256=second.sha256,
        target_sha256=second.db_sha256,
        full_size=10**9,
        out_dir=str(tmp_path / "patches"),
    )
    assert patch is not None
    return first, second, patch


def test_core_patch_uploads_before_the_manifest(tmp_path):
    storage = MemoryStorage()
    first, second, patch = _published_pair(tmp_path, storage)
    storage.order.clear()
    manifest = publish(storage, second, SOURCES, core_patch=patch)
    patch_key = f"v1/patches/{patch.name}"
    assert storage.order == [
        "v1/snapshots/catalog-20261028T050000Z.sqlite.xz",
        patch_key,
        "v1/generations/catalog-20261028T050000Z.json",
        "v1/manifest.json",
    ]
    assert storage.objects[patch_key]["cache"] == "public, max-age=31536000, immutable"
    assert manifest["core_patches"] == [
        {
            "format": 1,
            "base_core_sha256": first.sha256,
            "base_sha256": first.db_sha256,
            "base_size": first.uncompressed_size,
            "target_core_sha256": second.sha256,
            "target_sha256": second.db_sha256,
            "target_size": second.uncompressed_size,
            "path": patch_key,
            "size": patch.size,
            "sha256": patch.sha256,
            "uncompressed_size": patch.uncompressed_size,
        }
    ]
    # The full snapshot stays advertised for every client.
    assert manifest["snapshot"]["path"] == "v1/snapshots/" + second.name
    record = json.loads(
        storage.objects["v1/generations/catalog-20261028T050000Z.json"]["data"]
    )
    assert record == {
        "snapshot": "v1/snapshots/" + second.name,
        "packages": [],
        "patches": [patch_key],
    }


def test_failed_patch_upload_publishes_the_full_snapshot(tmp_path, caplog):
    storage = MemoryStorage()
    _, second, patch = _published_pair(tmp_path, storage)
    storage.fail_on = "v1/patches/"
    with caplog.at_level(logging.ERROR):
        manifest = publish(storage, second, SOURCES, core_patch=patch)
    assert "core_patches" not in manifest
    assert "v1/snapshots/" + second.name in storage.objects
    assert json.loads(storage.objects["v1/manifest.json"]["data"]) == manifest
    assert not storage.list_keys("v1/patches/")


def test_failed_generation_record_advertises_no_patch(tmp_path):
    storage = MemoryStorage()
    _, second, patch = _published_pair(tmp_path, storage)
    storage.fail_on = "v1/generations/"
    manifest = publish(storage, second, SOURCES, core_patch=patch)
    assert "core_patches" not in manifest
    # The unadvertised upload is not protected and goes at the prune.
    assert not storage.list_keys("v1/patches/")


def test_patch_for_an_expired_base_is_not_advertised(tmp_path):
    storage = MemoryStorage()
    first, second, patch = _published_pair(tmp_path, storage)
    storage.delete("v1/snapshots/" + first.name)
    manifest = publish(storage, second, SOURCES, core_patch=patch)
    assert "core_patches" not in manifest
    assert not storage.list_keys("v1/patches/")


def test_patch_for_another_snapshot_is_not_advertised(tmp_path):
    storage = MemoryStorage()
    _, _, patch = _published_pair(tmp_path, storage)
    other = _raw_snapshot(tmp_path / "c", "2026-10-29T05:00:00Z", ("Z",))
    manifest = publish(storage, other, SOURCES, core_patch=patch)
    assert "core_patches" not in manifest


def test_patch_retention_follows_retained_snapshots(tmp_path, monkeypatch):
    import catalog_server.publish as publish_module

    monkeypatch.setattr(publish_module, "SNAPSHOTS_TO_KEEP", 2)
    storage = MemoryStorage()
    _, second, patch = _published_pair(tmp_path, storage)
    _ = publish(storage, second, SOURCES, core_patch=patch)
    patch_key = f"v1/patches/{patch.name}"
    # A full-only publish keeps the patch the retained day-2 record names.
    _ = publish(storage, _raw_snapshot(tmp_path / "d", "2026-10-29T05:00:00Z"), SOURCES)
    assert storage.list_keys("v1/patches/") == [patch_key]
    # Day 2 leaves retention: its record and patch go.
    _ = publish(storage, _raw_snapshot(tmp_path / "e", "2026-10-30T05:00:00Z"), SOURCES)
    assert storage.list_keys("v1/patches/") == []
    assert storage.list_keys("v1/generations/") == []


@pytest.mark.parametrize("damaged", [b"{", b"{}", b'{"patches":null}'])
def test_unreadable_generation_record_keeps_every_patch(tmp_path, damaged):
    storage = MemoryStorage()
    _, second, patch = _published_pair(tmp_path, storage)
    _ = publish(storage, second, SOURCES, core_patch=patch)
    storage.objects["v1/generations/catalog-20261028T050000Z.json"]["data"] = damaged
    storage.objects["v1/patches/core-" + "0" * 64 + ".patch.xz"] = {"data": b""}
    _ = publish(storage, _raw_snapshot(tmp_path / "d", "2026-10-29T05:00:00Z"), SOURCES)
    assert len(storage.list_keys("v1/patches/")) == 2


def test_record_with_patches_only_keeps_packages_prunable(tmp_path):
    """A record that names patches but no packages is readable, so the
    package prune still runs."""
    storage = MemoryStorage()
    _, second, patch = _published_pair(tmp_path, storage)
    _ = publish(storage, second, SOURCES, core_patch=patch)
    storage.objects["v1/packages/gallery-" + "0" * 64 + ".sqlite.xz"] = {"data": b""}
    _ = publish(storage, _raw_snapshot(tmp_path / "d", "2026-10-29T05:00:00Z"), SOURCES)
    assert storage.list_keys("v1/packages/") == []


def test_reader_without_a_base_installs_the_full_snapshot(tmp_path, monkeypatch):
    """A client with no installed core (or one that ignores `core_patches`)
    downloads only the manifest and the full snapshot."""
    from core.catalog import CatalogClient

    storage = MemoryStorage()
    _, second, patch = _published_pair(tmp_path, storage)
    _ = publish(storage, second, SOURCES, core_patch=patch)

    class _Body:
        def __init__(self, data):
            self.data, self.at = data, 0

        def read(self, amt=None):
            end = len(self.data) if amt is None else self.at + amt
            chunk, self.at = self.data[self.at : end], min(end, len(self.data))
            return chunk

        def close(self):
            pass

    requested = []

    def opener(url, headers):
        requested.append(url)
        return _Body(storage.objects[url.split("/", 3)[3]]["data"])

    monkeypatch.setenv("WLIB_CATALOG_MANIFEST_URL", "https://cdn.test/v1/manifest.json")
    client = CatalogClient(str(tmp_path / "app"), app_version="test", opener=opener)
    assert client.check()["updated"] is True
    assert requested == [
        "https://cdn.test/v1/manifest.json",
        "https://cdn.test/v1/snapshots/" + second.name,
    ]


def test_reject_patch_with_wrong_raw_target_or_no_savings(tmp_path):
    from dataclasses import replace

    storage = MemoryStorage()
    _, second, patch = _published_pair(tmp_path, storage)
    for invalid in (
        replace(patch, target_sha256="0" * 64),
        replace(patch, size=second.size),
    ):
        manifest = publish(storage, second, SOURCES, core_patch=invalid)
        assert "core_patches" not in manifest
        assert not storage.list_keys("v1/patches/")
