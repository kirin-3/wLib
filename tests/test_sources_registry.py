# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import sqlite3

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import database, game_lookup
from core.catalog_format import META_BUILT_AT
from core.sources import (
    PROVIDER_ORDER,
    Capability,
    SourceRef,
    all_providers,
    choose,
    get_provider,
    identify_url,
    sources_for_games,
    sources_for_games_detailed,
)


def test_registry_default_order_and_capabilities():
    assert PROVIDER_ORDER == (
        "f95",
        "lc",
        "dlsite",
        "vndb",
        "ryuugames",
        "steam",
        "itch",
        "animesharing",
    )
    assert [p.id for p in all_providers()] == list(PROVIDER_ORDER)
    assert [p.order for p in all_providers()] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert Capability.VERSION in get_provider("f95").capabilities
    assert Capability.VERSION in get_provider("lc").capabilities
    assert Capability.VERSION in get_provider("ryuugames").capabilities
    assert Capability.VERSION not in get_provider("dlsite").capabilities
    assert Capability.VERSION not in get_provider("vndb").capabilities
    steam = get_provider("steam")
    assert steam.display_name == "Steam"
    assert steam.capabilities == {
        Capability.IDENTIFY,
        Capability.VALUES,
        Capability.LIVE_VALUES,
    }
    for site, name in (("itch", "itch.io"), ("animesharing", "Anime-Sharing")):
        provider = get_provider(site)
        assert provider.display_name == name
        assert provider.capabilities == {Capability.IDENTIFY, Capability.VALUES}
    # Link-only store sites are not providers.
    for non_provider in (
        "fanza",
        "patreon",
        "subscribestar",
        "gumroad",
        "other",
    ):
        assert get_provider(non_provider) is None


@pytest.mark.parametrize(
    ("site", "variants", "expected_id"),
    [
        (
            "f95",
            [
                "https://f95zone.to/threads/my-game.12345/",
                "https://www.f95zone.to/threads/12345/page-4#post-9",
                "f95zone.to/threads/other-slug.12345",
            ],
            "12345",
        ),
        (
            "lc",
            [
                "https://lewdcorner.com/threads/my-game.5583/",
                "https://www.lewdcorner.com/threads/5583/unread",
                "lewdcorner.com/threads/005583/",
            ],
            "5583",
        ),
        (
            "dlsite",
            [
                "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html",
                "https://dlsite.com/pro/work/=/product_id/rj01000000",
            ],
            "RJ01000000",
        ),
        (
            "vndb",
            [
                "https://vndb.org/v1234",
                "https://www.vndb.org/V1234/",
            ],
            "v1234",
        ),
        (
            "ryuugames",
            [
                "https://www.ryuugames.com/?p=42",
                "https://ryuugames.com/?p=42&utm_source=x",
            ],
            "42",
        ),
    ],
)
def test_provider_identify_variants_and_rejects_other_sites(
    site, variants, expected_id
):
    provider = get_provider(site)
    assert provider is not None
    for url in variants:
        ref = provider.identify(url)
        assert ref is not None
        assert ref.site == site
        assert ref.external_id == expected_id
        assert ref.origin == "own"
        assert identify_url(url) == ref

    # Reject other sites and link-only store URLs.
    other_urls = [
        "https://store.steampowered.com/app/999/",
        "https://www.patreon.com/dev",
        "https://dev.itch.io/game",
        "https://example.com/threads/12345/",
        "/threads/12345/",
        "https://www.ryuugames.com/some-slug-without-id/",
    ]
    for other_site in PROVIDER_ORDER:
        if other_site != site:
            other_urls.append(
                get_provider(other_site).url_for_id(
                    expected_id
                    if other_site in ("f95", "lc", "ryuugames")
                    else ("RJ99" if other_site == "dlsite" else "v99")
                )
            )
    for bad in other_urls:
        assert provider.identify(bad) is None


