# SPDX-License-Identifier: GPL-3.0-or-later
"""The rules of the Import folder pattern (core/folder_pattern.py)."""

import json
from pathlib import Path

import pytest

from core.folder_pattern import FolderPatternError, parse_folder_pattern

# The UI checks the same cases (ui/src/utils/folderPattern.test.ts).
CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "import_patterns.json").read_text("utf-8")
)


def _read(pattern, name):
    (level,) = parse_folder_pattern(pattern).levels
    values = level.read(name)
    return None if values is None else dict(values)


@pytest.mark.parametrize("pattern", CASES["readable"])
def test_readable_patterns(pattern):
    assert parse_folder_pattern(pattern).levels


@pytest.mark.parametrize(("pattern", "message"), CASES["refused"].items())
def test_refused_patterns_say_what_is_wrong(pattern, message):
    with pytest.raises(FolderPatternError) as error:
        _ = parse_folder_pattern(pattern)
    assert str(error.value) == message


def test_both_slashes_separate_levels():
    expected = [("creator",), ("title",), ("version",)]
    for pattern in ("{creator}/{title}/{version}", "\\{creator}\\{title}//{version}/"):
        levels = parse_folder_pattern(pattern).levels
        assert [level.tokens for level in levels] == expected
        assert [level.only_version for level in levels] == [False, False, True]


@pytest.mark.parametrize(
    ("pattern", "name", "expected"),
    [
        # The title takes as much as it can, the other tokens as little.
        ("{title} {version}", "Game 2 0.5", {"title": "Game 2", "version": "0.5"}),
        (
            "{title} {version}",
            "Game 2 v0.5 Final",
            {"title": "Game 2", "version": "v0.5 Final"},
        ),
        (
            "{version} {title}",
            "0.8 Being a DIK",
            {"version": "0.8", "title": "Being a DIK"},
        ),
        (
            "{creator} - {title}",
            "Some-Dev - Game - Side Story",
            {"creator": "Some-Dev", "title": "Game - Side Story"},
        ),
        (
            "{title} [{version}] [{creator}]",
            "Being a DIK [v0.10.0] [Dr PinkCake]",
            {"title": "Being a DIK", "version": "v0.10.0", "creator": "Dr PinkCake"},
        ),
        # Text in any case, and one space for several.
        (
            "{title} BY {creator}",
            "Quest  by   Dev",
            {"title": "Quest", "creator": "Dev"},
        ),
        # Characters that mean something in a regular expression.
        ("{title} (+{version}.)", "A.B* (+1.0.)", {"title": "A.B*", "version": "1.0"}),
        (
            "[{creator}] {title}",
            "[開発] 公国陥落編",
            {"creator": "開発", "title": "公国陥落編"},
        ),
        # A version alone in its folder can be any text.
        ("{version}", "Final", {"version": "Final"}),
    ],
)
def test_one_name_is_split(pattern, name, expected):
    full = pattern if "{title}" in pattern else "{title}/" + pattern
    level = parse_folder_pattern(full).levels[-1]
    values = level.read(name)
    assert values is not None and dict(values) == expected


@pytest.mark.parametrize(
    ("pattern", "name"),
    [
        ("{title} {version}", "Being a DIK"),
        ("{title} [{version}]", "Quest-1.2"),
        ("Finished {title}", "Playing Quest"),
        ("{title} - {creator}", "Quest -  "),
    ],
)
def test_a_name_without_the_text_does_not_fit(pattern, name):
    assert _read(pattern, name) is None


def test_a_token_that_comes_twice_gives_both_values():
    level = parse_folder_pattern("{title} aka {title}").levels[0]
    assert level.read("Quest aka Other") == [("title", "Quest"), ("title", "Other")]
