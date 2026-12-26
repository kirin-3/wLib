# SPDX-License-Identifier: GPL-3.0-or-later
import importlib.util
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "release_notes", ROOT / "scripts" / "release_notes.py"
)
assert _spec is not None and _spec.loader is not None
notes = importlib.util.module_from_spec(_spec)
sys.modules["release_notes"] = notes
_spec.loader.exec_module(notes)

VALID = """---
date: 2026-12-15
---

## New

### Discover tab
- Browse the whole catalog. **Wishlist** with Undo.
- Open `Settings > Advanced` and read [the guide](https://example.com/guide).

### Storage tab
- See how much space games use.
  - Per category.
  - Per game.

## Fixes
- **Sync:** a local change can no longer get lost.
- Folder names like Game_v0.5_compressed work.

## Updating
- Your library carries over as is.
"""


def _write(tmp_path: Path, version: str, text: str) -> Path:
    path = tmp_path / f"{version}.md"
    path.write_text(text, encoding="utf-8")
    return path


def _error(text: str) -> str:
    with pytest.raises(notes.NotesError) as raised:
        notes.parse_notes(text)
    return str(raised.value)


# ------------------------------------------------------------ structure


def test_valid_file_with_two_groups_and_updating() -> None:
    parsed = notes.parse_notes(VALID)
    assert parsed.date == "2026-12-15"
    assert [s.name for s in parsed.sections] == ["New", "Fixes", "Updating"]
    new = parsed.section("New")
    assert new is not None
    headings = [b.text for b in new.blocks if isinstance(b, notes.Heading)]
    assert headings == ["Discover tab", "Storage tab"]


def test_unknown_section_is_named() -> None:
    message = _error(VALID.replace("## Fixes", "## Highlights"))
    assert "## Highlights" in message


def test_only_updating_is_rejected() -> None:
    text = "---\ndate: 2026-12-15\n---\n\n## Updating\n- Install over it.\n"
    assert "all empty" in _error(text)


def test_empty_content_sections_are_rejected() -> None:
    text = "---\ndate: 2026-12-15\n---\n\n## New\n\n## Fixes\n\n## Updating\n- x\n"
    assert "all empty" in _error(text)


@pytest.mark.parametrize(
    "front",
    ["---\n---\n", "---\ndate:\n---\n", "---\ndate: 15.12.2026\n---\n"],
)
def test_missing_or_bad_date_is_rejected(front: str) -> None:
    assert "date" in _error(front + "\n## New\n- x\n")


def test_impossible_date_is_rejected() -> None:
    assert "real day" in _error("---\ndate: 2026-02-30\n---\n\n## New\n- x\n")


def test_missing_front_matter_is_rejected() -> None:
    assert "front matter" in _error("## New\n- x\n")


def test_unknown_front_matter_key_is_rejected() -> None:
    assert "title" in _error("---\ndate: 2026-12-15\ntitle: x\n---\n\n## New\n- x\n")


def test_sections_out_of_order_are_rejected() -> None:
    text = "---\ndate: 2026-12-15\n---\n\n## Fixes\n- a\n\n## New\n- b\n"
    assert "order" in _error(text)


def test_duplicate_section_is_rejected() -> None:
    text = "---\ndate: 2026-12-15\n---\n\n## New\n- a\n\n## New\n- b\n"
    assert "twice" in _error(text)


@pytest.mark.parametrize(
    ("block", "word"),
    [
        ("# Title", "# headings"),
        ("#### Small", "####"),
        ("> quote", "quotes"),
        ("| a | b |", "tables"),
        ("```\ncode\n```", "code blocks"),
        ("1. first", "numbered"),
        ("* star", "use -"),
        ("<div>x</div>", "HTML"),
        ("![shot](https://example.com/a.png)", "images"),
        ("Text with <b>html</b>.", "HTML"),
        ("Text with *italic*.", "italic"),
        ("Text with _italic_.", "emphasis"),
        ("A [link](ftp://example.com).", "http"),
        ("A [bracket] alone.", "link"),
    ],
)
def test_unsupported_blocks_are_rejected(block: str, word: str) -> None:
    text = f"---\ndate: 2026-12-15\n---\n\n## New\n\n{block}\n"
    assert word in _error(text)


def test_text_before_first_section_is_rejected() -> None:
    assert "before the first" in _error(
        "---\ndate: 2026-12-15\n---\n\nHi\n\n## New\n- x\n"
    )


def test_second_nesting_level_is_rejected() -> None:
    text = "---\ndate: 2026-12-15\n---\n\n## New\n- a\n  - b\n      - c\n"
    assert "one level" in _error(text)


def test_text_right_after_a_list_is_rejected() -> None:
    text = "---\ndate: 2026-12-15\n---\n\n## New\n- a\nmore text\n"
    assert "blank line" in _error(text)