@pytest.fixture
def fixture_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    conn = sqlite3.connect(tmp_path / "catalog.db")
    conn.executescript(CATALOG_SCHEMA)
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        (META_BUILT_AT, "2026-11-20T12:00:00Z"),
    )
    conn.executemany(
        "INSERT INTO f95_prefix_names (id, name) VALUES (?, ?)",
        [(1, "Ren'Py"), (2, "Completed")],
    )
    conn.execute(
        """
        INSERT INTO f95_threads
            (thread_id, title, creator, version, rating, prefixes, cover_url, url, first_seen, last_seen)
        VALUES (72813, 'F95 Title', 'F95 Creator', '0.9', 4.4, '[1, 2]',
                'https://preview.f95zone.to/f95.jpg', 'https://f95zone.to/threads/72813/', '', '')
        """
    )
    conn.execute(
        """
        INSERT INTO f95_thread_details
            (thread_id, fetched_at, status, overview, rating_count, original_title, language)
        VALUES (72813, '2026-11-20T00:00:00Z', 'ok', 'F95 overview', 120, '原作', 'English')
        """
    )
    conn.executemany(
        "INSERT INTO lc_prefix_names (id, name) VALUES (?, ?)",
        [(10, "Unity"), (22, "Other"), (29, "Other")],
    )
    conn.executemany(
        """
        INSERT INTO lc_threads
            (thread_id, title, creator, version, tier, rating, prefixes, cover_url, url, first_seen, last_seen)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', '')
        """,
        [
            (
                5583,
                "LC Free Title",
                "LC Creator",
                "0.8",
                "Free",
                0.0,
                "[10]",
                "https://lewdcorner.com/attachments/lc.1/",
                "https://lewdcorner.com/threads/5583/",
            ),
            (
                9001,
                "LC Plus Title",
                "Plus Dev",
                "1.0",
                "Premium",
                4.2,
                "[22, 29]",
                "https://lewdcorner.com/attachments/plus.2/",
                "https://lewdcorner.com/threads/9001/",
            ),
        ],
    )
    conn.execute(
        """
        INSERT INTO lc_thread_details
            (thread_id, fetched_at, status, overview, developer, language)
        VALUES (5583, '2026-11-20T00:00:00Z', 'ok', 'LC overview', 'LC Detail Dev', 'English, Japanese')
        """
    )
    conn.executemany(
        """
        INSERT INTO dlsite_works
            (product_id, site, title, title_en, circle, circle_en, cover_url, url, first_seen, last_seen, removed_at)
        VALUES (?, 'maniax', ?, ?, ?, ?, ?, ?, '', '', ?)
        """,
        [
            (
                "RJ01000000",
                "魔女の家",
                "Witch House",
                "スタジオW",
                "Studio W",
                "https://img.dlsite.jp/rj01.jpg",
                "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html",
                None,
            ),
            (
                "RJ02000000",
                "日本語のみ",
                None,
                "日本語サークル",
                None,
                "https://img.dlsite.jp/rj02.jpg",
                "https://www.dlsite.com/maniax/work/=/product_id/RJ02000000.html",
                None,
            ),
            (
                "RJ03000000",
                "Removed Work",
                "Removed EN",
                "Dead Circle",
                None,
                "https://img.dlsite.jp/rj03.jpg",
                "https://www.dlsite.com/maniax/work/=/product_id/RJ03000000.html",
                "2026-11-19T00:00:00Z",
            ),
        ],
    )
    conn.executemany(
        """
        INSERT INTO vndb_vns
            (vn_id, title, alttitle, developers, cover_url, url, first_seen, last_seen, removed_at)
        VALUES (?, ?, ?, ?, ?, ?, '', '', ?)
        """,
        [
            (
                "v100",
                "VN Title",
                "原題VN",
                '["Dev A", "Dev B"]',
                "https://t.vndb.org/cv/v100.jpg",
                "https://vndb.org/v100",
                None,
            ),
            (
                "v999",
                "Removed VN",
                "Alt",
                '["Dev X"]',
                "https://t.vndb.org/cv/v999.jpg",
                "https://vndb.org/v999",
                "2026-11-19T00:00:00Z",
            ),
        ],
    )
    conn.executemany(
        """
        INSERT INTO ryuu_posts
            (post_id, title, raw_title, developer, version, cover_url, url, first_seen, last_seen, removed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, '', '', ?)
        """,
        [
            (
                42,
                "Ryuu Game",
                "Ryuu Game [v1.2]",
                "Ryuu Dev",
                "1.2",
                "https://www.ryuugames.com/wp-content/cover.jpg",
                "https://www.ryuugames.com/ryuu-game/",
                None,
            ),
            (
                43,
                "Removed Ryuu",
                "Removed Ryuu",
                "Gone Dev",
                "1.0",
                "https://www.ryuugames.com/wp-content/gone.jpg",
                "https://www.ryuugames.com/gone/",
                "2026-11-19T00:00:00Z",
            ),
        ],
    )
    conn.executemany(
        "INSERT INTO game_groups (src, id, group_key) VALUES (?, ?, ?)",
        [
            ("f95", "72813", "f95:72813"),
            ("dlsite", "RJ01000000", "f95:72813"),
            ("lc", "5583", "f95:72813"),
            ("vndb", "v100", "f95:72813"),
            ("f95", "80000", "f95:80000"),
            ("lc", "9001", "f95:80000"),
        ],
    )
    conn.commit()
    yield conn
    conn.close()


