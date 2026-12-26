# SPDX-License-Identifier: GPL-3.0-or-later
"""get_games(known) leaves out a list that the page already has."""

from __future__ import annotations

from core import database
from core.api import Api


def test_an_unchanged_list_is_not_sent_again():
    database.init_db()
    game_id = database.add_game("Alpha", "/games/alpha/Alpha.exe")
    assert game_id is not None
    api = Api()
    first = api.get_games("")
    assert first["games"] == api.get_games()
    revision = first["revision"]
    assert api.get_games(revision) == {"revision": revision}

    database.update_game(game_id, {"title": "Beta"})
    changed = api.get_games(revision)
    assert changed["revision"] != revision
    assert [game["title"] for game in changed["games"]] == ["Beta"]
