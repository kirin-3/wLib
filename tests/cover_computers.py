# SPDX-License-Identifier: GPL-3.0-or-later
"""Computers with their own data folders, for the sync of own covers."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

from core import database, game_covers
from core.own_covers import OwnCover
from tests.test_play_history_sync import Computer


def png(content: str) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + content.encode("utf-8")


class CoverComputer(Computer):
    """Like `Computer`, with a data folder and so cover files of its own."""

    def __init__(
        self, root: Path, name: str, folder: Path, monkeypatch, *, share: bool = True
    ) -> None:
        self.files = root / f"{name}-files"
        self.files.mkdir()
        super().__init__(root, name, folder, monkeypatch)
        self.share(share)

    def use(self) -> CoverComputer:
        self.patch.setattr(database, "DATA_DIR", str(self.path.parent))
        _ = super().use()
        return self

    def sync(self, choice: str | None = None) -> str:
        state = super().sync(choice)
        # The pictures move in a thread, and it reads the database of this computer.
        assert self.manager.covers.wait(20)
        return state

    def share(self, on: bool) -> None:
        self.use()
        database.update_setting(database.SYNC_OWN_COVERS_SETTING, "true" if on else "")

    def number(self, title: str = "Game") -> int:
        return int(str(self.game(title)["id"]))

    def set_cover(self, content: str, title: str = "Game") -> None:
        file = self.files / "picked.png"
        _ = file.write_bytes(png(content))
        _ = game_covers.set_cover(self.number(title), str(file))

    def clear_cover(self, title: str = "Game") -> None:
        game_covers.clear_cover(self.number(title))

    def known(self, title: str = "Game") -> OwnCover | None:
        number = self.number(title)
        with closing(database.get_connection()) as conn:
            return database.get_own_cover(conn, number)

    def shown(self, title: str = "Game") -> bytes | None:
        """The content of the local cover that the game shows."""
        found = game_covers.cover_file(self.game(title)["cover_local"])
        return found[0].read_bytes() if found else None

    def changed(self) -> bool:
        self.use()
        return self.manager.local_changed()


def document(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def references(path: Path) -> dict[str, object]:
    """What the sync file says about the cover of each game, by title."""
    return {
        game["metadata"]["title"]: game.get("own_cover")
        for game in document(path)["games"]
    }


def without_references(path: Path, device: str = "old", *, at: str = "") -> None:
    """The file as an older wLib writes it again, with a later change time."""
    content = document(path)
    for game in content["games"]:
        _ = game.pop("own_cover", None)
    content["sync"]["device"] = device
    if at:
        content["sync"]["modified_at"] = at
    _ = path.write_text(json.dumps(content), encoding="utf-8")
