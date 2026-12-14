# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for ID-only orphan attachment pruning during Api.__init__."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core import database, game_attachments
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)


def test_api_startup_prunes_orphan_attachments_without_reading_all_games(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database.init_db()
    database.update_settings(
        {
            SOURCES_RESOLVED_ONCE_SETTING: "1",
            SOURCE_TAGS_MERGED_ONCE_SETTING: "1",
        }
    )
    kept_id = database.add_game(title="Kept Game", exe_path="/games/kept/game.sh")
    assert kept_id is not None
    orphan_id = kept_id + 999

    kept_dir = Path(game_attachments.attachments_dir(kept_id))
    kept_dir.mkdir(parents=True, exist_ok=True)
    kept_file = kept_dir / "guide.txt"
    _ = kept_file.write_text("keep me", encoding="utf-8")

    orphan_dir = Path(game_attachments.attachments_dir(orphan_id))
    orphan_dir.mkdir(parents=True, exist_ok=True)
    orphan_file = orphan_dir / "stale.txt"
    _ = orphan_file.write_text("delete me", encoding="utf-8")

    assert database.get_all_game_ids() == {kept_id}

    def fail_get_all_games() -> list[dict[str, object]]:
        raise AssertionError("get_all_games must not be called during Api() start")

    monkeypatch.setattr(database, "get_all_games", fail_get_all_games)

    _ = Api()

    assert kept_file.exists()
    assert not orphan_file.exists()
    assert not os.path.exists(orphan_dir)
