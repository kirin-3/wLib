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
