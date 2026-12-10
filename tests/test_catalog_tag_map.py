# SPDX-License-Identifier: GPL-3.0-or-later
import json
from collections.abc import Iterable
from typing import cast

import pytest

from catalog_fakes import FakeTransport, make_context, rows
from catalog_server.tag_map import MAP_PATH, publish_tag_map, read_tag_map

F95_TAGS_PATH = MAP_PATH.with_name("f95_tags.json")
VNDB_HEADER = "tag_id\taction\ttarget\tnote\n"
DLSITE_HEADER = "genre_id\taction\ttarget\tnote\n"


ITCH_HEADER = "tag_slug\taction\ttarget\tnote\n"


def _paths(tmp_path, dlsite=None, vndb=None, steam=None, itch=None):
    """Map files for every site; an empty map for each site not given."""
    paths = {}
    for site, path, header in (
        ("dlsite", dlsite, DLSITE_HEADER),
        ("vndb", vndb, VNDB_HEADER),
        ("steam", steam, VNDB_HEADER),
        ("itch", itch, ITCH_HEADER),
    ):
        if path is None:
            path = tmp_path / f"empty-{site}.tsv"
            path.write_text(header, encoding="utf-8")
        paths[site] = path
    return paths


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
    rows, dropped = read_tag_map(path, "dlsite")
    assert not dropped
    assert [(row.tag_id, row.target) for row in rows] == [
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
    rows, dropped = read_tag_map(path, "dlsite")
    assert [(row.tag_id, row.action) for row in rows] == [("004", "keep")]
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
    rows, dropped = read_tag_map(path, "dlsite")
    assert [(row.tag_id, row.action, row.target, row.note) for row in rows] == [
        ("027", "drop", "", ""),
        ("028", "keep", "Short", ""),
    ]
    assert len(dropped) == 1
    assert dropped[0].startswith("Line 4")


def test_repository_map_has_valid_format():
    _, dropped = read_tag_map(MAP_PATH, "dlsite")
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
    entries, _ = read_tag_map(MAP_PATH, "dlsite")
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
    result = publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, dlsite=path))
    assert result.rows == 6 + 4 and not result.file_problem
    (changed,) = result.changed
    assert changed.startswith("dlsite line 2 (genre 001)") and "big titts" in changed
    (dropped,) = result.dropped
    assert dropped.startswith("dlsite line 6") and "unknown action" in dropped
    assert rows(ctx.catalog, "SELECT * FROM tag_map ORDER BY site, tag_id") == [
        ("dlsite", "*", "", "keep", ""),
        ("dlsite", "001", "Big Breasts", "keep", "Big Breasts"),
        ("dlsite", "002", "Ahegao / Gapeface", "keep", "Ahegao"),
        ("dlsite", "003", "RPG Maker", "hint", "engine:RPGM"),
        ("dlsite", "004", "Large Bust", "tag", "big tits"),
        ("dlsite", "006", "Genre Name", "keep", "Genre Name"),
        ("dlsite", "007", "Product label", "drop", ""),
        ("itch", "*", "", "drop", ""),
        ("steam", "*", "", "drop", ""),
        ("vndb", "*", "", "drop", ""),
    ]


def test_missing_map_clears_previous_rows(tmp_path, caplog):
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_tag_map([("dlsite", "001", "Old", "keep", "Old")])
    result = publish_tag_map(
        ctx.catalog, ctx.state, _paths(tmp_path, dlsite=tmp_path / "missing.tsv")
    )
    assert result.rows == 4 and not result.changed and not result.dropped
    assert "Could not read the DLsite tag map" in caplog.text
    assert "Could not read the DLsite tag map" in result.file_problem
    assert rows(ctx.catalog, "SELECT * FROM tag_map ORDER BY site") == [
        ("dlsite", "*", "", "keep", ""),
        ("itch", "*", "", "drop", ""),
        ("steam", "*", "", "drop", ""),
        ("vndb", "*", "", "drop", ""),
    ]


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _tree(state, *tags):
    from catalog_server.store import VndbTag

    state.replace_vndb_tags(
        VndbTag(
            tag_id,
            name,
            "cont",
            meta,
            not meta,
            tuple(parents),
        )
        for tag_id, name, parents, meta in tags
    )


