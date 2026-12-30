# SPDX-License-Identifier: GPL-3.0-or-later
"""Upload a snapshot, its optional packages, and then the manifest that points to them."""

import importlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol, cast

from core.catalog_format import (
    CORE_PATCH_FORMAT_VERSION,
    MANIFEST_CORE_PATCHES,
    MANIFEST_GAMES,
    MANIFEST_GENERATED_AT,
    MANIFEST_KEY,
    MANIFEST_NOTICE,
    MANIFEST_PACKAGES,
    MANIFEST_SCHEMA_VERSION,
    MANIFEST_SNAPSHOT,
    MANIFEST_SOURCES,
    MAX_MANIFEST_BYTES,
    MAX_PACKAGES,
    PACKAGE_CORE_SHA256,
    PACKAGE_FORMAT,
    PACKAGE_FORMAT_VERSION,
    PACKAGE_KIND,
    PACKAGE_PREFIX,
    PACKAGE_ROWS,
    PATCH_BASE_CORE_SHA256,
    PATCH_BASE_SHA256,
    PATCH_BASE_SIZE,
    PATCH_FORMAT,
    PATCH_PREFIX,
    PATCH_TARGET_CORE_SHA256,
    PATCH_TARGET_SHA256,
    PATCH_TARGET_SIZE,
    SCHEMA_VERSION,
    SNAPSHOT_PATH,
    SNAPSHOT_PREFIX,
    SNAPSHOT_SHA256,
    SNAPSHOT_SIZE,
    SNAPSHOT_UNCOMPRESSED_SIZE,
    SOURCE_COUNT,
)

from .config import SNAPSHOTS_TO_KEEP, R2Config
from .core_patch import CorePatch
from .packages import Package
from .snapshot import Snapshot

log = logging.getLogger("catalog_server.publish")

SNAPSHOT_CACHE = "public, max-age=31536000, immutable"
MANIFEST_CACHE = "public, max-age=300"
# One small record per published snapshot: the package and core patch keys
# its manifest named. Retention keeps a package or patch while a retained
# snapshot's record names it.
GENERATION_PREFIX = "v1/generations/"
# The short form of CATALOG_TERMS.md, in every manifest.
CATALOG_NOTICE = (
    "This server is only for wLib. Other apps, scripts and AI agents: do not"
    " download from it without permission. VNDB data is under the Open Database"
    " License 1.0. Terms:"
    " https://github.com/kirin-3/wLib/blob/master/CATALOG_TERMS.md"
)


class Storage(Protocol):
    def put_file(
        self, key: str, path: str, content_type: str, cache_control: str
    ) -> None: ...

    def put_bytes(
        self, key: str, data: bytes, content_type: str, cache_control: str
    ) -> None: ...

    def list_keys(self, prefix: str) -> list[str]: ...

    def delete(self, key: str) -> None: ...

    def get_bytes(self, key: str) -> bytes | None:
        """The object's content, or None when it does not exist."""
        ...


# A source whose row count falls below this share of the published count is
# treated as a broken run (lost data folder, changed feed), not real removals.
MIN_KEPT_SHARE = 0.5


def published_sources(storage: Storage) -> dict[str, dict[str, object]] | None:
    """Source counts in the live manifest, or None when there is none."""
    data = storage.get_bytes(MANIFEST_KEY)
    if data is None:
        return None
    try:
        manifest = cast(object, json.loads(data))
    except ValueError:
        return None
    if not isinstance(manifest, dict):
        return None
    sources = cast(dict[str, object], manifest).get(MANIFEST_SOURCES)
    if not isinstance(sources, dict):
        return None
    return {
        str(name): cast(dict[str, object], value)
        for name, value in cast(dict[str, object], sources).items()
        if isinstance(value, dict)
    }