def test_catalog_values_for_each_provider_and_removed_rows(fixture_catalog):
    f95_vals = get_provider("f95").catalog_values(
        [SourceRef("f95", "72813", "https://f95zone.to/threads/72813/")]
    )
    assert f95_vals["72813"] == {
        "title": "F95 Title",
        "developer": "F95 Creator",
        "cover_image_path": "https://preview.f95zone.to/f95.jpg",
        "rating": "4.4/5 (120 reviews)",
        "rating_count": 120,
        "engine": "Ren'Py",
        "overview": "F95 overview",
        "original_title": "原作",
        "language": "English",
        "values_at": "2026-11-20T12:00:00Z",
        # Detail fields carry the detail row's `fetched_at`; the thread row
        # has no `last_seen`, so its fields have no known observation time.
        "observed_at": {
            "overview": "2026-11-20T00:00:00Z",
            "original_title": "2026-11-20T00:00:00Z",
            "language": "2026-11-20T00:00:00Z",
        },
    }

    lc_vals = get_provider("lc").catalog_values(
        [
            SourceRef("lc", "5583", "https://lewdcorner.com/threads/5583/"),
            SourceRef("lc", "9001", "https://lewdcorner.com/threads/9001/"),
        ]
    )
    # LC rating of 0 gives no rating; detail developer wins over creator.
    assert "rating" not in lc_vals["5583"]
    assert lc_vals["5583"]["developer"] == "LC Detail Dev"
    assert lc_vals["5583"]["engine"] == "Unity"
    assert lc_vals["5583"]["overview"] == "LC overview"
    assert lc_vals["5583"]["language"] == "English, Japanese"
    assert lc_vals["9001"]["rating"] == "4.2/5"
    assert lc_vals["9001"]["rating_count"] is None
    assert lc_vals["9001"]["engine"] == "Others"

    dlsite_vals = get_provider("dlsite").catalog_values(
        [
            SourceRef("dlsite", "RJ01000000", ""),
            SourceRef("dlsite", "RJ02000000", ""),
            SourceRef("dlsite", "RJ03000000", ""),
        ]
    )
    assert dlsite_vals["RJ01000000"] == {
        "title": "Witch House",
        "original_title": "魔女の家",
        "developer": "Studio W",
        "cover_image_path": "https://img.dlsite.jp/rj01.jpg",
        "values_at": "2026-11-20T12:00:00Z",
    }
    assert dlsite_vals["RJ02000000"] == {
        "title": "日本語のみ",
        "developer": "日本語サークル",
        "cover_image_path": "https://img.dlsite.jp/rj02.jpg",
        "values_at": "2026-11-20T12:00:00Z",
    }
    assert "original_title" not in dlsite_vals["RJ02000000"]
    assert "RJ03000000" not in dlsite_vals

    vndb_vals = get_provider("vndb").catalog_values(
        [SourceRef("vndb", "v100", ""), SourceRef("vndb", "v999", "")]
    )
    assert vndb_vals["v100"] == {
        "title": "VN Title",
        "original_title": "原題VN",
        "developer": "Dev A, Dev B",
        "cover_image_path": "https://t.vndb.org/cv/v100.jpg",
        "values_at": "2026-11-20T12:00:00Z",
    }
    assert "v999" not in vndb_vals

    ryuu_vals = get_provider("ryuugames").catalog_values(
        [SourceRef("ryuugames", "42", ""), SourceRef("ryuugames", "43", "")]
    )
    assert ryuu_vals["42"] == {
        "title": "Ryuu Game",
        "developer": "Ryuu Dev",
        "cover_image_path": "https://www.ryuugames.com/wp-content/cover.jpg",
        "values_at": "2026-11-20T12:00:00Z",
    }
    assert "43" not in ryuu_vals


def test_catalog_group_partners_missing_table_returns_empty(fixture_catalog):
    partners = game_lookup.catalog_group_partners([("f95", "72813")])
    assert set(partners[("f95", "72813")]) == {
        ("dlsite", "RJ01000000"),
        ("lc", "5583"),
        ("vndb", "v100"),
    }

    # Older snapshot without game_groups table returns no partners.
    fixture_catalog.execute("DROP TABLE game_groups")
    fixture_catalog.commit()
    assert game_lookup.catalog_group_partners([("f95", "72813")]) == {}


