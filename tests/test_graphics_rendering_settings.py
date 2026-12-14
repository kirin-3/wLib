# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest

from core import library_backup
from core.api import Api
from core.database import GENERAL_SETTINGS_KEYS, get_setting, update_setting
from core.render_mode import GRAPHICS_FALLBACK_SETTING, GRAPHICS_RENDERING_SETTING

FALLBACK = {
    "at": "2026-12-14T10:00:00Z",
    "reason": "qt-message",
    "message": "Failed to create RHI",
}


def test_defaults_are_automatic_without_a_fallback() -> None:
    settings = Api().get_settings()
    assert settings[GRAPHICS_RENDERING_SETTING] == "auto"
    assert settings[GRAPHICS_FALLBACK_SETTING] is None


@pytest.mark.parametrize("value", ["auto", "software"])
def test_valid_choices_save(value: str) -> None:
    api = Api()
    assert api.save_settings({GRAPHICS_RENDERING_SETTING: value})["success"] is True
    assert get_setting(GRAPHICS_RENDERING_SETTING) == value
    assert api.get_settings()[GRAPHICS_RENDERING_SETTING] == value


@pytest.mark.parametrize(
    "value", ["", "Software", "gpu", "vulkan", True, None, 1, ["software"]]
)
def test_other_values_are_refused(value: object) -> None:
    api = Api()
    update_setting(GRAPHICS_RENDERING_SETTING, "software")
    result = api.save_settings({GRAPHICS_RENDERING_SETTING: value})
    assert result["success"] is False
    assert result["field"] == GRAPHICS_RENDERING_SETTING
    assert get_setting(GRAPHICS_RENDERING_SETTING) == "software"


def test_stored_fallback_is_returned_and_automatic_clears_it() -> None:
    api = Api()
    update_setting(GRAPHICS_RENDERING_SETTING, "software")
    update_setting(GRAPHICS_FALLBACK_SETTING, json.dumps(FALLBACK))
    settings = api.get_settings()
    assert settings[GRAPHICS_RENDERING_SETTING] == "software"
    assert settings[GRAPHICS_FALLBACK_SETTING] == FALLBACK
    # Saving Software again keeps the record.
    assert (
        api.save_settings({GRAPHICS_RENDERING_SETTING: "software"})["success"] is True
    )
    assert api.get_settings()[GRAPHICS_FALLBACK_SETTING] == FALLBACK
    assert api.save_settings({GRAPHICS_RENDERING_SETTING: "auto"})["success"] is True
    assert get_setting(GRAPHICS_FALLBACK_SETTING) == ""
    assert api.get_settings()[GRAPHICS_FALLBACK_SETTING] is None


def test_fallback_cannot_be_written_from_the_ui() -> None:
    api = Api()
    _ = api.save_settings({GRAPHICS_FALLBACK_SETTING: json.dumps(FALLBACK)})
    assert not get_setting(GRAPHICS_FALLBACK_SETTING)


def test_rendering_settings_are_device_local() -> None:
    api = Api()
    assert (
        api.save_settings({GRAPHICS_RENDERING_SETTING: "software"})["success"] is True
    )
    update_setting(GRAPHICS_FALLBACK_SETTING, json.dumps(FALLBACK))
    for key in (GRAPHICS_RENDERING_SETTING, GRAPHICS_FALLBACK_SETTING):
        assert key not in GENERAL_SETTINGS_KEYS
        assert key not in library_backup.PATH_SETTINGS_KEYS
    backup = library_backup.build_library_backup(
        {
            "sections": [
                library_backup.SECTION_SETTINGS_GENERAL,
                library_backup.SECTION_SETTINGS_PATHS,
            ]
        }
    )
    sync = library_backup.build_sync_backup("2026-12-15T10:00:00", "device-a")
    text = json.dumps(backup) + json.dumps(sync)
    assert "settings" in backup
    for value in (
        GRAPHICS_RENDERING_SETTING,
        GRAPHICS_FALLBACK_SETTING,
        "Failed to create RHI",
    ):
        assert value not in text