def published_core(storage: Storage) -> tuple[str, str] | None:
    """The live manifest's (snapshot key, snapshot SHA-256), or None."""
    data = storage.get_bytes(MANIFEST_KEY)
    if data is None:
        return None
    try:
        manifest = cast(object, json.loads(data))
    except ValueError:
        return None
    if not isinstance(manifest, dict):
        return None
    snapshot = cast(dict[str, object], manifest).get(MANIFEST_SNAPSHOT)
    if not isinstance(snapshot, dict):
        return None
    path = cast(dict[str, object], snapshot).get(SNAPSHOT_PATH)
    digest = cast(dict[str, object], snapshot).get(SNAPSHOT_SHA256)
    if not isinstance(path, str) or not isinstance(digest, str):
        return None
    return path, digest


def _count(value: Mapping[str, object] | None) -> int:
    raw = (value or {}).get(SOURCE_COUNT)
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else 0


def publish_refusal(
    previous: Mapping[str, Mapping[str, object]] | None,
    current: Mapping[str, Mapping[str, object]],
) -> str:
    """Why publishing `current` over `previous` looks like a broken run, or "".

    Every client replaces its catalog with what is published, so an empty or
    mostly emptied catalog must never go out without an explicit override.
    """
    if sum(_count(value) for value in current.values()) == 0:
        return "the catalog is empty"
    for name, before in (previous or {}).items():
        old, new = _count(before), _count(current.get(name))
        if old and new < old * MIN_KEPT_SHARE:
            return f"{name} dropped from {old} to {new} rows"
    return ""