def test_a_vndb_tag(tmp_path):
    # Spec scenario "A VNDB tag".
    path = _write(
        tmp_path, "vndb.tsv", VNDB_HEADER + "g133\ttag\tmale protagonist\tMale\n"
    )
    entries, dropped = read_tag_map(path, "vndb")
    assert not dropped
    assert [(e.tag_id, e.action, e.target) for e in entries] == [
        ("g133", "tag", "male protagonist")
    ]


def test_vndb_tag_ids_are_normalized_and_bad_ids_dropped(tmp_path):
    path = _write(
        tmp_path,
        "vndb.tsv",
        VNDB_HEADER
        + "133\tkeep\t\tBare number\n"
        + "G07\tkeep\t\tUpper case\n"
        + "v12\tkeep\t\tA VN ID\n"
        + "g12a\tkeep\t\tNot a number\n"
        + "\tkeep\t\tMissing\n",
    )
    entries, dropped = read_tag_map(path, "vndb")
    assert [entry.tag_id for entry in entries] == ["g133", "g7"]
    assert len(dropped) == 3
    assert all("expected a VNDB tag ID such as g133" in text for text in dropped)
    assert dropped[0].startswith("Line 4 (tag v12)")


def test_each_site_checks_its_own_header(tmp_path):
    path = _write(tmp_path, "vndb.tsv", DLSITE_HEADER)
    with pytest.raises(ValueError, match="tag_id, action, target and note"):
        read_tag_map(path, "vndb")


def test_a_genre_and_a_vndb_tag_not_in_the_map(tmp_path):
    # Spec scenarios "A genre not in the map" and "A VNDB tag not in the map".
    ctx, _ = make_context(tmp_path, FakeTransport())
    _tree(ctx.state, ("g905", "Sexual Thing", [], False))
    paths = _paths(
        tmp_path,
        dlsite=_write(tmp_path, "d.tsv", DLSITE_HEADER + "1\tkeep\t\tOne\n"),
    )
    publish_tag_map(ctx.catalog, ctx.state, paths)
    assert rows(ctx.catalog, "SELECT tag_id FROM tag_map WHERE tag_id = '999'") == []
    assert rows(ctx.catalog, "SELECT tag_id FROM tag_map WHERE tag_id = 'g905'") == []
    assert rows(
        ctx.catalog, "SELECT site, action FROM tag_map WHERE tag_id = '*' ORDER BY site"
    ) == [("dlsite", "keep"), ("itch", "drop"), ("steam", "drop"), ("vndb", "drop")]


