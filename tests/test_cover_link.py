# SPDX-License-Identifier: GPL-3.0-or-later
"""The cover link field takes a web link, nothing, or the path of an image."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from core import database, game_covers, native_drop
from core.api import Api
from core.cover_links import web_cover_link

LINK = "https://img.example/Cover.jpg"
OLD_PATH = r"Z:\covers\a.png"
PNG = b"\x89PNG\r\n\x1a\nfixture\x00\x00\x00\x00IEND\xaeB`\x82"


@pytest.fixture(autouse=True)
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    database.init_db()
    native_drop.reset_for_tests()


@pytest.fixture
def api() -> Api:
    return Api()


def new_game(link: str = LINK) -> int:
    game_id = database.add_game("Game", "")
    assert game_id is not None
    # As an older wLib stored it, without a check.
    _ = database.update_game(game_id, {"cover_image_path": link})
    return game_id


def record(game_id: int) -> dict[str, object]:
    game = database.get_game(game_id)
    assert game is not None
    return game


def write(path: Path, data: bytes = PNG) -> str:
    _ = path.write_bytes(data)
    return str(path)


@pytest.mark.parametrize(
    "text, link",
    [
        ("", ""),
        ("  ", ""),
        (" HTTPS://i.imgur.com/Abc.png ", "https://i.imgur.com/Abc.png"),
        ("http://nas.local:8080/a.png", "http://nas.local:8080/a.png"),
        ("i.imgur.com/abc.png", None),
        ("https://", None),
        ("https://[::1/a.png", None),
        ("file:///home/user/a.png", None),
        ("/home/user/a.png", None),
        (OLD_PATH, None),
        (r"\\NAS\covers\a.png", None),
        ("data:image/png;base64,AA", None),
        (None, None),
        (5, None),
    ],
)
def test_what_counts_as_a_cover_link(text: object, link: str | None) -> None:
    assert web_cover_link(text) == link


def test_a_link_is_saved_without_spaces_and_with_a_lower_case_scheme(api: Api) -> None:
    game_id = new_game()
    answer = api.update_game(
        game_id, {"cover_image_path": " HTTPS://i.imgur.com/abc.png "}
    )
    assert answer["success"]
    assert record(game_id)["cover_image_path"] == "https://i.imgur.com/abc.png"
    assert api.update_game(game_id, {"cover_image_path": "  "})["success"]
    assert record(game_id)["cover_image_path"] == ""


@pytest.mark.parametrize("text", ["i.imgur.com/abc.png", OLD_PATH, "/a.png", 5, [LINK]])
def test_other_text_saves_nothing(api: Api, text: object) -> None:
    game_id = new_game()
    answer = api.update_game(game_id, {"cover_image_path": text, "progress": "x"})
    assert answer["error_code"] == "invalid_cover_link" and answer["error"]
    assert record(game_id)["cover_image_path"] == LINK
    assert not record(game_id)["progress"]


def test_an_old_path_does_not_block_other_fields(api: Api) -> None:
    game_id = new_game(OLD_PATH)
    fields = {"cover_image_path": OLD_PATH, "developer": "Studio"}
    assert api.update_game(game_id, fields)["success"]
    assert record(game_id)["developer"] == "Studio"
    assert record(game_id)["cover_image_path"] == OLD_PATH


def test_a_source_undo_puts_an_old_path_back(api: Api) -> None:
    game_id = new_game()
    answer = api.update_game(
        game_id,
        {
            "cover_image_path": OLD_PATH,
            "thread_details_baseline": json.dumps({"cover_image_path": LINK}),
        },
    )
    assert answer["success"]
    assert record(game_id)["cover_image_path"] == OLD_PATH


def test_a_new_game_keeps_only_a_link(api: Api) -> None:
    # The extension and the installs use add_game() too, so text is dropped.
    for number, (text, stored) in enumerate(
        [
            (OLD_PATH, ""),
            ("/covers/a.png", ""),
            (" HTTPS://a.example/b.png", "https://a.example/b.png"),
        ]
    ):
        answer = api.add_game(
            title=f"Game {number}", exe_path="", cover_image=text, fetch_metadata=False
        )
        assert answer["success"], answer
        game_id = answer["id"]
        assert isinstance(game_id, int)
        assert record(game_id)["cover_image_path"] == stored


def test_a_typed_path_sets_the_local_cover_and_keeps_the_link(
    api: Api, tmp_path: Path
) -> None:
    game_id = new_game()
    answer = api.set_game_cover_file(game_id, f" {write(tmp_path / 'a b.png')} ")
    assert answer["success"], answer
    game = record(game_id)
    assert game["cover_image_path"] == LINK
    stored = game_covers.cover_path(game["cover_local"])
    assert stored is not None and stored.read_bytes() == PNG


def test_a_path_that_is_no_cover_says_why_and_changes_nothing(
    api: Api, tmp_path: Path
) -> None:
    game_id = new_game()
    answers = [
        api.set_game_cover_file(game_id, str(tmp_path / "missing.png")),
        api.set_game_cover_file(game_id, str(tmp_path / "missing" / "a.png")),
        api.set_game_cover_file(game_id, write(tmp_path / "text.png", b"no image")),
        api.set_game_cover_file(game_id, str(tmp_path)),
    ]
    assert [answer["error_code"] for answer in answers] == ["invalid_cover_file"] * 4
    assert answers[0]["error"] == answers[1]["error"] == "The file was not found."
    assert "supported image" in str(answers[2]["error"])
    assert "Errno" not in "".join(str(answer["error"]) for answer in answers)
    assert not record(game_id)["cover_local"]
    assert record(game_id)["cover_image_path"] == LINK


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs POSIX permissions",
)
def test_a_file_without_permission_says_so(api: Api, tmp_path: Path) -> None:
    locked = tmp_path / "locked.png"
    _ = write(locked)
    locked.chmod(0)
    answer = api.set_game_cover_file(new_game(), str(locked))
    assert str(answer["error"]).startswith("wLib cannot read this file.")


def test_a_path_for_a_new_game_becomes_its_local_cover(
    api: Api, tmp_path: Path
) -> None:
    staged = api.stage_draft_cover(f" {write(tmp_path / 'cover.png')} ")
    assert staged["success"], staged
    answer = api.add_game(
        title="New",
        exe_path="",
        dropped_cover_stage=staged["stage_id"],
        fetch_metadata=False,
    )
    assert answer["success"] and not answer.get("cover_error")
    game_id = answer["id"]
    assert isinstance(game_id, int)
    assert record(game_id)["cover_local"]


def test_a_bad_path_for_a_new_game_is_refused(api: Api, tmp_path: Path) -> None:
    for path in ("", "cover.png", 5, str(tmp_path / "missing.png"), str(tmp_path)):
        answer = api.stage_draft_cover(path)
        assert answer["error_code"] == "drop_bad_image" and answer["error"], path
        assert "stage_id" not in answer and "Errno" not in str(answer["error"])


def test_a_link_with_a_temporary_key_says_so(api: Api) -> None:
    game_id = new_game()
    key = "https://cloud.example/a.png?token=abc"
    assert api.update_game(game_id, {"cover_image_path": key})["cover_link_temporary"]
    assert record(game_id)["cover_image_path"] == key

    def shown() -> dict[str, object]:
        games = api.get_games_by_ids([game_id])["games"]
        assert isinstance(games, list)
        return games[0]

    assert shown()["cover_link_temporary"] is True
    answer = api.update_game(game_id, {"cover_image_path": LINK})
    assert answer["cover_link_temporary"] is False
    assert "cover_link_temporary" not in shown()
    # A change of another field says nothing about the link.
    assert "cover_link_temporary" not in api.update_game(game_id, {"progress": "x"})