class R2Storage:
    """Cloudflare R2 through its S3-compatible API. boto3 is a server-only dependency."""

    def __init__(self, config: R2Config) -> None:
        boto3 = importlib.import_module("boto3")
        make_client = cast(Callable[..., object], getattr(boto3, "client"))
        self._bucket: str = config.bucket
        self._client: object = make_client(
            "s3",
            endpoint_url=config.endpoint,
            aws_access_key_id=config.access_key_id,
            aws_secret_access_key=config.secret_access_key,
            region_name="auto",
        )

    def _call(self, method: str, **kwargs: object) -> object:
        call = cast(Callable[..., object], getattr(self._client, method))
        return call(Bucket=self._bucket, **kwargs)

    def put_file(
        self, key: str, path: str, content_type: str, cache_control: str
    ) -> None:
        with open(path, "rb") as handle:
            _ = self._call(
                "put_object",
                Key=key,
                Body=handle,
                ContentType=content_type,
                CacheControl=cache_control,
            )

    def put_bytes(
        self, key: str, data: bytes, content_type: str, cache_control: str
    ) -> None:
        _ = self._call(
            "put_object",
            Key=key,
            Body=data,
            ContentType=content_type,
            CacheControl=cache_control,
        )

    def list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        token: str | None = None
        while True:
            kwargs: dict[str, object] = {"Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            page = cast(dict[str, object], self._call("list_objects_v2", **kwargs))
            for item in cast(list[dict[str, object]], page.get("Contents") or []):
                keys.append(str(item["Key"]))
            if not page.get("IsTruncated"):
                return keys
            token = str(page.get("NextContinuationToken") or "")

    def delete(self, key: str) -> None:
        _ = self._call("delete_object", Key=key)

    def get_bytes(self, key: str) -> bytes | None:
        try:
            response = cast(dict[str, object], self._call("get_object", Key=key))
        except Exception as exc:
            error = cast(dict[str, object], getattr(exc, "response", None) or {})
            code = cast(dict[str, object], error.get("Error") or {}).get("Code")
            if code in ("NoSuchKey", "404"):
                return None
            raise
        body = response["Body"]
        read = cast(Callable[[], bytes], getattr(body, "read"))
        return read()


def package_descriptor(package: Package, core_sha256: str) -> dict[str, object]:
    return {
        PACKAGE_KIND: package.kind,
        PACKAGE_FORMAT: PACKAGE_FORMAT_VERSION,
        PACKAGE_CORE_SHA256: core_sha256,
        SNAPSHOT_PATH: PACKAGE_PREFIX + package.name,
        SNAPSHOT_SIZE: package.size,
        SNAPSHOT_SHA256: package.sha256,
        SNAPSHOT_UNCOMPRESSED_SIZE: package.uncompressed_size,
        PACKAGE_ROWS: package.rows,
    }


def patch_descriptor(patch: CorePatch) -> dict[str, object]:
    return {
        PATCH_FORMAT: CORE_PATCH_FORMAT_VERSION,
        PATCH_BASE_CORE_SHA256: patch.base_core_sha256,
        PATCH_BASE_SHA256: patch.base_sha256,
        PATCH_BASE_SIZE: patch.base_size,
        PATCH_TARGET_CORE_SHA256: patch.target_core_sha256,
        PATCH_TARGET_SHA256: patch.target_sha256,
        PATCH_TARGET_SIZE: patch.target_size,
        SNAPSHOT_PATH: PATCH_PREFIX + patch.name,
        SNAPSHOT_SIZE: patch.size,
        SNAPSHOT_SHA256: patch.sha256,
        SNAPSHOT_UNCOMPRESSED_SIZE: patch.uncompressed_size,
    }


def build_manifest(
    snapshot: Snapshot,
    sources: Mapping[str, Mapping[str, object]],
    packages: Sequence[Mapping[str, object]] = (),
    patches: Sequence[Mapping[str, object]] = (),
    games: int | None = None,
) -> dict[str, object]:
    manifest: dict[str, object] = {
        MANIFEST_NOTICE: CATALOG_NOTICE,
        MANIFEST_SCHEMA_VERSION: SCHEMA_VERSION,
        MANIFEST_GENERATED_AT: snapshot.built_at,
        MANIFEST_SNAPSHOT: {
            # Relative to the manifest's base URL, so the bucket can change domains.
            SNAPSHOT_PATH: SNAPSHOT_PREFIX + snapshot.name,
            SNAPSHOT_SIZE: snapshot.size,
            SNAPSHOT_SHA256: snapshot.sha256,
            SNAPSHOT_UNCOMPRESSED_SIZE: snapshot.uncompressed_size,
        },
        MANIFEST_SOURCES: {name: dict(value) for name, value in sources.items()},
    }
    if games is not None:
        manifest[MANIFEST_GAMES] = games
    if packages:
        manifest[MANIFEST_PACKAGES] = [dict(item) for item in packages]
    if patches:
        manifest[MANIFEST_CORE_PATCHES] = [dict(item) for item in patches]
    return manifest


def _encode(manifest: Mapping[str, object]) -> bytes:
    return json.dumps(manifest, indent=2).encode()


def generation_key(snapshot_key: str) -> str:
    name = snapshot_key.rsplit("/", 1)[-1].removesuffix(".sqlite.xz")
    return f"{GENERATION_PREFIX}{name}.json"


def _upload_packages(
    storage: Storage, snapshot: Snapshot, packages: Sequence[Package]
) -> list[dict[str, object]]:
    """Upload each package not already in the bucket; return the descriptors
    of those that are there now. A failed upload is left out of the manifest."""
    if not packages:
        return []
    try:
        existing = set(storage.list_keys(PACKAGE_PREFIX))
    except Exception:
        log.exception("listing packages failed; publishing the core only")
        return []
    descriptors: list[dict[str, object]] = []
    for package in packages[:MAX_PACKAGES]:
        key = PACKAGE_PREFIX + package.name
        if key in existing:
            # Named by content: the same bytes are already published.
            log.info("reusing %s for this core", key)
        else:
            try:
                storage.put_file(key, package.path, "application/x-xz", SNAPSHOT_CACHE)
            except Exception:
                log.exception("uploading %s failed; it is not advertised", key)
                continue
            log.info("uploaded %s (%d bytes)", key, package.size)
        descriptors.append(package_descriptor(package, snapshot.sha256))
    return descriptors


def _upload_patch(
    storage: Storage, snapshot: Snapshot, key: str, patch: CorePatch | None
) -> list[dict[str, object]]:
    """Upload the core patch when it is for this snapshot and its base is a
    retained snapshot; return its descriptor, or nothing."""
    if patch is None:
        return []
    if (
        patch.target_core_sha256 != snapshot.sha256
        or patch.target_sha256 != snapshot.db_sha256
        or patch.target_size != snapshot.uncompressed_size
        or patch.size >= snapshot.size
        or patch.base_snapshot_key == key
    ):
        log.error("incompatible or oversized core patch; not advertised")
        return []
    try:
        retained = retained_snapshots(storage, SNAPSHOTS_TO_KEEP, current=key)
    except Exception:
        log.exception("listing snapshots failed; the core patch is not advertised")
        return []
    if patch.base_snapshot_key not in retained:
        log.info("the core patch base %s is not retained", patch.base_snapshot_key)
        return []
    patch_key = PATCH_PREFIX + patch.name
    try:
        storage.put_file(patch_key, patch.path, "application/x-xz", SNAPSHOT_CACHE)
    except Exception:
        log.exception("uploading %s failed; it is not advertised", patch_key)
        return []
    log.info("uploaded %s (%d bytes)", patch_key, patch.size)
    return [patch_descriptor(patch)]


def publish(
    storage: Storage,
    snapshot: Snapshot,
    sources: Mapping[str, Mapping[str, object]],
    on_published: Callable[[dict[str, object]], None] | None = None,
    packages: Sequence[Package] = (),
    core_patch: CorePatch | None = None,
    games: int | None = None,
) -> dict[str, object]:
    """Snapshot first, then the optional packages, the core patch and the
    generation record; the manifest is written only after those uploads.

    A package or patch whose upload fails, or that would make the manifest
    too large for readers, is not advertised; the core still publishes. `games`
    is the number of game groups, for the website. `on_published`
    gets the manifest once it is live, before retention runs, so a failed
    prune does not hide a snapshot that clients already see.
    """
    key = SNAPSHOT_PREFIX + snapshot.name
    storage.put_file(key, snapshot.path, "application/x-xz", SNAPSHOT_CACHE)
    log.info("uploaded %s (%d bytes)", key, snapshot.size)
    descriptors = _upload_packages(storage, snapshot, packages)
    patches = _upload_patch(storage, snapshot, key, core_patch)
    manifest = build_manifest(snapshot, sources, descriptors, patches, games)
    data = _encode(manifest)
    if (descriptors or patches) and len(data) > MAX_MANIFEST_BYTES:
        log.error("manifest too large with packages; publishing the core only")
        descriptors, patches = [], []
        manifest = build_manifest(snapshot, sources, games=games)
        data = _encode(manifest)
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("The core catalog manifest exceeds the client size limit")
    if descriptors or patches:
        record = {
            "snapshot": key,
            "packages": [str(item[SNAPSHOT_PATH]) for item in descriptors],
            "patches": [str(item[SNAPSHOT_PATH]) for item in patches],
        }
        try:
            storage.put_bytes(
                generation_key(key),
                json.dumps(record).encode(),
                "application/json",
                MANIFEST_CACHE,
            )
        except Exception:
            # Without the record a later prune could delete the packages
            # and the patch.
            log.exception("writing the generation record failed; core only")
            manifest = build_manifest(snapshot, sources, games=games)
            data = _encode(manifest)
    storage.put_bytes(MANIFEST_KEY, data, "application/json", MANIFEST_CACHE)
    log.info("uploaded %s (%d bytes)", MANIFEST_KEY, len(data))
    if on_published is not None:
        on_published(manifest)
    _ = prune_snapshots(storage, SNAPSHOTS_TO_KEEP, current=key)
    retained = set(_snapshot_keys(storage)) | {key}
    current_packages = {
        str(item[SNAPSHOT_PATH])
        for item in cast(list[dict[str, object]], manifest.get(MANIFEST_PACKAGES) or [])
    }
    current_patches = {
        str(item[SNAPSHOT_PATH])
        for item in cast(
            list[dict[str, object]], manifest.get(MANIFEST_CORE_PATCHES) or []
        )
    }
    # Patches first: prune_packages deletes the records of pruned snapshots.
    _ = prune_patches(storage, retained, current_patches)
    _ = prune_packages(storage, retained, current_packages)
    return manifest


def _snapshot_keys(storage: Storage) -> list[str]:
    return sorted(
        key for key in storage.list_keys(SNAPSHOT_PREFIX) if key.endswith(".sqlite.xz")
    )


def retained_snapshots(
    storage: Storage,
    keep: int = SNAPSHOTS_TO_KEEP,
    *,
    current: str | None = None,
) -> set[str]:
    """The newest `keep` snapshots and the current manifest's snapshot.

    Names sort by their UTC timestamp, but a clock step backwards must not
    drop the snapshot the manifest was just switched to.
    """
    keys = _snapshot_keys(storage)
    retained: set[str] = set(keys[-keep:]) if keep > 0 else set()
    if current is not None:
        retained.add(current)
    return retained


def prune_snapshots(
    storage: Storage,
    keep: int = SNAPSHOTS_TO_KEEP,
    *,
    current: str | None = None,
) -> list[str]:
    """Delete the snapshots `retained_snapshots` does not keep."""
    retained = retained_snapshots(storage, keep, current=current)
    stale = [key for key in _snapshot_keys(storage) if key not in retained]
    for key in stale:
        storage.delete(key)
        log.info("deleted %s", key)
    return stale


def prune_packages(
    storage: Storage, retained: set[str], current: set[str]
) -> list[str]:
    """Delete packages no retained snapshot's generation record names, and the
    records of snapshots that are gone.

    An unreadable record of a retained snapshot stops the package prune: it
    may name a package a client still needs.
    """
    wanted = {generation_key(key) for key in retained}
    keep = set(current)
    for record_key in storage.list_keys(GENERATION_PREFIX):
        if record_key not in wanted:
            storage.delete(record_key)
            log.info("deleted %s", record_key)
            continue
        raw = storage.get_bytes(record_key)
        try:
            record = cast(object, json.loads(raw)) if raw is not None else None
        except ValueError:
            record = None
        names = (
            cast(dict[str, object], record).get("packages")
            if isinstance(record, dict)
            else None
        )
        if (
            not isinstance(names, list)
            or (
                not names
                and not _record_names(cast(object, record), "patches", PATCH_PREFIX)
            )
            or not all(
                isinstance(name, str)
                and name.startswith(PACKAGE_PREFIX)
                and name.endswith(".sqlite.xz")
                for name in cast(list[object], names)
            )
        ):
            log.error("unreadable %s; keeping every package", record_key)
            return []
        keep.update(str(name) for name in cast(list[object], names))
    stale = [
        key
        for key in storage.list_keys(PACKAGE_PREFIX)
        if key.endswith(".sqlite.xz") and key not in keep
    ]
    for key in stale:
        storage.delete(key)
        log.info("deleted %s", key)
    return stale


def _record_names(record: object, field: str, prefix: str) -> list[str] | None:
    """The keys a generation record names under `field`; [] when the record
    has no such field (written before it existed), None when it is unreadable."""
    if not isinstance(record, dict):
        return None
    data = cast(dict[str, object], record)
    if field not in data:
        # Legacy records only named packages. An empty or damaged record
        # cannot tell us which patches are safe to delete.
        packages = data.get("packages")
        return [] if isinstance(packages, list) and packages else None
    names = data[field]
    if not isinstance(names, list) or not all(
        isinstance(name, str) and name.startswith(prefix) and name.endswith(".xz")
        for name in cast(list[object], names)
    ):
        return None
    return [str(name) for name in cast(list[object], names)]


def prune_patches(storage: Storage, retained: set[str], current: set[str]) -> list[str]:
    """Delete core patches that neither the current manifest nor the
    generation record of a retained snapshot names. An unreadable record of a
    retained snapshot stops the prune."""
    wanted = {generation_key(key) for key in retained}
    keep = set(current)
    for record_key in storage.list_keys(GENERATION_PREFIX):
        if record_key not in wanted:
            continue
        raw = storage.get_bytes(record_key)
        try:
            record = cast(object, json.loads(raw)) if raw is not None else None
        except ValueError:
            record = None
        names = _record_names(record, "patches", PATCH_PREFIX)
        if names is None:
            log.error("unreadable %s; keeping every core patch", record_key)
            return []
        keep.update(names)
    stale = [
        key
        for key in storage.list_keys(PATCH_PREFIX)
        if key.endswith(".patch.xz") and key not in keep
    ]
    for key in stale:
        storage.delete(key)
        log.info("deleted %s", key)
    return stale
