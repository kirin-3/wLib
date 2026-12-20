# SPDX-License-Identifier: GPL-3.0-or-later
"""Community metadata end to end (enrich-community-provider-metadata).

The builder publishes an isolated v1 catalog (a folder, never production)
with F95, LC, Ryuugames and qualified Anime-Sharing evidence and the itch.io
gallery package; the app installs it through `CatalogClient` and reads it
with the same lookups the bridge uses. A legacy core without the new columns
and tables reads too, and a damaged snapshot leaves the installed one in use.
"""

import json
import os
import shutil
import sqlite3
import urllib.request
from pathlib import Path

import pytest

from catalog_server.groups import rebuild_groups
from catalog_server.packages import build_packages
from catalog_server.publish import publish
from catalog_server.snapshot import build_snapshot
from catalog_server.sources.animesharing import (
    PreviewQualification,
    parse_list_page,
    preview_hosts,
    preview_rows,
)
from catalog_server.store import (
    F95_LABEL_COLUMNS,
    LC_LABEL_COLUMNS,
    open_stores,
)
from core import catalog_format, database, game_lookup, source_choices
from core.catalog import CatalogClient
from core.catalog_format import MANIFEST_KEY, SCHEMA_VERSION
from test_api_catalog import _Body, _DirStorage

FIXTURES = Path(__file__).parent / "fixtures"
STAMP = "2026-12-18T05:00:00Z"
PREVIEW = "https://imgs.anime-sharing.com/_preview/b/plain/https%3A%2F%2Fimages.anime-sharing.com%2Fc.jpg"
THUMB = "https://imgs.anime-sharing.com/_thumbnail/a/plain/https%3A%2F%2Fimages.anime-sharing.com%2Fc.jpg"
HOSTS = ("anime-sharing.com",)


def _qualification() -> PreviewQualification:
    from datetime import date

    return PreviewQualification(
        first_check=date(2026, 12, 10),
        repeat_check=date(2027, 1, 12),
        sample_size=40,
        stable=True,
        cover_role=True,
        rights_reviewed=True,
        hosts=HOSTS,
    )


def _list_page() -> str:
    return (
        '<div class="structItemContainer-group js-threadList">'
        + '<div class="structItem structItem--thread js-threadListItem-2133123">'
        + f'<img src="{THUMB}" /><img src="{PREVIEW}" /><img src="{PREVIEW}" />'
        + '<div class="structItem-title"><a href="/threads/x.2133123/" '
        + 'data-tp-primary="on">[261125][カネトバ] AI幻想郷 [v1.4 JP/CN] [RJ01776345]</a>'
        + "</div></div>"
    )


def _staged_gallery() -> dict[str, object]:
    staged = json.loads((FIXTURES / "itch" / "staged_gallery.json").read_text())
    return next(game for game in staged["games"] if game["game_id"] == "alpha/first")


