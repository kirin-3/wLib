# SPDX-License-Identifier: GPL-3.0-or-later
"""VNDB work and release evidence in the app (enrich-vndb-metadata): a v1
core and optional packages written by the real builder code, installed by
the catalog client and read by the lookup. Also an older core without the
new columns and packages."""

import json
from datetime import UTC, datetime

import pytest

from catalog_fakes import (
    FakeClock,
    FakeTransport,
    fixture_json,
    json_response,
    make_context,
)
from test_api_catalog import _DirStorage, _client, itch_setup, started

from catalog_server.sources.vndb import TAGS_DUMP_URL, VndbSource

__all__ = ["itch_setup", "started"]

_VNDB_NEW_COLUMNS = (
    "aliases",
    "titles",
    "platforms",
    "length",
    "length_minutes",
    "length_votes",
    "relations",
    "cover_width",
    "cover_height",
    "cover_sexual",
    "cover_violence",
    "cover_votecount",
    "asset_revision",
)


def _vndb_transport():
    import gzip

    from catalog_server.net import Response

    transport = FakeTransport()
    dump = [{"id": 7, "name": "Mystery", "parents": [], "cat": "cont"}]
    transport.route(
        TAGS_DUMP_URL, Response(200, gzip.compress(json.dumps(dump).encode()), {})
    )
    vns = fixture_json("vndb_vn_enriched.json")
    for item in vns["results"]:
        item["tags"] = [
            {"id": "g7", "name": "Mystery", "rating": 2.5, "spoiler": 0, "lie": False}
        ]
    transport.route("/kana/vn", json_response(vns))

    def release(request):
        body = json.loads(request.body)
        if body["filters"][0] == "vn":
            return json_response(fixture_json("vndb_release_evidence.json"))
        return json_response({"results": [], "more": False})

    transport.route("/kana/release", release)
    return transport


