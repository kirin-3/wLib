# SPDX-License-Identifier: GPL-3.0-or-later
import socket
import sqlite3

import pytest

from catalog_server.store import CatalogStore, StateStore
from catalog_server.tools.tag_map_report import main


def test_report_lists_unmapped_genres_by_use_without_network(
    tmp_path, capsys, monkeypatch
):
    db = tmp_path / "catalog.sqlite"
    catalog = CatalogStore(str(db))
    now = "2026-11-28T00:00:00Z"
    row = {
        "title": "Game",
        "url": "u",
        "age_category": 3,
        "site": "maniax",
        "genres": ["Genre A", "Genre B"],
        "genres_en": ["Genre A", "Genre B"],
        "genre_ids": ["077", "003"],
    }
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [{**row, "product_id": f"RJ{i:06}"} for i in range(400)],
        now,
    )
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [
            {
                **row,
                "product_id": "other",
                "genres": ["Genre C"],
                "genres_en": ["Genre C"],
                "genre_ids": ["005"],
            },
            {**row, "product_id": "app", "site": "appx"},
            {**row, "product_id": "all-ages", "age_category": 1},
            {**row, "product_id": "removed"},
        ],
        now,
    )
    with catalog.conn:
        catalog.conn.execute(
            "UPDATE dlsite_works SET removed_at = ? WHERE product_id = 'removed'",
            (now,),
        )
    catalog.close()
    map_path = tmp_path / "map.tsv"
    map_path.write_text(
        "genre_id\taction\ttarget\tnote\n"
        "003\ttag\tadventure\tGenre B\n"
        "003\ttag\tchoices\tGenre B\n",
        encoding="utf-8",
    )

    def no_network(*args, **kwargs):
        raise AssertionError("The tag map report opened a network connection")

    monkeypatch.setattr(socket, "socket", no_network)
    assert main([str(db), str(map_path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "genre_id\tname_en\tworks\taction\ttarget",
        "077\tGenre A\t400\t\t",
        "005\tGenre C\t1\t\t",
        "003\tGenre B\t400\ttag\tadventure, choices",
        "# Coverage: 400/801 genre uses (49.9%)",
    ]


def test_legacy_genres_use_only_an_explicit_read_only_state(
    tmp_path, capsys, monkeypatch
):
    path = tmp_path / "catalog.sqlite"
    state_path = tmp_path / "state.sqlite"
    catalog = CatalogStore(str(path))
    state = StateStore(str(state_path))
    now = "2026-11-28T00:00:00Z"
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [
            {
                "product_id": "RJ000001",
                "title": "A",
                "url": "u",
                "site": "maniax",
                "age_category": 3,
                "genres": [],
                "genres_en": ["Tentacle"],
                "genre_ids": [],
            },
            {
                "product_id": "RJ000002",
                "title": "B",
                "url": "u",
                "site": "maniax",
                "age_category": 3,
                "genres": ["触手"],
                "genres_en": ["tentacle"],
                "genre_ids": ["002"],
            },
            {
                "product_id": "RJ000003",
                "title": "C",
                "url": "u",
                "site": "maniax",
                "age_category": 3,
                "genres": [],
                "genres_en": ["Ambiguous"],
                "genre_ids": [],
            },
        ],
        now,
    )
    state.upsert_dlsite_genres(
        {"002": "Tentacle", "003": "Ambiguous", "004": "AMBIGUOUS"}, now
    )
    catalog.close()
    state.close()
    map_path = tmp_path / "map.tsv"
    map_path.write_text(
        "genre_id\taction\ttarget\tnote\n002\tkeep\tTentacle\tTentacle\n",
        encoding="utf-8",
    )

    opened = []
    connect = sqlite3.connect

    def checked_connect(database, **kwargs):
        conn = connect(database, **kwargs)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("CREATE TABLE unexpected_write (id)")
        opened.append(database)
        return conn

    def no_network(*args, **kwargs):
        raise AssertionError("The tag map report opened a network connection")

    monkeypatch.setattr(sqlite3, "connect", checked_connect)
    monkeypatch.setattr(socket, "socket", no_network)
    assert main([str(path), str(map_path)]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert opened == [path.as_uri() + "?mode=ro"]
    assert rows[1:] == [
        "002\ttentacle\t1\tkeep\tTentacle",
        "# Coverage: 1/3 genre uses (33.3%)",
        "# Works without stored genre IDs: 2. Use --state to look up English genre names.",
    ]

    opened.clear()
    assert main([str(path), str(map_path), "--state", str(state_path)]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert set(opened) == {db.as_uri() + "?mode=ro" for db in (path, state_path)}
    assert rows[1:] == [
        "002\tTentacle\t2\tkeep\tTentacle",
        "# Coverage: 2/3 genre uses (66.7%)",
        "# Genre uses without a resolved ID: 1",
    ]


def _vndb_files(tmp_path):
    from catalog_server.store import VndbTag

    path = tmp_path / "catalog.sqlite"
    state_path = tmp_path / "state.sqlite"
    catalog = CatalogStore(str(path))
    state = StateStore(str(state_path))
    now = "2026-11-28T00:00:00Z"
    vns = [
        ("v1", ["g7", "g8"]),
        ("v2", ["g8", "g20"]),
        ("v3", ["g8"]),
        ("v4", ["g20"]),
    ]
    catalog.upsert(
        "vndb_vns",
        "vn_id",
        [
            {"vn_id": vn_id, "title": vn_id, "url": "u", "tag_ids": tag_ids}
            for vn_id, tag_ids in vns
        ]
        + [{"vn_id": "v5", "title": "Removed", "url": "u", "tag_ids": ["g8"]}],
        now,
    )
    with catalog.conn:
        catalog.conn.execute(
            "UPDATE vndb_vns SET removed_at = ? WHERE vn_id = 'v5'", (now,)
        )
    state.replace_vndb_tags(
        [
            VndbTag("g1", "Theme", "cont", True, False, ()),
            VndbTag("g7", "Jealousy", "cont", False, True, ("g1",)),
            VndbTag("g8", "Netorare", "ero", False, True, ("g7",)),
            VndbTag("g20", "Unrelated", "cont", False, True, ("g1",)),
        ]
    )
    catalog.close()
    state.close()
    map_path = tmp_path / "vndb.tsv"
    map_path.write_text(
        "tag_id\taction\ttarget\tnote\n"
        "g7\ttag\tcheating\tJealousy\n"
        "g1\tkeep\t\tTheme\n",
        encoding="utf-8",
    )
    return path, state_path, map_path


def test_a_vndb_tag_reached_from_above(tmp_path, capsys, monkeypatch):
    # Spec scenario "A VNDB tag reached from above".
    path, state_path, map_path = _vndb_files(tmp_path)

    def no_network(*args, **kwargs):
        raise AssertionError("The tag map report opened a network connection")

    monkeypatch.setattr(socket, "socket", no_network)
    args = [str(path), str(map_path), "--site", "vndb", "--state", str(state_path)]
    assert main(args) == 0
    assert capsys.readouterr().out.splitlines() == [
        "tag_id\tname\tvns\taction\ttarget\tsource",
        "g20\tUnrelated\t2\t\t\t",
        "g8\tNetorare\t3\ttag\tcheating\tg7",
        "g7\tJealousy\t1\ttag\tcheating\t",
        "# Coverage: 4/6 tag uses (66.7%)",
        "# Not published: vndb line 3 (tag g1): 'Theme' is a grouping tag; "
        + "the row is not published.",
    ]


def test_the_vndb_report_without_a_tree_says_so(tmp_path, capsys):
    path, _, map_path = _vndb_files(tmp_path)
    assert main([str(path), str(map_path), "--site", "vndb"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1:4] == [
        "g8\t\t3\t\t\t",
        "g20\t\t2\t\t\t",
        "g7\tJealousy\t1\ttag\tcheating\t",
    ]
    assert lines[-1].startswith("# No VNDB tag tree")


def test_the_vndb_report_is_read_only_and_sends_no_request(
    tmp_path, capsys, monkeypatch
):
    path, state_path, map_path = _vndb_files(tmp_path)
    opened = []
    connect = sqlite3.connect

    def checked_connect(database, **kwargs):
        conn = connect(database, **kwargs)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("CREATE TABLE unexpected_write (id)")
        opened.append(database)
        return conn

    def no_network(*args, **kwargs):
        raise AssertionError("The tag map report opened a network connection")

    monkeypatch.setattr(sqlite3, "connect", checked_connect)
    monkeypatch.setattr(socket, "socket", no_network)
    # A read-only file must be enough.
    for file in (path, state_path):
        file.chmod(0o444)
    args = [str(path), str(map_path), "--site", "vndb", "--state", str(state_path)]
    assert main(args) == 0
    assert set(opened) == {db.as_uri() + "?mode=ro" for db in (path, state_path)}
    assert "g8\tNetorare\t3\ttag\tcheating\tg7" in capsys.readouterr().out


def test_the_steam_report_lists_unmapped_tags_by_use(tmp_path, capsys):
    path = tmp_path / "catalog.sqlite"
    catalog = CatalogStore(str(path))
    catalog.upsert(
        "steam_apps",
        "app_id",
        [
            {"app_id": 1, "title": "A", "url": "s", "tag_ids": [12095, 9551, 77]},
            {"app_id": 2, "title": "B", "url": "s", "tag_ids": [12095, 77]},
            {"app_id": 3, "title": "C", "url": "s", "tag_ids": [77]},
        ],
        "2026-12-10T00:00:00Z",
    )
    catalog.close()
    state_path = tmp_path / "state.sqlite"
    state = StateStore(str(state_path))
    state.replace_steam_tag_names(
        {"77": "Unmapped Tag", "12095": "Sexual Content"}, "x"
    )
    state.close()
    map_path = tmp_path / "steam.tsv"
    map_path.write_text(
        "tag_id\taction\ttarget\tnote\n9551\ttag\tdating sim\tDating Sim\n"
        "12095\tdrop\t\tSexual Content\n",
        encoding="utf-8",
    )
    code = main(
        [str(path), str(map_path), "--site", "steam", "--state", str(state_path)]
    )
    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert lines[:4] == [
        "tag_id\tname\tapps\taction\ttarget",
        "77\tUnmapped Tag\t3\t\t",
        "12095\tSexual Content\t2\tdrop\t",
        "9551\tDating Sim\t1\ttag\tdating sim",
    ]
    assert lines[4] == "# Coverage: 3/6 tag uses (50.0%)"