def test_older_dlsite_catalog_checks_columns_once_across_batches(
    fixture_catalog, monkeypatch
):
    columns_checked = []
    read_columns = game_lookup._table_columns

    def track_columns(conn, table):
        columns_checked.append(table)
        return read_columns(conn, table)

    monkeypatch.setattr(game_lookup, "_table_columns", track_columns)
    result = game_lookup.source_catalog_values(
        "dlsite", ["RJ01000000", "RJ02000000", *(f"RJ{i:06}" for i in range(501))]
    )
    assert columns_checked == ["dlsite_works"]
    assert result["RJ01000000"] == {
        "title": "Witch House",
        "original_title": "魔女の家",
        "developer": "Studio W",
        "cover_image_path": "https://img.dlsite.jp/rj01.jpg",
        "values_at": "2026-11-20T12:00:00Z",
    }
    assert result["RJ02000000"]["title"] == "日本語のみ"


def test_dlsite_only_game_resolves_rating_and_multiline_overview(fixture_catalog):
    for column, kind in (
        ("rating", "REAL"),
        ("rating_count", "INTEGER"),
        ("description", "TEXT"),
    ):
        fixture_catalog.execute(f"ALTER TABLE dlsite_works ADD COLUMN {column} {kind}")
    fixture_catalog.execute(
        "UPDATE dlsite_works SET rating = 4.53, rating_count = 120, description = ? "
        "WHERE product_id = 'RJ02000000'",
        (" First line.\nSecond line. ",),
    )
    fixture_catalog.commit()
    source = SourceRef("dlsite", "RJ02000000", "")
    values = get_provider("dlsite").catalog_values([source])
    chosen = choose({}, [source], {"dlsite": values["RJ02000000"]})
    assert chosen["rating"] == "4.5/5 (120 reviews)"
    assert chosen["rating_count"] == 120
    assert chosen["overview"] == "First line.\nSecond line."


@pytest.mark.parametrize(
    ("rating", "expected"),
    [(78.45, "3.9/5 (340 reviews)"), (0, None), (None, None), (100.01, None)],
)
def test_vndb_rating_uses_a_five_point_scale(fixture_catalog, rating, expected):
    fixture_catalog.execute("ALTER TABLE vndb_vns ADD COLUMN rating REAL")
    fixture_catalog.execute("ALTER TABLE vndb_vns ADD COLUMN votecount INTEGER")
    fixture_catalog.execute("ALTER TABLE vndb_vns ADD COLUMN description TEXT")
    fixture_catalog.execute(
        "UPDATE vndb_vns SET rating = ?, votecount = 340, description = ? "
        "WHERE vn_id = 'v100'",
        (rating, " First paragraph.\n\nSecond paragraph. "),
    )
    fixture_catalog.commit()
    source = SourceRef("vndb", "v100", "")
    values = get_provider("vndb").catalog_values([source])["v100"]
    assert values.get("rating") == expected
    assert values.get("rating_count") == (340 if expected else None)
    chosen = choose({}, [source], {"vndb": values})
    assert chosen["overview"] == "First paragraph.\n\nSecond paragraph."


def test_ryuugames_only_game_resolves_its_metadata(fixture_catalog):
    for column in ("original_title", "language", "description"):
        fixture_catalog.execute(f"ALTER TABLE ryuu_posts ADD COLUMN {column} TEXT")
    fixture_catalog.execute(
        "UPDATE ryuu_posts SET original_title = ?, language = ?, description = ? "
        "WHERE post_id = 42",
        ("雪×姫", "Japanese, English", " First paragraph.\n\nSecond paragraph. "),
    )
    fixture_catalog.commit()
    source = SourceRef("ryuugames", "42", "")
    values = get_provider("ryuugames").catalog_values([source])
    chosen = choose({}, [source], {"ryuugames": values["42"]})
    assert chosen["original_title"] == "雪×姫"
    assert chosen["language"] == "Japanese, English"
    assert chosen["overview"] == "First paragraph.\n\nSecond paragraph."


