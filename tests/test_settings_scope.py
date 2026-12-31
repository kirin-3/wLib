# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Synced" and "This device" markers on the Settings page must be true.

`ui/src/utils/settingsScope.json` says where each Settings row is kept. Library
sync carries exactly `GENERAL_SETTINGS_KEYS`; path settings go into a backup file
but never into sync, so their rows say "This device".
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import TypedDict

from core import database, library_backup

ROOT = Path(__file__).resolve().parents[1]
SCOPES = ROOT / "ui" / "src" / "utils" / "settingsScope.json"

# Synced, but set on another page or by wLib itself.
SYNCED_ELSEWHERE = {
    "auto_update_check_frequency",  # Updates → Update settings
    "auto_update_check",  # the form of it that older versions know
    "update_notifications",  # Updates → Update settings
    "tag_colors",  # Library filters and Game details
    "discover_hidden",  # Discover → Hidden list
    "discover_saved_searches",  # Discover → saved searches
    "discover_taste",  # Discover → For you → Your taste
    "discover_seen_until",  # Discover → New games → Mark all as seen
    "lc_plus",  # the old form of lc_plus_mode
    "f95_list_tag_colors_seeded",
    "onboarding",
}
# In the settings payload, but not a row of the Settings page.
NOT_ON_THE_PAGE = {
    "custom_play_statuses_known",  # sent beside custom_play_statuses
    "update_notifications",
    "torrent_export_warning_accepted",  # the download picker
    "whats_new_seen_version",
    "language_notice_seen",
}


class Row(TypedDict, total=False):
    scope: str
    keys: list[str]
    kept: str


def rows() -> Iterator[tuple[str, Row]]:
    sections = json.loads(SCOPES.read_text(encoding="utf-8"))
    for section in sections.values():
        yield from section["rows"].items()
        for group in section.get("groups", {}).values():
            yield from group["rows"].items()


def test_each_row_marker_agrees_with_what_sync_carries():
    assert set(library_backup.SYNC_SECTIONS) & {
        library_backup.SECTION_SETTINGS_GENERAL,
        library_backup.SECTION_SETTINGS_PATHS,
    } == {library_backup.SECTION_SETTINGS_GENERAL}
    synced = set(database.GENERAL_SETTINGS_KEYS)
    for name, row in rows():
        keys = row.get("keys", [])
        assert keys or row.get("kept"), f"{name}: say where this row is kept"
        # A row that mixes both kinds cannot carry one marker.
        kinds = {"synced" if key in synced else "device" for key in keys}
        assert kinds <= {row["scope"]}, f"{name}: {keys} are {kinds}"
        if not keys:
            assert row["scope"] == "device", f"{name}: only settings keys sync"


def test_the_game_sandbox_switch_does_not_sync():
    # "Existing games" writes this column, and its row says "This device".
    assert "sandbox_enabled" not in database.SYNC_GAME_COLUMNS


def test_every_synced_setting_has_a_row_or_a_reason():
    on_page = {key for _name, row in rows() for key in row.get("keys", [])}
    assert set(database.GENERAL_SETTINGS_KEYS) - on_page == SYNCED_ELSEWHERE


def test_every_key_is_a_real_setting_and_every_saved_key_has_a_row():
    on_page = {key for _name, row in rows() for key in row.get("keys", [])}
    code = "\n".join(
        path.read_text(encoding="utf-8") for path in (ROOT / "core").rglob("*.py")
    )
    unknown = {key for key in on_page if f'"{key}"' not in code}
    assert not unknown

    api = (ROOT / "ui" / "src" / "services" / "api.ts").read_text(encoding="utf-8")
    payload = api.split("export interface SettingsPayload", 1)[1].split("\n}", 1)[0]
    saved = set(re.findall(r"^  (\w+)\?:", payload, re.MULTILINE))
    assert len(saved) > 50
    assert saved - on_page == NOT_ON_THE_PAGE
