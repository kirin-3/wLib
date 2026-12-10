# SPDX-License-Identifier: GPL-3.0-or-later
"""Live reads must be eligible for resolution as soon as their values arrive."""

from typing import cast
from unittest.mock import Mock

import pytest

from core import database, steam_store, vndb
from core.api_mixins.base import ApiBase, UpdateCheckSink
from core.sources.base import CheckOptions, CheckProgress, SourceValues
from core.sources.checkers import LiveValuesChecker, SteamChecker, VndbChecker
from core.sources.service import resolve_games


def _game_and_checker(site: str) -> tuple[int, str, LiveValuesChecker]:
    database.init_db()
    database.update_setting("catalog_enabled", "0")
    game_id = database.add_game("Before", "")
    assert game_id is not None
    external_id = "v17" if site == "vndb" else "339800"
    url = (
        f"https://vndb.org/{external_id}"
        if site == "vndb"
        else f"https://store.steampowered.com/app/{external_id}/"
    )
    database.replace_game_links(game_id, "user", [{"url": url}])
    checker = VndbChecker() if site == "vndb" else SteamChecker()
    return game_id, external_id, checker


def _run(checker: LiveValuesChecker, game_id: int, sink: UpdateCheckSink) -> None:
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = database.get_game_links(game_id)
    _ = checker.run(
        checker.select([game], catalog_enabled=False),
        sink,
        CheckOptions(
            game_ids=None,
            lc_enabled=False,
            catalog_enabled=False,
            refresh_info=False,
            automatic=False,
        ),
    )


@pytest.mark.parametrize("site", ["vndb", "steam"])
def test_first_live_values_resolve_immediately_with_catalog_off(
    site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    game_id, external_id, checker = _game_and_checker(site)
    values: SourceValues = {"developer": "Live studio", "overview": "Live overview"}
    read = Mock(
        return_value=(
            vndb.VnReads(found={external_id: vndb.VnRead(values, (), None)})
            if site == "vndb"
            else steam_store.AppReads(
                found={external_id: steam_store.AppRead(values, ())}
            )
        )
    )
    monkeypatch.setattr(checker, "read", read)
    # Deterministically run the resolver before record_values() returns.
    enqueue = Mock(side_effect=resolve_games)
    api = cast(ApiBase, Mock(source_resolver=Mock(enqueue=enqueue)))
    sink = UpdateCheckSink(
        api, cast(CheckProgress, Mock(is_cancelled=Mock(return_value=False)))
    )

    _run(checker, game_id, sink)

    enqueue.assert_called_once_with([game_id])
    game = database.get_game(game_id)
    assert game is not None
    assert game["developer"] == "Live studio"
    assert game["overview"] == "Live overview"
    assert database.get_game_source_states([game_id])[game_id][site]["live_at"]
    # A bulk check will not enqueue another resolve within the read interval.
    _run(checker, game_id, sink)
    read.assert_called_once()
    enqueue.assert_called_once()


@pytest.mark.parametrize("site", ["vndb", "steam"])
def test_failed_live_read_is_not_marked_and_can_be_retried(
    site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    game_id, external_id, checker = _game_and_checker(site)
    read = Mock(
        return_value=(
            vndb.VnReads(failed={external_id})
            if site == "vndb"
            else steam_store.AppReads(failed={external_id})
        )
    )
    monkeypatch.setattr(checker, "read", read)
    enqueue = Mock()
    api = cast(ApiBase, Mock(source_resolver=Mock(enqueue=enqueue)))
    sink = UpdateCheckSink(
        api, cast(CheckProgress, Mock(is_cancelled=Mock(return_value=False)))
    )

    _run(checker, game_id, sink)
    _run(checker, game_id, sink)

    row = database.get_game_source_states([game_id]).get(game_id, {}).get(site, {})
    assert not row.get("live_at")
    assert read.call_count == 2
    enqueue.assert_not_called()