def test_sources_for_games_covers_all_spec_scenarios(fixture_catalog):
    # 1. Group partners added; LC excluded when Use LewdCorner is off.
    game_f95_only = {
        "id": 1,
        "f95_url": "https://f95zone.to/threads/72813/",
        "lc_url": "",
        "lc_mode": "",
        "links": [
            {"source": "patreon", "id": "dev", "url": "https://www.patreon.com/dev"}
        ],
        "ignored_sources": [],
    }
    by_id = sources_for_games([game_f95_only], lc_enabled=False, lc_plus=False)
    assert [(r.site, r.external_id, r.origin) for r in by_id[1]] == [
        ("f95", "72813", "own"),
        ("dlsite", "RJ01000000", "group"),
        ("vndb", "v100", "group"),
    ]

    # 2. When Use LewdCorner is on, LC free group partner is included (unless lc_mode == 'off').
    by_id_lc = sources_for_games([game_f95_only], lc_enabled=True, lc_plus=False)
    assert [(r.site, r.external_id, r.origin) for r in by_id_lc[1]] == [
        ("f95", "72813", "own"),
        ("lc", "5583", "group"),
        ("dlsite", "RJ01000000", "group"),
        ("vndb", "v100", "group"),
    ]
    lc_mode_off = {**game_f95_only, "id": 2, "lc_mode": "off"}
    assert "lc" not in [
        r.site
        for r in sources_for_games([lc_mode_off], lc_enabled=True, lc_plus=True)[2]
    ]

    # 3. Own LC thread stays active when discovery is off.
    game_own_lc = {
        "id": 3,
        "f95_url": "https://f95zone.to/threads/1/",
        "lc_url": "https://lewdcorner.com/threads/2/",
        "lc_mode": "",
        "links": [],
        "ignored_sources": [],
    }
    assert [
        r.site
        for r in sources_for_games([game_own_lc], lc_enabled=False, lc_plus=False)[3]
    ] == ["f95", "lc"]

    # 4. LC Plus group partner requires effective LC Plus on.
    game_plus = {
        "id": 4,
        "f95_url": "https://f95zone.to/threads/80000/",
        "lc_url": "",
        "lc_mode": "",
        "links": [],
        "ignored_sources": [],
    }
    assert [
        r.site
        for r in sources_for_games([game_plus], lc_enabled=True, lc_plus=False)[4]
    ] == ["f95"]
    assert [
        (r.site, r.external_id, r.origin)
        for r in sources_for_games([game_plus], lc_enabled=True, lc_plus=True)[4]
    ] == [("f95", "80000", "own"), ("lc", "9001", "group")]

    # 5. Game's own DLsite link wins over catalog group's DLsite entry.
    game_own_dlsite = {
        "id": 5,
        "f95_url": "https://f95zone.to/threads/72813/",
        "lc_url": "",
        "lc_mode": "",
        "links": [
            {
                "source": "dlsite",
                "id": "RJ02000000",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ02000000.html",
            }
        ],
        "ignored_sources": [],
    }
    dlsite_refs = [
        r
        for r in sources_for_games([game_own_dlsite], lc_enabled=False, lc_plus=False)[
            5
        ]
        if r.site == "dlsite"
    ]
    assert len(dlsite_refs) == 1
    assert dlsite_refs[0].external_id == "RJ02000000"
    assert dlsite_refs[0].origin == "own"

    # 6. Ignored catalog source is excluded from active sources and listed in detail.ignored.
    game_ignored = {
        "id": 6,
        "f95_url": "https://f95zone.to/threads/72813/",
        "lc_url": "",
        "lc_mode": "",
        "links": [],
        "ignored_sources": ["dlsite:RJ01000000"],
    }
    detailed = sources_for_games_detailed(
        [game_ignored], lc_enabled=False, lc_plus=False
    )[6]
    assert [(r.site, r.external_id) for r in detailed.sources] == [
        ("f95", "72813"),
        ("vndb", "v100"),
    ]
    assert [(r.site, r.external_id, r.origin) for r in detailed.ignored] == [
        ("dlsite", "RJ01000000", "group")
    ]


class _VersionOnlyProvider:
    """A provider that declares `version` but offers no checker."""

    id = "test-site"
    display_name = "Test site"
    order = 9
    capabilities = frozenset({Capability.IDENTIFY, Capability.VERSION})

    def identify(self, url):
        _ = url
        return None

    def url_for_id(self, external_id):
        return external_id

    def catalog_values(self, refs):
        _ = refs
        return {}


class _StatusOnlyProvider(_VersionOnlyProvider):
    """A provider that declares `dev_status` and `live_values` but offers no checker."""

    id = "test-status-site"
    capabilities = frozenset(
        {Capability.IDENTIFY, Capability.DEV_STATUS, Capability.LIVE_VALUES}
    )


