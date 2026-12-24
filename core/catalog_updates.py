# SPDX-License-Identifier: GPL-3.0-or-later
"""Newer versions of library games in the installed game catalog.

`compare_library()` compares the catalog's F95Zone and LewdCorner versions
with the known ones and stores the newer ones. It reads only the catalog and
the library: no request, no library data sent. It is not a check: it writes no
check time, no thread state and no other detail.

A wrong update is worse than a late one, so in doubt it does nothing and the
next full check decides (change find-updates-from-catalog, design D2).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field

from core import database, game_lookup, lewdcorner
from core.f95zone import extract_thread_id
from core.versions import actionable_remote_version, compare_versions

logger = logging.getLogger(__name__)

SITES: tuple[lewdcorner.Site, ...] = ("f95", "lc")


def usable_entry(entry: Mapping[str, object]) -> bool:
    """Whether the version of an F95 or LC catalog entry counts: the builder
    read the thread itself, and the text names a version. The catalog readers
    leave removed threads out."""
    return lewdcorner.usable_catalog_entry(entry) and actionable_remote_version(
        entry.get("version")
    )


def is_newer(
    version: str, version_at: str, known: object, known_at: object = ""
) -> bool:
    """Whether the catalog's version replaces the known one of the same site.

    The thread dates decide, so a developer's correction to a lower number is
    not undone by an older catalog. Without both dates only a higher number
    counts. The same or a lower version never does.
    """
    if not actionable_remote_version(known):
        return True
    order = compare_versions(version, known)
    if order in (0, -1):
        return False
    dates = database.compare_iso_moments(version_at, str(known_at or ""))
    return order == 1 if dates is None else dates == 1


@dataclass(frozen=True)
class CatalogVersion:
    """The version of one thread in the catalog."""

    site: lewdcorner.Site
    url: str
    version: str
    at: str

    def newer_than(self, game: Mapping[str, object]) -> bool:
        """Whether it is newer than what the game's row holds for the site."""
        known = game.get(f"{self.site}_latest_version")
        known_at = game.get(f"{self.site}_latest_at")
        if not actionable_remote_version(known) and not game.get("latest_site"):
            # From an older wLib that did not store the versions per site.
            known, known_at = game.get("latest_version"), ""
        return is_newer(self.version, self.at, known, known_at)


@dataclass(frozen=True)
class CatalogUpdates:
    """What one comparison stored."""

    # One row for each changed game, in the shape of an update check.
    results: list[dict[str, object]] = field(
        default_factory=lambda: list[dict[str, object]]()
    )
    # The games with a new update, for the notification.
    new_updates: list[str] = field(default_factory=lambda: list[str]())


def _thread_id(game: Mapping[str, object], site: lewdcorner.Site) -> str:
    from core.sources.identity import uses_source

    if not uses_source(game, site):
        return ""
    url = game.get(f"{site}_url")
    return lewdcorner.extract_thread_id(url) if site == "lc" else extract_thread_id(url)


def _newer_versions() -> list[tuple[dict[str, object], list[CatalogVersion]]]:
    """The games with a newer version in the catalog, and those versions."""
    games = [
        game for game in database.get_all_games() if not database.updates_muted(game)
    ]
    threads = {site: [_thread_id(game, site) for game in games] for site in SITES}
    with game_lookup.catalog_read_batch():
        entries = {
            "f95": game_lookup.f95_thread_entries(threads["f95"]),
            "lc": game_lookup.lc_thread_entries(threads["lc"]),
        }
    found: list[tuple[dict[str, object], list[CatalogVersion]]] = []
    for index, game in enumerate(games):
        newer: list[CatalogVersion] = []
        for site in SITES:
            entry = entries[site].get(threads[site][index], {})
            if not usable_entry(entry):
                continue
            version = CatalogVersion(
                site,
                str(game[f"{site}_url"]),
                str(entry["version"]).strip(),
                lewdcorner.timestamp_iso(entry.get("ts")),
            )
            if version.newer_than(game):
                newer.append(version)
        if newer:
            found.append((game, newer))
    return found


def compare_library() -> CatalogUpdates:
    """Store the catalog's newer versions of the library's games.

    Leaves out archived games, games with update checks off, and threads that
    are turned off in Settings or for the game. The caller keeps it apart from
    a running update check.
    """
    from core.sources.f95_checks import version_check_fields
    from core.sources.tracking import (
        check_baseline,
        finalize_check_results,
        new_update_titles,
    )

    found = _newer_versions()
    if not found:
        return CatalogUpdates()
    baseline = check_baseline([game for game, _ in found])
    results: list[dict[str, object]] = []
    try:
        for game, versions in found:
            game_id = int(str(game["id"]))
            current: Mapping[str, object] | None = None
            for version in versions:
                # The rule again, on the row as it is now: another check can
                # have stored a version since the library was read.
                stored = database.store_thread_update(
                    game_id,
                    version.site,
                    version.url,
                    (version.version, version.at),
                    only_if=version.newer_than,
                )
                if stored is not None:
                    current = stored[0]
            if current is not None:
                results.append(
                    {
                        "id": game_id,
                        "title": str(current.get("title") or ""),
                        **version_check_fields(
                            current, str(current.get("latest_version") or "")
                        ),
                        "error": "",
                    }
                )
    except sqlite3.Error:
        # What is stored already is still shown and announced; the next
        # comparison finds the rest.
        logger.warning("The catalog comparison stopped early", exc_info=True)
    events = finalize_check_results(results, baseline)
    return CatalogUpdates(results, new_update_titles(results, baseline, events))