def test_a_broken_file_keeps_the_other_sites_rows(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    _tree(ctx.state, ("g7", "Jealousy", [], False))
    paths = {
        "dlsite": _write(tmp_path, "d.tsv", DLSITE_HEADER + "1\tkeep\t\tOne\n"),
        "vndb": _write(tmp_path, "v.tsv", "bad header\n"),
        "steam": _write(tmp_path, "s.tsv", VNDB_HEADER),
        "itch": _write(tmp_path, "i.tsv", ITCH_HEADER),
    }
    result = publish_tag_map(ctx.catalog, ctx.state, paths)
    assert result.file_problem.startswith("Could not read the VNDB tag map")
    assert rows(ctx.catalog, "SELECT site, tag_id FROM tag_map ORDER BY 1, 2") == [
        ("dlsite", "*"),
        ("dlsite", "001"),
        ("itch", "*"),
        ("steam", "*"),
        ("vndb", "*"),
    ]
    paths = {
        "dlsite": _write(tmp_path, "d.tsv", "bad header\n"),
        "vndb": _write(tmp_path, "v.tsv", VNDB_HEADER + "g7\tkeep\t\tJealousy\n"),
        "steam": _write(tmp_path, "s.tsv", VNDB_HEADER),
        "itch": _write(tmp_path, "i.tsv", ITCH_HEADER),
    }
    result = publish_tag_map(ctx.catalog, ctx.state, paths)
    assert result.file_problem.startswith("Could not read the DLsite tag map")
    assert rows(ctx.catalog, "SELECT site, tag_id FROM tag_map ORDER BY 1, 2") == [
        ("dlsite", "*"),
        ("itch", "*"),
        ("steam", "*"),
        ("vndb", "*"),
        ("vndb", "g7"),
    ]


def _jealousy_tree(state):
    _tree(
        state,
        ("g1", "Theme", [], True),
        ("g7", "Jealousy", ["g1"], False),
        ("g8", "Netorare", ["g7"], False),
        ("g9", "Netori", ["g7"], False),
        ("g10", "Netorare Seen by Protagonist", ["g8"], False),
        ("g20", "Unrelated", ["g1"], False),
    )


def _vndb_rows(catalog):
    return rows(
        catalog,
        "SELECT tag_id, name, action, target FROM tag_map "
        + "WHERE site = 'vndb' AND tag_id != '*' ORDER BY tag_id, action, target",
    )


def test_a_parent_row_reaches_its_children(tmp_path):
    # Spec scenario "A parent row reaches its children".
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_names({1: "cheating"}, {})
    _jealousy_tree(ctx.state)
    vndb = _write(
        tmp_path,
        "v.tsv",
        VNDB_HEADER + "g7\ttag\tcheating\tJealousy\ng9\tkeep\t\tNetori\n",
    )
    result = publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, vndb=vndb))
    assert not result.changed and not result.dropped
    assert _vndb_rows(ctx.catalog) == [
        ("g10", "Netorare Seen by Protagonist", "tag", "cheating"),
        ("g7", "Jealousy", "tag", "cheating"),
        ("g8", "Netorare", "tag", "cheating"),
        ("g9", "Netori", "keep", "Netori"),
    ]


def test_a_grouping_tag_row_is_dropped_but_walked_through(tmp_path):
    # Spec scenario "A grouping tag".
    ctx, _ = make_context(tmp_path, FakeTransport())
    _tree(
        ctx.state,
        ("g1", "Sexual Content", [], False),
        ("g2", "Sexual Content by Activity", ["g1"], True),
        ("g3", "Kissing", ["g2"], False),
    )
    vndb = _write(
        tmp_path,
        "v.tsv",
        VNDB_HEADER
        + "g2\tkeep\t\tSexual Content by Activity\n"
        + "g1\tkeep\t\tSexual Content\n",
    )
    result = publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, vndb=vndb))
    (dropped,) = result.dropped
    assert dropped.startswith("vndb line 2 (tag g2)")
    assert "'Sexual Content by Activity' is a grouping tag" in dropped
    # The row on g2 is not published. The row on g1 passes through the
    # grouping tag and reaches g2 and g3.
    assert _vndb_rows(ctx.catalog) == [
        ("g1", "Sexual Content", "keep", "Sexual Content"),
        ("g2", "Sexual Content by Activity", "keep", "Sexual Content by Activity"),
        ("g3", "Kissing", "keep", "Kissing"),
    ]


def test_a_tag_with_two_mapped_parents_gets_both_rows(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_names({1: "cheating", 2: "drama"}, {})
    _tree(
        ctx.state,
        ("g1", "A", [], False),
        ("g2", "B", [], False),
        ("g3", "C", [], False),
        ("g4", "Child of A and B", ["g1", "g2"], False),
        ("g5", "Child of A and C", ["g1", "g3"], False),
        ("g6", "Grandchild of B", ["g7"], False),
        ("g7", "Child of B", ["g2"], False),
        ("g8", "Closer A, farther B", ["g1", "g7"], False),
    )
    vndb = _write(
        tmp_path,
        "v.tsv",
        VNDB_HEADER
        + "g1\ttag\tcheating\tA\n"
        + "g2\ttag\tdrama\tB\n"
        + "g3\tdrop\t\tC\n",
    )
    publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, vndb=vndb))
    assert _vndb_rows(ctx.catalog) == [
        ("g1", "A", "tag", "cheating"),
        ("g2", "B", "tag", "drama"),
        ("g3", "C", "drop", ""),
        ("g4", "Child of A and B", "tag", "cheating"),
        ("g4", "Child of A and B", "tag", "drama"),
        # `drop` loses against another action at the same distance.
        ("g5", "Child of A and C", "tag", "cheating"),
        ("g6", "Grandchild of B", "tag", "drama"),
        ("g7", "Child of B", "tag", "drama"),
        # Only the closest mapped tag counts.
        ("g8", "Closer A, farther B", "tag", "cheating"),
    ]