def test_escapes_paragraphs_and_continuation_are_accepted() -> None:
    text = (
        "---\ndate: 2026-12-15\n---\n\n## Fixes\nSome highlights:\n\n"
        "- An **Update \\<version\\>** tag.\n  It wraps here.\n"
        "- Guide: <https://example.com/wiki>\n"
    )
    parsed = notes.parse_notes(text)
    fixes = parsed.section("Fixes")
    assert fixes is not None
    assert isinstance(fixes.blocks[0], notes.Paragraph)
    items = fixes.blocks[1]
    assert isinstance(items, notes.BulletList)
    assert items.items[0].text.endswith("It wraps here.")


# ------------------------------------------------------------ check


def test_minor_release_without_notes_fails(tmp_path: Path) -> None:
    found = notes.check("v1.1.0", tmp_path)
    assert len(found) == 1
    assert "1.1.0.md" in found[0]
    assert notes.main(["x", "check", "v1.1.0"], tmp_path) == 1


def test_major_release_without_notes_fails(tmp_path: Path) -> None:
    assert notes.check("v2.0.0", tmp_path)


def test_patch_release_without_notes_passes(tmp_path: Path) -> None:
    assert notes.check("v1.0.1", tmp_path) == []
    assert notes.main(["x", "check", "v1.0.1"], tmp_path) == 0


def test_prerelease_without_notes_passes(tmp_path: Path) -> None:
    assert notes.check("v1.1.0-rc1", tmp_path) == []


def test_patch_release_with_invalid_notes_fails(tmp_path: Path) -> None:
    _write(tmp_path, "1.0.1", VALID.replace("## Fixes", "## Highlights"))
    found = notes.check("v1.0.1", tmp_path)
    assert len(found) == 1
    assert "## Highlights" in found[0]


def test_minor_release_with_valid_notes_passes(tmp_path: Path) -> None:
    _write(tmp_path, "1.1.0", VALID)
    assert notes.check("v1.1.0", tmp_path) == []


def test_bad_tag_fails(tmp_path: Path) -> None:
    assert notes.check("release-1", tmp_path)


def test_committed_notes_files_pass_the_check() -> None:
    for path in sorted((ROOT / "release-notes").glob("*.md")):
        assert notes.check(f"v{path.stem}") == [], path.name


# ------------------------------------------------------------ github


def test_github_body_has_markers_and_unchanged_body(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path, "1.1.0", VALID)
    assert notes.main(["x", "github", "v1.1.0"], tmp_path) == 0
    out = capsys.readouterr().out
    assert out.startswith(notes.MARKER_START + "\n## New\n")
    assert out.endswith(
        "- Your library carries over as is.\n" + notes.MARKER_END + "\n"
    )
    assert "date:" not in out


def test_github_body_is_empty_without_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert notes.main(["x", "github", "v1.0.1"], tmp_path) == 0
    assert capsys.readouterr().out == ""


def test_github_body_fails_on_invalid_notes(tmp_path: Path) -> None:
    _write(tmp_path, "1.0.1", "no front matter\n")
    assert notes.main(["x", "github", "v1.0.1"], tmp_path) == 1


# ------------------------------------------------------------ forum

FORUM_GOLDEN = """[B][SIZE=5]wLib 1.1.0[/SIZE][/B]

[B]Download:[/B] [URL]https://github.com/kirin-3/wLib/releases/tag/v1.1.0[/URL]

[B][SIZE=4]✨ New[/SIZE][/B]

[B]Discover tab[/B]
[LIST]
[*]Browse the whole catalog. [B]Wishlist[/B] with Undo.
[*]Open [ICODE]Settings > Advanced[/ICODE] and read [URL=https://example.com/guide]the guide[/URL].
[/LIST]

[B]Storage tab[/B]
[LIST]
[*]See how much space games use.
[LIST]
[*]Per category.
[*]Per game.
[/LIST]
[/LIST]

[B][SIZE=4]🛠 Fixes and improvements[/SIZE][/B]
[SPOILER="Fixes and improvements"]
[LIST]
[*][B]Sync:[/B] a local change can no longer get lost.
[*]Folder names like Game_v0.5_compressed work.
[/LIST]
[/SPOILER]

[B][SIZE=4]Updating[/SIZE][/B]
[LIST]
[*]Your library carries over as is.
[/LIST]

Do you like wLib? [URL='https://f95zone.to/threads/288927/reviews/']Write a review[/URL] to help other people find it.
"""


def test_forum_post_matches_golden(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path, "1.1.0", VALID)
    assert notes.main(["x", "forum", "1.1.0"], tmp_path) == 0
    assert capsys.readouterr().out == FORUM_GOLDEN


def test_lewdcorner_post_has_no_review_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path, "1.1.0", VALID)
    assert notes.main(["x", "lewdcorner", "1.1.0"], tmp_path) == 0
    out = capsys.readouterr().out
    assert out == FORUM_GOLDEN.replace("\n" + notes.REVIEW_LINE + "\n", "")


