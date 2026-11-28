# SPDX-License-Identifier: GPL-3.0-or-later
import json
from collections.abc import Iterable
from typing import cast

from catalog_fakes import FakeTransport, make_context, rows
from catalog_server.tag_map import MAP_PATH, publish_tag_map, read_tag_map

F95_TAGS_PATH = MAP_PATH.with_name("f95_tags.json")


def test_read_tag_map_with_comments_and_multiple_f95_targets(tmp_path):
    path = tmp_path / "map.tsv"
    path.write_text(
        "# Maintainer note\n"
        "genre_id\taction\ttarget\tnote\n"
        "\n"
        "1\ttag\ttext adventure\tInteractive Fiction\n"
        "# Same genre with a second tag\n"
        "001\ttag\tchoices\tInteractive Fiction\n",
        encoding="utf-8",
    )
    rows, dropped = read_tag_map(path)
    assert not dropped
    assert [(row.genre_id, row.target) for row in rows] == [
        ("001", "text adventure"),
        ("001", "choices"),
    ]


def test_read_tag_map_returns_dropped_rows(tmp_path):
    path = tmp_path / "map.tsv"
    path.write_text(
        "genre_id\taction\ttarget\tnote\n"
        "1\tbad-action\ttarget\tBad action\n"
        "\tkeep\t\tMissing ID\n"
        "2\thint\tplatform:Windows\tUnknown field\n"
        "3\thint\tengine: \tEmpty value\n"
        "4\tkeep\t\tKept\n"
        "4\tdrop\t\tConflicting action\n",
        encoding="utf-8",
    )
    rows, dropped = read_tag_map(path)
    assert [(row.genre_id, row.action) for row in rows] == [("004", "keep")]
    assert ["unknown action", "numeric genre ID", "engine:", "engine:", "share"] == [
        description
        for description, problem in zip(
            ["unknown action", "numeric genre ID", "engine:", "engine:", "share"],
            dropped,
            strict=True,
        )
        if description in problem
    ]


def test_read_tag_map_accepts_trimmed_empty_columns(tmp_path):
    path = tmp_path / "map.tsv"
    path.write_text(
        "genre_id\taction\ttarget\tnote  \n27\tdrop\n28\tkeep\tShort\n29\n",
        encoding="utf-8",
    )
    rows, dropped = read_tag_map(path)
    assert [(row.genre_id, row.action, row.target, row.note) for row in rows] == [
        ("027", "drop", "", ""),
        ("028", "keep", "Short", ""),
    ]
    assert len(dropped) == 1
    assert dropped[0].startswith("Line 4")


def test_repository_map_has_valid_format():
    _, dropped = read_tag_map(MAP_PATH)
    assert not dropped


def test_repository_map_targets_are_f95_tags():
    data = cast(
        dict[str, object], json.loads(F95_TAGS_PATH.read_text(encoding="utf-8"))
    )
    raw_tags = data["tags"]
    names = cast(
        Iterable[object],
        raw_tags.values() if isinstance(raw_tags, dict) else raw_tags,
    )
    f95_tags = {str(name).casefold() for name in names}
    entries, _ = read_tag_map(MAP_PATH)
    assert [
        entry.target
        for entry in entries
        if entry.action == "tag" and entry.target.casefold() not in f95_tags
    ] == []


def test_publish_checks_targets_and_uses_genre_names(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_names({1: "big tits"}, {})
    ctx.state.upsert_dlsite_genres(
        {"001": "Big Breasts", "002": "Ahegao / Gapeface", "999": "Unmapped"},
        ctx.now(),
    )
    path = tmp_path / "map.tsv"
    path.write_text(
        "genre_id\taction\ttarget\tnote\n"
        "1\ttag\tbig titts\tOld genre name\n"
        "2\tkeep\tAhegao\t\n"
        "3\thint\tengine:RPGM\tRPG Maker\n"
        "4\ttag\tBIG TITS\tLarge Bust\n"
        "5\tbad-action\t\tInvalid\n"
        "6\tkeep\t\tGenre Name\n"
        "7\tdrop\t\tProduct label\n",
        encoding="utf-8",
    )
    result = publish_tag_map(ctx.catalog, ctx.state, path)
    assert result.rows == 6 and not result.file_problem
    (changed,) = result.changed
    assert "genre 001" in changed and "big titts" in changed
    (dropped,) = result.dropped
    assert "unknown action" in dropped
    assert rows(ctx.catalog, "SELECT * FROM tag_map ORDER BY tag_id") == [
        ("dlsite", "001", "Big Breasts", "keep", "Big Breasts"),
        ("dlsite", "002", "Ahegao / Gapeface", "keep", "Ahegao"),
        ("dlsite", "003", "RPG Maker", "hint", "engine:RPGM"),
        ("dlsite", "004", "Large Bust", "tag", "big tits"),
        ("dlsite", "006", "Genre Name", "keep", "Genre Name"),
        ("dlsite", "007", "Product label", "drop", ""),
    ]


def test_missing_map_clears_previous_rows(tmp_path, caplog):
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_tag_map([("dlsite", "001", "Old", "keep", "Old")])
    result = publish_tag_map(ctx.catalog, ctx.state, tmp_path / "missing.tsv")
    assert not result.rows and not result.changed and not result.dropped
    assert "Could not read the DLsite tag map" in caplog.text
    assert rows(ctx.catalog, "SELECT * FROM tag_map") == []