def test_the_walk_survives_a_loop_in_the_tree(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    _tree(
        ctx.state,
        ("g1", "Loop A", ["g2"], False),
        ("g2", "Loop B", ["g1"], False),
        ("g3", "Below the loop", ["g2"], False),
        ("g4", "Mapped", [], False),
    )
    vndb = _write(tmp_path, "v.tsv", VNDB_HEADER + "g4\tkeep\t\tMapped\n")
    publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, vndb=vndb))
    assert _vndb_rows(ctx.catalog) == [("g4", "Mapped", "keep", "Mapped")]


def test_an_unknown_f95_tag_on_a_parent_keeps_each_childs_own_name(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    _jealousy_tree(ctx.state)
    vndb = _write(tmp_path, "v.tsv", VNDB_HEADER + "g7\ttag\tcheatin\tJealousy\n")
    result = publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, vndb=vndb))
    (changed,) = result.changed
    assert changed.startswith("vndb line 2 (tag g7)") and "cheatin" in changed
    assert ("g8", "Netorare", "keep", "Netorare") in _vndb_rows(ctx.catalog)


def test_the_dump_cannot_be_downloaded(tmp_path):
    # Spec scenario "The dump cannot be downloaded".
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_names({1: "cheating"}, {})
    _jealousy_tree(ctx.state)
    ctx.state.put(
        "vndb",
        "tags_dump",
        {"checked_at": "2027-01-15T08:00:00Z", "error": "HttpStatusError: 503"},
    )
    vndb = _write(tmp_path, "v.tsv", VNDB_HEADER + "g7\ttag\tcheating\tJealousy\n")
    result = publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, vndb=vndb))
    (warning,) = result.warnings
    assert "2027-01-15T08:00:00Z" in warning and "HttpStatusError: 503" in warning
    assert "the tag tree stored before" in warning
    # Last week's tree still expands the row.
    assert ("g8", "Netorare", "tag", "cheating") in _vndb_rows(ctx.catalog)


def test_without_a_tree_only_direct_rows_are_published(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    vndb = _write(tmp_path, "v.tsv", VNDB_HEADER + "g7\tkeep\t\tJealousy\n")
    result = publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, vndb=vndb))
    (warning,) = result.warnings
    assert "no VNDB tag tree" in warning
    assert _vndb_rows(ctx.catalog) == [("g7", "Jealousy", "keep", "Jealousy")]


def test_repository_vndb_map_has_valid_format_and_f95_targets():
    from catalog_server.tag_map import SITES

    entries, dropped = read_tag_map(SITES["vndb"].path, "vndb")
    assert not dropped
    data = json.loads(F95_TAGS_PATH.read_text(encoding="utf-8"))
    raw_tags = data["tags"]
    names = raw_tags.values() if isinstance(raw_tags, dict) else raw_tags
    f95_tags = {str(name).casefold() for name in names}
    assert [
        entry.target
        for entry in entries
        if entry.action == "tag" and entry.target.casefold() not in f95_tags
    ] == []