def _build(tmp_path: Path, bucket: str, stamp: str, *, legacy: bool = False) -> dict:
    """Publish one v1 core (and its gallery package) to the `bucket` folder."""
    folder = tmp_path / f"build-{stamp.replace(':', '')}"
    catalog, state = open_stores(str(folder))
    gallery = _staged_gallery()
    catalog.upsert(
        "itch_games",
        "id",
        [
            {
                "id": "alpha/first",
                "title": "First",
                "developers": ["Alpha"],
                "url": "https://alpha.itch.io/first",
                "asset_revision": gallery["revision"],
            }
        ],
        stamp,
    )
    state.put_itch_gallery(
        "alpha/first", str(gallery["revision"]), list(gallery["screenshots"]), stamp
    )
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [
            {
                "thread_id": tid,
                "title": f"F{tid}",
                "ts": 10,
                "url": f"https://f95zone.to/threads/{tid}/",
            }
            for tid in (1, 2)
        ],
        stamp,
    )
    catalog.upsert_f95_details(
        1,
        10,
        stamp,
        {
            "status": "ok",
            "overview": "Text",
            "platforms": ["windows"],
            "released_at": "2025-08-07",
            "thread_updated_at": "2026-11-17",
            "censored": "no",
        },
    )
    # Thread 2 states nothing optional: a placeholder in the app.
    catalog.upsert_f95_details(2, 10, stamp, {"status": "ok", "overview": "Other"})
    catalog.upsert(
        "ryuu_posts",
        "post_id",
        [
            {
                "post_id": 42,
                "title": "Post",
                "raw_title": "Post",
                "url": "https://www.ryuugames.com/post/",
                "cover_url": None,
                "original_language": "Japanese",
                "released_at": "2023-07-16",
            }
        ],
        stamp,
    )
    catalog.conn.execute(
        "UPDATE ryuu_posts SET featured_cover_url = ? WHERE post_id = 42",
        ("https://www.ryuugames.com/wp-content/uploads/featured.jpg",),
    )
    threads = parse_list_page(_list_page())
    from catalog_server.sources.animesharing import thread_rows

    rows = thread_rows(threads)
    catalog.upsert("animesharing_threads", "thread_id", rows, stamp)
    hosts = preview_hosts(_qualification())
    assert hosts == HOSTS
    _ = catalog.replace_listing_previews(
        "animesharing",
        [str(row["thread_id"]) for row in rows],
        preview_rows(threads, [row["thread_id"] for row in rows], hosts),
        stamp,
    )
    catalog.conn.commit()
    if legacy:
        # A core from before this change: no optional columns, no previews table.
        for table, columns in (
            ("f95_thread_details", F95_LABEL_COLUMNS),
            ("lc_thread_details", LC_LABEL_COLUMNS),
        ):
            for column in columns:
                catalog.conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        for column in (
            "aliases",
            "release_text",
            "released_at",
            "original_language",
            "official_languages",
            "translation",
            "getchu_ids",
            "featured_media",
            "featured_checked",
            "featured_cover_url",
            "featured_checked_at",
        ):
            catalog.conn.execute(f"ALTER TABLE ryuu_posts DROP COLUMN {column}")
        for column in ("version", "title_languages"):
            catalog.conn.execute(
                f"ALTER TABLE animesharing_threads DROP COLUMN {column}"
            )
        catalog.conn.execute("DROP TABLE listing_previews")
        catalog.conn.commit()
    rebuild_groups(catalog)
    snapshot = build_snapshot(catalog, str(folder / "out"), stamp)
    packages = build_packages(catalog, state, str(folder / "pkg"))
    manifest = publish(
        _DirStorage(bucket), snapshot, {"itch": {"count": 1}}, packages=packages
    )
    catalog.close()
    state.close()
    return manifest