def _vndb_catalog(tmp_path, server_dir, stamp, *, new_data=True):
    """Publish a v1 core from a real VNDB sweep, with its gallery and release
    packages. Without `new_data` the core is what an older builder wrote:
    none of the new columns and no packages."""
    from catalog_server.groups import rebuild_groups
    from catalog_server.packages import build_packages
    from catalog_server.publish import publish
    from catalog_server.runner import run_source
    from catalog_server.snapshot import build_snapshot

    folder = tmp_path / f"build-{stamp.replace(':', '')}"
    folder.mkdir()
    # The builder reads the pages an hour before the build.
    built = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    clock = FakeClock(built.timestamp() - 3600)
    ctx, _ = make_context(folder, _vndb_transport(), clock)
    result = run_source(VndbSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    catalog, state = ctx.catalog, ctx.state
    _ = catalog.replace_tag_map(
        [
            ("vndb", "*", "", "drop", ""),
            ("vndb", "g7", "Mystery", "keep", "Mystery"),
        ]
    )
    rebuild_groups(catalog)
    if not new_data:
        for column in _VNDB_NEW_COLUMNS:
            catalog.conn.execute(f"ALTER TABLE vndb_vns DROP COLUMN {column}")
        catalog.conn.commit()
    snapshot = build_snapshot(catalog, str(folder / "out"), stamp)
    packages = build_packages(catalog, state, str(folder / "pkg")) if new_data else []
    manifest = publish(
        _DirStorage(server_dir), snapshot, {"vndb": {"count": 2}}, packages=packages
    )
    catalog.close()
    state.close()
    return manifest, packages


@pytest.fixture
def vndb_setup(itch_setup):
    from core import database

    game_id = database.add_game("Ever17", "")
    database.replace_game_links(game_id, "user", [{"url": "https://vndb.org/v17"}])
    return {**itch_setup, "vndb_game": game_id}


def _observe(*identities):
    from core import game_lookup, source_choices

    source_choices.forget_policy()
    return game_lookup.catalog_listing_observations(list(identities))


def test_both_packages_are_built_from_one_sweep(vndb_setup, tmp_path):
    _manifest, packages = _vndb_catalog(
        tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z"
    )
    kinds = {package.kind: package for package in packages}
    assert set(kinds) == {"gallery", "releases"}
    # Two VNs have release evidence; r202 is shared by both.
    assert (kinds["releases"].rows, kinds["releases"].assets) == (2, 3)
    assert kinds["releases"].references == 4


def test_work_observations_from_the_core_carry_attribution(vndb_setup, tmp_path):
    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    assert _client(vndb_setup, False).check()["updated"] is True
    observed = _observe(("vndb", "v17"))[("vndb", "v17")]
    assert observed["attribution"] == "VNDB (vndb.org), Open Database License"
    assert observed["aliases"] == ["E17", "Ever 17"]
    assert [title["lang"] for title in observed["titles"]] == ["ja", "en", "zh-Hans"]
    assert observed["titles"][0]["main"] is True
    # Known platforms get wLib names; VNDB's own codes stay as given.
    assert observed["platforms"] == ["windows"]
    assert observed["platform_codes"] == ["win", "ps2", "psp"]
    assert observed["length"] == {"category": 4, "minutes": 2190, "votes": 312}
    assert observed["relations"][0] == {
        "vn_id": "v18",
        "relation": "seq",
        "official": True,
    }
    assert observed["cover"] == {"content": "safe", "width": 256, "height": 363}
    # Core only: no release or screenshot evidence.
    assert not {"releases", "screenshot_content", "edition"} & set(observed)
    # A cover without votes is unclassified, never safe.
    unvoted = _observe(("vndb", "v18"))[("vndb", "v18")]
    assert unvoted["cover"] == {"content": "unclassified", "width": 256, "height": 360}


def test_optional_packages_add_releases_and_screenshot_classes(vndb_setup, tmp_path):
    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    client = _client(vndb_setup, True)
    assert client.check(force=True)["optional"]["installed"] == ["gallery", "releases"]
    observed = _observe(("vndb", "v17"))[("vndb", "v17")]
    assert observed["screenshot_content"] == {
        "safe": 1,
        "explicit": 1,
        "unclassified": 2,
    }
    assert [release["release_id"] for release in observed["releases"]] == [
        "r201",
        "r200",
        "r202",
    ]
    trial = observed["releases"][0]
    assert trial["rtype"] == "trial" and trial["minage"] == 0
    assert trial["compatible"] is False
    assert observed["releases_observed_at"].startswith("20")


def test_different_engines_are_alternatives_without_a_selection(vndb_setup, tmp_path):
    # Spec scenario "Different engines".
    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    assert _client(vndb_setup, True).check(force=True)["success"] is True
    observed = _observe(("vndb", "v17"))[("vndb", "v17")]
    assert observed["release_conflicts"] == {
        "engine": [
            {"value": "KiriKiri", "release_ids": ["r200"]},
            {"value": "Unity", "release_ids": ["r201"]},
        ]
    }
    assert "edition" not in observed and "engine" not in observed


def test_a_linked_store_listing_selects_the_compatible_release(vndb_setup, tmp_path):
    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    assert _client(vndb_setup, True).check(force=True)["success"] is True
    observed = _observe(("vndb", "v17"), ("dlsite", "RJ01000017"))[("vndb", "v17")]
    assert observed["edition"] == {"release_ids": ["r200"], "engine": "KiriKiri"}
    # The conflict is still shown for comparison.
    assert "engine" in observed["release_conflicts"]


def test_a_partial_machine_patch_stays_scoped_to_its_release(vndb_setup, tmp_path):
    # Spec scenario "Partial fan patch".
    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    assert _client(vndb_setup, True).check(force=True)["success"] is True
    found = _observe(("vndb", "v17"), ("vndb", "v18"))
    patch = next(
        release
        for release in found[("vndb", "v17")]["releases"]
        if release["release_id"] == "r202"
    )
    assert patch["languages"] == [{"lang": "en", "main": True, "mtl": True}]
    assert (patch["patch"], patch["official"], patch["rtype"]) == (
        True,
        False,
        "partial",
    )
    # Nothing about the patch reaches the work's own values.
    assert "languages" not in found[("vndb", "v17")]
    complete = next(
        release
        for release in found[("vndb", "v17")]["releases"]
        if release["release_id"] == "r200"
    )
    assert complete["languages"] == [{"lang": "ja", "main": True, "mtl": False}]
    assert complete["publishers"] == ["Cyberfront"]
    assert complete["developers"] == ["KID"]
    assert complete["image_types"] == ["pkgfront"]
    # The shared release keeps its own type for each work.
    shared = found[("vndb", "v18")]["releases"]
    assert [(r["release_id"], r["rtype"]) for r in shared] == [("r202", "partial")]


def test_an_older_core_keeps_its_values_and_tags(vndb_setup, tmp_path):
    from core import game_lookup

    _vndb_catalog(
        tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z", new_data=False
    )
    assert _client(vndb_setup, True).check()["updated"] is True
    old_values = game_lookup.source_catalog_values("vndb", ["v17"])["v17"]
    # The older core has none of the new columns: no VNDB observations.
    assert ("vndb", "v17") not in _observe(("vndb", "v17"))

    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T11:00:00Z")
    assert _client(vndb_setup, True).check(force=True)["updated"] is True
    new_values = game_lookup.source_catalog_values("vndb", ["v17"])["v17"]
    # Same title, developer, cover, rating and tags as before.
    for key in ("values_at", "observed_at"):
        old_values.pop(key, None)
        new_values.pop(key, None)
    assert new_values == old_values
    assert new_values["tags"] == ["mystery"]
    assert ("vndb", "v17") in _observe(("vndb", "v17"))


def test_optional_data_off_drops_packages_and_keeps_the_core(vndb_setup, tmp_path):
    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    assert _client(vndb_setup, True).check(force=True)["success"] is True
    assert "releases" in _observe(("vndb", "v17"))[("vndb", "v17")]
    _client(vndb_setup, False)  # the setting is off
    observed = _observe(("vndb", "v17"))[("vndb", "v17")]
    assert "releases" not in observed and "screenshot_content" not in observed
    assert observed["aliases"] == ["E17", "Ever 17"]


# --- Integration under the existing v1 format (task 4.2) ---------------------


def test_the_v1_format_holds_with_and_without_the_new_data(vndb_setup, tmp_path):
    from core.catalog_format import MANIFEST_KEY, SCHEMA_VERSION

    old, _ = _vndb_catalog(
        tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z", new_data=False
    )
    assert old["schema_version"] == SCHEMA_VERSION == 1
    assert old["snapshot"]["path"].startswith("v1/snapshots/")
    assert not old.get("packages")
    new, _ = _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T11:00:00Z")
    assert new["schema_version"] == 1
    assert MANIFEST_KEY == "v1/manifest.json"
    descriptors = {item["kind"]: item for item in new["packages"]}
    assert set(descriptors) == {"gallery", "releases"}
    for item in descriptors.values():
        assert item["format"] == 1
        assert item["path"].startswith("v1/packages/")
        assert item["core_sha256"] == new["snapshot"]["sha256"]
    # Only the local folder was asked; nothing went to the production host.
    assert all(url.startswith("https://cdn.test/") for url in vndb_setup["requests"])


def test_an_app_without_the_release_kind_skips_it(vndb_setup, tmp_path, monkeypatch):
    """An app released before this change knows only `gallery`: it installs
    the core and the gallery and ignores the release descriptor."""
    import core.catalog as catalog_module

    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    monkeypatch.setattr(catalog_module, "PACKAGE_KINDS", frozenset({"gallery"}))
    result = _client(vndb_setup, True).check(force=True)
    assert result["success"] is True and result["updated"] is True
    assert result["optional"] == {"success": True, "installed": ["gallery"]}
    assert not any("/releases-" in url for url in vndb_setup["requests"])
    observed = _observe(("vndb", "v17"))[("vndb", "v17")]
    assert "releases" not in observed and observed["screenshot_content"]


def test_a_bad_release_package_keeps_the_core_and_recovers(vndb_setup, tmp_path):
    import os

    manifest, _ = _vndb_catalog(
        tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z"
    )
    releases = next(item for item in manifest["packages"] if item["kind"] == "releases")
    path = os.path.join(vndb_setup["server_dir"], *releases["path"].split("/"))
    with open(path, "r+b") as handle:
        handle.seek(40)
        handle.write(b"\0" * 64)
    result = _client(vndb_setup, True).check(force=True)
    # The core and the gallery install; the damaged package is refused.
    assert result["success"] is True and result["updated"] is True
    assert result["optional"]["success"] is False
    assert result["optional"]["installed"] == ["gallery"]
    observed = _observe(("vndb", "v17"))[("vndb", "v17")]
    assert "releases" not in observed and observed["aliases"] == ["E17", "Ever 17"]

    # The builder uploads the package again once the bad copy is gone.
    os.remove(path)
    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T11:00:00Z")
    result = _client(vndb_setup, True).check(force=True)
    assert result["optional"] == {"success": True, "installed": ["releases"]}
    assert "releases" in _observe(("vndb", "v17"))[("vndb", "v17")]


def test_an_interrupted_pass_publishes_the_same_release_package(tmp_path):
    from catalog_server.packages import build_packages
    from catalog_server.runner import run_source

    folder = tmp_path / "build"
    folder.mkdir()
    ctx, clock = make_context(folder, _vndb_transport())
    assert run_source(VndbSource(), ctx).sweep_completed
    first = {
        p.kind: p.sha256
        for p in build_packages(ctx.catalog, ctx.state, str(folder / "a"))
    }

    # A new pass stops after its first evidence page with a different release.
    clock.now += 7 * 86400
    ctx.state.put("vndb", "sweep_cursor", ["evidence", None])
    page = {
        "results": [
            {"id": "r999", "title": "New", "vns": [{"id": "v17", "rtype": "complete"}]}
        ],
        "more": True,
    }
    transport = FakeTransport()
    calls = {"n": 0}

    def release(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return json_response(page)
        from catalog_server.net import Response

        return Response(503, b"", {})

    transport.route("/kana/release", release)
    ctx.pacer._transport = transport
    assert run_source(VndbSource(), ctx).status == "error"
    assert ctx.state.staged_vndb_release_count() == 1
    second = {
        p.kind: p.sha256
        for p in build_packages(ctx.catalog, ctx.state, str(folder / "b"))
    }
    # The published generation did not change: same release package bytes.
    assert second["releases"] == first["releases"]


def test_comparing_another_store_listing_does_not_select_it(vndb_setup, tmp_path):
    from core import database
    from core.api import Api

    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    assert _client(vndb_setup, True).check(force=True)["success"]
    game_id = vndb_setup["vndb_game"]
    database.replace_game_links(
        game_id,
        "user",
        [
            {"url": "https://vndb.org/v17"},
            {"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000018.html"},
            {"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000017.html"},
        ],
        replace_all=True,
    )
    api = Api()

    def observed():
        groups = api.get_game_source_listings(game_id)["providers"]
        return next(g for g in groups if g["site"] == "vndb")["listings"][0][
            "observations"
        ]

    assert api.set_game_source_listing(game_id, "dlsite", "RJ01000018")["success"]
    assert "edition" not in observed()
    assert api.set_game_source_listing(game_id, "dlsite", "RJ01000017")["success"]
    assert observed()["edition"]["release_ids"] == ["r200"]


def test_shared_artwork_keeps_each_works_release_pointer(
    vndb_setup, tmp_path, monkeypatch
):
    from core.game_lookup import store_gallery
    from core.catalog_format import GALLERY_ROLE_SCREENSHOT

    original = fixture_json

    def fixture(name):
        data = original(name)
        if name == "vndb_vn_enriched.json":
            works = {row["id"]: row for row in data["results"]}
            first = works["v17"]["screenshots"][0]
            works["v18"]["screenshots"] = [{**first, "release": {"id": "r202"}}]
        if name == "vndb_release_evidence.json":
            shared = next(row for row in data["results"] if row["id"] == "r202")
            shared["images"] = [
                {"type": "dig", "vn": "v17", "url": "https://t.vndb.org/pf/1.jpg"}
            ]
        return data

    monkeypatch.setattr(__name__ + ".fixture_json", fixture)
    _vndb_catalog(tmp_path, vndb_setup["server_dir"], "2026-12-19T05:00:00Z")
    assert _client(vndb_setup, True).check(force=True)["success"]
    shots = store_gallery("vndb", ["v17", "v18"], (GALLERY_ROLE_SCREENSHOT,))
    assert shots["v17"][0]["url"] == shots["v18"][0]["url"]
    assert shots["v17"][0]["release_id"] == "r200"
    assert shots["v18"][0]["release_id"] == "r202"
    found = _observe(("vndb", "v17"), ("vndb", "v18"))
    assert "image_types" not in found[("vndb", "v18")]["releases"][0]
    assert next(
        r for r in found[("vndb", "v17")]["releases"] if r["release_id"] == "r202"
    )["image_types"] == ["dig"]