def test_the_repository_maps_publish_the_dlsite_rows_and_both_defaults(tmp_path):
    """Also the Steam default; the Steam rows are tested below."""
    from catalog_server.tag_map import SITES

    ctx, _ = make_context(tmp_path, FakeTransport())
    vndb_entries, _ = read_tag_map(SITES["vndb"].path, "vndb")
    dlsite_ids = {entry.tag_id for entry in read_tag_map(MAP_PATH, "dlsite")[0]}
    result = publish_tag_map(ctx.catalog, ctx.state)
    assert not result.file_problem
    assert rows(
        ctx.catalog, "SELECT site, action FROM tag_map WHERE tag_id = '*' ORDER BY site"
    ) == [("dlsite", "keep"), ("itch", "drop"), ("steam", "drop"), ("vndb", "drop")]
    published = rows(
        ctx.catalog, "SELECT site, tag_id FROM tag_map WHERE tag_id != '*'"
    )
    assert {tag_id for site, tag_id in published if site == "dlsite"} == dlsite_ids
    # Without a tree only the map's own VNDB rows are published.
    assert {tag_id for site, tag_id in published if site == "vndb"} == {
        entry.tag_id for entry in vndb_entries
    }


def test_a_row_on_a_tag_that_is_not_applicable_publishes_and_reaches_children(
    tmp_path,
):
    from catalog_server.store import VndbTag

    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_names({1: "oral sex"}, {})
    ctx.state.replace_vndb_tags(
        [
            # Not applicable in VNDB, but not a grouping tag: VNs still have it.
            VndbTag("g916", "Blowjob", "ero", False, False, ()),
            VndbTag("g3147", "Single Blowjob", "ero", False, True, ("g916",)),
        ]
    )
    vndb = _write(tmp_path, "v.tsv", VNDB_HEADER + "g916\ttag\toral sex\tBlowjob\n")
    result = publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, vndb=vndb))
    assert not result.dropped and not result.changed
    assert _vndb_rows(ctx.catalog) == [
        ("g3147", "Single Blowjob", "tag", "oral sex"),
        ("g916", "Blowjob", "tag", "oral sex"),
    ]


def test_the_steam_map_publishes_numeric_rows_and_names(tmp_path):
    from catalog_server.tag_map import SITES

    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_names({1: "dating sim"}, {})
    ctx.state.replace_steam_tag_names({"9551": "Dating Sim (Steam)"}, "2026-12-10")
    steam = tmp_path / "steam.tsv"
    steam.write_text(
        VNDB_HEADER + "09551\ttag\tdating sim\tDating Sim\n12095\tdrop\t\tSex\n"
        "g12\tkeep\t\tNot numeric\n",
        encoding="utf-8",
    )
    result = publish_tag_map(ctx.catalog, ctx.state, _paths(tmp_path, steam=steam))
    assert result.dropped == [
        "steam line 4 (tag g12): expected a numeric Steam tag ID."
    ]
    assert rows(
        ctx.catalog,
        "SELECT tag_id, name, action, target FROM tag_map WHERE site = 'steam' "
        + "ORDER BY tag_id",
    ) == [
        ("*", "", "drop", ""),
        ("12095", "Sex", "drop", ""),
        ("9551", "Dating Sim (Steam)", "tag", "dating sim"),
    ]
    # Every target of the repository's Steam map is an F95 tag.
    entries, dropped = read_tag_map(SITES["steam"].path, "steam")
    assert not dropped and entries
    data = json.loads(F95_TAGS_PATH.read_text(encoding="utf-8"))
    f95_tags = {str(name).casefold() for name in data["tags"].values()}
    assert {e.target for e in entries if e.action == "tag"} <= f95_tags


def test_the_itch_map_targets_are_f95_tags(tmp_path):
    from catalog_server.tag_map import SITES

    entries, dropped = read_tag_map(SITES["itch"].path, "itch")
    assert not dropped and entries
    data = json.loads(F95_TAGS_PATH.read_text(encoding="utf-8"))
    f95_tags = {str(name).casefold() for name in data["tags"].values()}
    assert {e.target for e in entries if e.action == "tag"} <= f95_tags
    path = _write(
        tmp_path,
        "i.tsv",
        ITCH_HEADER + "Visual-Novel\tkeep\t\tVN\nbad slug\tkeep\t\tX\n",
    )
    entries, dropped = read_tag_map(path, "itch")
    assert [e.tag_id for e in entries] == ["visual-novel"] and len(dropped) == 1