def test_forum_post_unescapes_and_autolinks() -> None:
    text = (
        "---\ndate: 2026-12-15\n---\n\n## New\n"
        "- An **Update \\<version\\>** tag. Guide: <https://example.com/wiki>\n"
    )
    post = notes.forum_post("1.1.0", notes.parse_notes(text))
    assert "[B]Update <version>[/B]" in post
    assert "[URL]https://example.com/wiki[/URL]" in post


def test_forum_needs_a_notes_file(tmp_path: Path) -> None:
    assert notes.main(["x", "forum", "1.0.1"], tmp_path) == 1


# ------------------------------------------------------------ discord


def test_discord_post_has_one_line_per_feature(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path, "1.1.0", VALID)
    assert notes.main(["x", "discord", "v1.1.0"], tmp_path) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "# wLib 1.1.0\n\n"
        "## ✨ New\n"
        "- **Discover tab**: Browse the whole catalog.\n"
        "- **Storage tab**: See how much space games use.\n\n"
        "## 🛠 Fixes\n- 2 fixes.\n\n"
        "Download and full notes: <https://github.com/kirin-3/wLib/releases/tag/v1.1.0>\n"
    )
    assert captured.err == ""


def test_discord_post_falls_back_to_new_bullets() -> None:
    text = "---\ndate: 2026-12-15\n---\n\n## New\n- One **thing**.\n- Two.\n"
    post = notes.discord_post("1.1.0", notes.parse_notes(text))
    assert "## ✨ New\n- One **thing**.\n- Two.\n" in post
    assert "Fixes" not in post


def _discord(body: str) -> str:
    text = f"---\ndate: 2026-12-15\n---\n\n{body}"
    return notes.discord_post("1.1.0", notes.parse_notes(text))


def test_discord_post_uses_the_paragraph_under_a_heading() -> None:
    post = _discord("## New\n### Mods\nTurn mods on and off. More.\n\n- Detail.\n")
    assert "- **Mods**: Turn mods on and off.\n" in post
    assert "Detail" not in post


@pytest.mark.parametrize(
    ("bullet", "line"),
    [
        ("Use **A. B** now. More.", "Use *A. B* now."),
        ("Open `a. B` first. More.", "Open `a. B` first."),
        ("Sites, e.g. Steam, work. More.", "Sites, e.g. Steam, work."),
        ("It asks first. wLib saves.", "It asks first."),
        ("Read [the guide](https://example.com/a). More.", "Read the guide."),
        ("Names like Game_v0.5_x work.", "Names like Game\\_v0.5\\_x work."),
    ],
)
def test_discord_line_is_the_first_sentence(bullet: str, line: str) -> None:
    assert f"- **Group**: {line}\n" in _discord(f"## New\n### Group\n- {bullet}\n")


def test_discord_fixes_are_one_line_with_their_groups() -> None:
    post = _discord("## Fixes\n### Library\n- a\n- b\n\n### Downloads\n- c\n")
    assert "## 🛠 Fixes\n- 3 fixes: Library, Downloads.\n" in post
    assert "- 1 fix.\n" in _discord("## Fixes\n- a\n")


def test_discord_post_drops_the_longest_sentences_to_fit() -> None:
    groups = "".join(f"### Group {i}\n- {'x' * (100 + i)}.\n\n" for i in range(40))
    post = _discord(f"## New\n{groups}")
    assert 3800 < len(post) <= notes.DISCORD_LIMIT
    assert "- **Group 0**: x" in post
    assert "- **Group 39**\n" in post


def test_discord_post_warns_when_it_cannot_fit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bullets = "".join(f"- Item {i} " + "x" * 60 + "\n" for i in range(80))
    _write(tmp_path, "1.1.0", f"---\ndate: 2026-12-15\n---\n\n## New\n{bullets}")
    assert notes.main(["x", "discord", "1.1.0"], tmp_path) == 0
    captured = capsys.readouterr()
    assert len(captured.out) > 4000
    assert "4000" in captured.err


def test_posts_use_the_newest_stable_notes_without_a_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for version in ("1.9.0", "1.10.0", "2.0.0-rc1"):
        _write(tmp_path, version, VALID)
    assert notes.main(["x", "discord"], tmp_path) == 0
    assert capsys.readouterr().out.startswith("# wLib 1.10.0\n")
    assert notes.main(["x", "check"], tmp_path) == 2
    assert notes.main(["x", "github"], tmp_path) == 2


def test_posts_without_any_notes_file_fail(tmp_path: Path) -> None:
    assert notes.main(["x", "discord"], tmp_path) == 1


def test_discord_post_makes_no_network_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    _write(tmp_path, "1.1.0", VALID)
    assert notes.main(["x", "discord", "1.1.0"], tmp_path) == 0