def test_checkers_come_from_provider_capabilities():
    from core.api import Api
    from core.sources.base import CheckServices
    from core.sources.registry import PROVIDERS, checkers, version_checkers

    api = Api()
    services = CheckServices(
        scraper=api.scraper,
        pages=api._f95_pages(),  # pyright: ignore[reportPrivateUsage]
    )
    expected = [checker.site for checker in checkers(services)]
    # The old name stays for callers that still use it.
    assert [checker.site for checker in version_checkers(services)] == expected
    # A provider with a check capability but no checker is skipped without an error.
    providers = (*PROVIDERS, _VersionOnlyProvider(), _StatusOnlyProvider())
    sites = [checker.site for checker in checkers(services, providers)]
    assert sites == expected


# --- Field contracts (metadata-resolution foundations, task 1.1) ---


def test_every_provider_declares_scoped_field_contracts():
    from core.sources.fields import FIELD_SPECS, PROVIDER_FIELDS

    assert set(PROVIDER_FIELDS) == set(PROVIDER_ORDER)
    for provider in all_providers():
        assert provider.fields == PROVIDER_FIELDS[provider.id]
        assert provider.fields, provider.id
        for name, contract in provider.fields.items():
            assert name in FIELD_SPECS
            assert contract.field == name
            assert contract.paths, (provider.id, name)
            assert contract.spec.scope in ("work", "listing", "release")
    # Each provider with values supplies at least a title.
    assert all("title" in provider.fields for provider in all_providers())


def test_supported_absent_and_restricted_fields_stay_distinct():
    from core.sources.evidence import observations_from_values
    from core.sources.fields import (
        AcquisitionPath,
        Availability,
        DeviceAccess,
        field_availability,
        supports,
    )

    # Steam supports languages even when the listing lacks the data.
    assert supports("steam", "overview", AcquisitionPath.LIVE)
    assert supports("steam", "language", AcquisitionPath.CATALOG)
    language = next(
        obs
        for obs in observations_from_values(
            "steam", "123", {"title": "Steam Title"}, AcquisitionPath.CATALOG
        )
        if obs.field == "language"
    )
    assert language.availability is Availability.MISSING and not language.value
    # A Steam read without an overview: supported but absent on this listing,
    # and no language observation is invented.
    found = {
        obs.field: obs
        for obs in observations_from_values(
            "steam",
            "123",
            {"title": "Steam Title"},
            AcquisitionPath.LIVE,
            observed_at="2026-12-01T00:00:00Z",
        )
    }
    assert found["title"].usable
    assert found["overview"].availability is Availability.MISSING
    assert found["overview"].value == ""
    assert "language" not in found
    # Catalog-only fields never come from a live read.
    assert "engine" not in found

    # LC Plus restricts Premium threads only.
    no_plus = DeviceAccess(lc_plus=False)
    assert field_availability("lc", "title", no_plus, premium=True) is (
        Availability.RESTRICTED
    )
    assert field_availability("lc", "title", no_plus) is Availability.USABLE
    assert (
        field_availability("lc", "title", DeviceAccess(lc_plus=True), premium=True)
        is Availability.USABLE
    )
    # A DLsite entitlement needs the signed-in account.
    assert field_availability("dlsite", "entitlement", DeviceAccess()) is (
        Availability.RESTRICTED
    )
    assert (
        field_availability("dlsite", "entitlement", DeviceAccess(dlsite_account=True))
        is Availability.USABLE
    )
    off = DeviceAccess(sites_off=frozenset({"steam"}))
    assert field_availability("steam", "title", off) is Availability.DISABLED
    assert field_availability("lc", "title", DeviceAccess(lc_enabled=False)) is (
        Availability.DISABLED
    )
    assert field_availability("itch", "rating", DeviceAccess()) is (
        Availability.UNSUPPORTED
    )


def test_reading_field_contracts_has_no_side_effects(monkeypatch):
    import urllib.request

    from core.sources.fields import FIELD_SPECS, provider_field_table

    def no_network(*_args, **_kwargs):
        raise AssertionError("inspection must not send requests")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
    rows = provider_field_table()
    assert len(rows) == len(PROVIDER_ORDER) * len(FIELD_SPECS)
    assert {row["site"] for row in rows} == set(PROVIDER_ORDER)
    steam_language = next(
        row for row in rows if row["site"] == "steam" and row["field"] == "language"
    )
    assert steam_language["supported"] is True
