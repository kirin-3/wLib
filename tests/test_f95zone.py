# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from core.f95zone import MAX_THREAD_TITLE_CHARS, split_thread_title


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("Eternum [v0.8] [Caribdis]", ("Eternum", "0.8", "Caribdis")),
        ("[RenPy] Eternum [v0.8] [Caribdis]", ("Eternum", "0.8", "Caribdis")),
        ("Game [Chapter 2 v1.1] [Dev]", ("Game", "Chapter 2 v1.1", "Dev")),
        ("Game [S2 E3] [Dev]", ("Game", "S2 E3", "Dev")),
        ("Game v1.2 [Dev]", ("Game", "1.2", "Dev")),
        ("Game [v1.2]", ("Game", "1.2", "")),
        ("Game", ("Game", "", "")),
        ("wLib - [v1.0] Game [Dev]", ("Game", "1.0", "Dev")),
        ("Game [Final release] [Dev]", ("Game", "Final release", "Dev")),
    ],
)
def test_split_thread_title(heading, expected):
    assert split_thread_title(heading) == expected


@pytest.mark.parametrize("filler", ["[", "[\\", "[0", "0"])
def test_split_thread_title_cuts_an_overlong_title(filler):
    # Uncut, text like this keeps the title patterns busy for minutes.
    title, version, developer = split_thread_title("Game v" + filler * 100_000)
    assert title.startswith("Game")
    assert len(title) + len(version) + len(developer) <= MAX_THREAD_TITLE_CHARS