@pytest.fixture
def setup(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(database, "DB_PATH", str(data / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(data))
    monkeypatch.setenv("WLIB_CATALOG_MANIFEST_URL", "https://cdn.test/v1/manifest.json")
    database.init_db()
    database.update_setting("onboarding", "done")
    database.update_setting("catalog_optional_data", "true")
    # The approved host exists only in this test.
    monkeypatch.setattr(
        "catalog_server.sources.animesharing.PREVIEW_QUALIFICATION", _qualification()
    )
    monkeypatch.setitem(catalog_format.PREVIEW_HOSTS, "animesharing", HOSTS)
    monkeypatch.setattr(
        "catalog_server.sources.animesharing.PREVIEW_HOSTS",
        catalog_format.PREVIEW_HOSTS,
    )
    bucket = str(tmp_path / "bucket")
    requests: list[str] = []

    def opener(url, headers):
        requests.append(url)
        assert url.startswith("https://cdn.test/v1/"), url
        key = url.removeprefix("https://cdn.test/")
        with open(os.path.join(bucket, *key.split("/")), "rb") as handle:
            return _Body(handle.read())

    def no_network(*args, **kwargs):
        raise AssertionError("a lookup tried the network")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    client = CatalogClient(
        str(data), app_version="test", opener=opener, optional_enabled=lambda: True
    )
    source_choices.forget_policy()
    yield {"tmp": tmp_path, "bucket": bucket, "client": client, "requests": requests}
    source_choices.forget_policy()


def _identities():
    return [
        ("f95", "1"),
        ("f95", "2"),
        ("ryuugames", "42"),
        ("animesharing", "2133123"),
    ]


def test_the_combined_catalog_reads_offline_with_placeholders(setup):
    manifest = _build(setup["tmp"], setup["bucket"], STAMP)
    assert manifest["schema_version"] == SCHEMA_VERSION == 1
    assert manifest["snapshot"]["path"].startswith("v1/snapshots/")
    result = setup["client"].check(force=True)
    assert result["success"] and result["updated"]
    assert result["optional"]["installed"] == ["gallery"]
    # Only the manifest, the core and the package were downloaded.
    assert all(url.startswith("https://cdn.test/v1/") for url in setup["requests"])
    requests_before = list(setup["requests"])

    assert game_lookup.itch_gallery("alpha/first") == list(
        _staged_gallery()["screenshots"]
    )
    found = game_lookup.catalog_listing_observations(_identities())
    assert found[("f95", "1")]["release_date"] == "2025-08-07"
    assert found[("f95", "1")]["censored"] == "no"
    assert ("f95", "2") not in found
    assert found[("ryuugames", "42")]["original_language"] == "Japanese"
    shared = found[("animesharing", "2133123")]
    assert shared["version"] == "1.4"
    assert shared["title_languages"] == ["Japanese", "Chinese"]
    assert shared["preview_url"] == PREVIEW
    # No entitlement, update or download inference anywhere.
    for observed in found.values():
        assert set(observed) <= set(game_lookup.OBSERVATION_KEYS)
    values = game_lookup.source_catalog_values("ryuugames", ["42"])["42"]
    assert values["cover_image_path"].endswith("/featured.jpg")
    assert "version" not in game_lookup.source_catalog_values(
        "animesharing", ["2133123"]
    ).get("2133123", {})
    # Lookups sent nothing.
    assert setup["requests"] == requests_before


def test_local_only_hides_previews_and_sends_nothing(setup):
    _build(setup["tmp"], setup["bucket"], STAMP)
    assert setup["client"].check(force=True)["updated"]
    database.update_setting("local_only", "true")
    source_choices.forget_policy()
    before = list(setup["requests"])
    assert setup["client"].check(force=True) == {
        "success": True,
        "skipped": "local_only",
    }
    found = game_lookup.catalog_listing_observations(_identities())
    assert "preview_url" not in found[("animesharing", "2133123")]
    assert found[("f95", "1")]["platforms"] == ["windows"]
    assert setup["requests"] == before


def test_a_legacy_core_reads_without_the_new_data(setup):
    _build(setup["tmp"], setup["bucket"], STAMP, legacy=True)
    assert setup["client"].check(force=True)["updated"]
    assert game_lookup.catalog_listing_observations(_identities()) == {}
    # Older fields and the gallery still work.
    assert game_lookup.source_catalog_values("f95", ["1"])["1"]["overview"] == "Text"
    assert game_lookup.itch_gallery("alpha/first")
    post = game_lookup.source_catalog_values("ryuugames", ["42"])["42"]
    assert post["title"] == "Post" and "cover_image_path" not in post


def test_a_damaged_newer_core_keeps_the_installed_one(setup):
    _build(setup["tmp"], setup["bucket"], STAMP)
    client = setup["client"]
    assert client.check(force=True)["updated"]
    installed = client.installed_sha256()
    manifest = _build(setup["tmp"], setup["bucket"], "2026-12-19T05:00:00Z")
    path = os.path.join(setup["bucket"], *manifest["snapshot"]["path"].split("/"))
    with open(path, "r+b") as handle:
        handle.seek(100)
        handle.write(b"broken")
    result = client.check(force=True)
    assert result["success"] is False
    assert client.installed_sha256() == installed
    found = game_lookup.catalog_listing_observations(_identities())
    assert found[("animesharing", "2133123")]["version"] == "1.4"
    # The bucket kept the v1 layout throughout.
    assert os.path.isfile(os.path.join(setup["bucket"], *MANIFEST_KEY.split("/")))


def test_the_snapshot_holds_no_preview_without_a_qualification(tmp_path):
    folder = tmp_path / "plain"
    catalog, state = open_stores(str(folder))
    threads = parse_list_page(_list_page())
    from catalog_server.sources.animesharing import thread_rows

    catalog.upsert("animesharing_threads", "thread_id", thread_rows(threads), STAMP)
    assert preview_rows(threads, [2133123], preview_hosts(None)) == []
    # Simulate a row left behind when a previous qualification was withdrawn.
    catalog.replace_listing_previews(
        "animesharing",
        ["2133123"],
        [{"id": "2133123", "variant": "preview", "url": PREVIEW}],
        STAMP,
    )
    snapshot = build_snapshot(catalog, str(folder / "out"), STAMP)
    catalog.close()
    state.close()
    import lzma

    raw = tmp_path / "snapshot.sqlite"
    with lzma.open(snapshot.path) as source, open(raw, "wb") as target:
        shutil.copyfileobj(source, target)
    assert b"imgs.anime-sharing.com" not in raw.read_bytes()
    conn = sqlite3.connect(raw)
    try:
        assert conn.execute("SELECT COUNT(*) FROM listing_previews").fetchone() == (0,)
        dump = "\n".join(conn.iterdump())
        assert "imgs.anime-sharing.com" not in dump
    finally:
        conn.close()
