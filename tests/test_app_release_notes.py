# SPDX-License-Identifier: GPL-3.0-or-later
"""App release check (release notes per newer release) and the seen-version setting."""

import io
import json
from urllib.error import URLError

import pytest

from core import library_backup
from core.api import Api
from core.api_mixins import settings as settings_mixin
from core.api_mixins.settings import (
    RELEASE_NOTES_END,
    RELEASE_NOTES_START,
    WHATS_NEW_SEEN_SETTING,
    release_notes_part,
)
from core.database import GENERAL_SETTINGS_KEYS, get_setting

COMMITS = "<details><summary>Commits</summary>\n\n- fix: thing (abc123)\n</details>"


def _body(notes: str | None) -> str:
    downloads = "## Downloads\n\n- Linux: AppImage\n\n## License\n\nGPL"
    if notes is None:
        return f"## Changes\n\n- fix: thing\n\n{downloads}"
    return f"{RELEASE_NOTES_START}\n{notes}\n{RELEASE_NOTES_END}\n\n{COMMITS}\n\n{downloads}"


def _release(
    tag: str,
    notes: str | None = None,
    *,
    draft: bool = False,
    prerelease: bool = False,
) -> dict[str, object]:
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "published_at": "2026-12-15T10:00:00Z",
        "html_url": f"https://github.com/kirin-3/wLib/releases/tag/{tag}",
        "body": _body(notes),
        "assets": [{"name": f"wLib-{tag}.AppImage", "browser_download_url": "u"}],
    }


@pytest.fixture
def api_with_releases(monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []
    state: dict[str, object] = {"payload": []}

    class FakeResponse(io.BytesIO):
        status = 200

    def fake_urlopen(request, timeout=0):
        _ = timeout
        calls.append(request.full_url)
        payload = state["payload"]
        if isinstance(payload, Exception):
            raise payload
        return FakeResponse(json.dumps(payload).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr(settings_mixin, "APP_VERSION", "1.0.0")

    def make(payload: object) -> tuple[Api, list[str]]:
        state["payload"] = payload
        return Api(), calls

    return make


def test_notes_present_newest_first_without_commits(api_with_releases) -> None:
    api, calls = api_with_releases(
        [
            _release("v1.1.0", "## New\n- Discover tab"),
            _release("v1.2.0", "## New\n- Storage tab"),
            _release("v1.0.0", "## New\n- Old"),
            _release("v0.9.0", "## New\n- Older"),
        ]
    )
    result = api.check_app_updates()
    assert calls == ["https://api.github.com/repos/kirin-3/wLib/releases?per_page=30"]
    assert result["success"] is True
    assert result["version"] == "v1.2.0"
    assert result["current_version"] == "v1.0.0"
    assert result["notes"] == "## New\n- Storage tab"
    assert "changelog" not in result
    assert result["newer_releases"] == [
        {
            "version": "v1.2.0",
            "date": "2026-12-15",
            "url": "https://github.com/kirin-3/wLib/releases/tag/v1.2.0",
            "notes": "## New\n- Storage tab",
        },
        {
            "version": "v1.1.0",
            "date": "2026-12-15",
            "url": "https://github.com/kirin-3/wLib/releases/tag/v1.1.0",
            "notes": "## New\n- Discover tab",
        },
    ]
    text = json.dumps(result)
    assert "Commits" not in text
    assert "Downloads" not in text
    assert result["assets"] == [{"name": "wLib-v1.2.0.AppImage", "url": "u", "size": 0}]
    assert result["update_method"] == "release-page"


def test_release_without_markers_has_no_notes(api_with_releases) -> None:
    api, _calls = api_with_releases(
        [_release("v1.0.1"), _release("v1.1.0", "## New\n- x")]
    )
    result = api.check_app_updates()
    assert result["version"] == "v1.1.0"
    assert [r["version"] for r in result["newer_releases"]] == ["v1.1.0"]

    api, _calls = api_with_releases([_release("v1.0.1")])
    result = api.check_app_updates()
    assert result["version"] == "v1.0.1"
    assert result["notes"] == ""
    assert result["newer_releases"] == []


def test_prerelease_and_suffixed_tags_are_skipped(api_with_releases) -> None:
    api, _calls = api_with_releases(
        [
            _release("v1.2.0-rc1", "## New\n- rc"),
            _release("v1.3.0", "## New\n- flagged", prerelease=True),
            _release("v1.1.0", "## New\n- stable"),
        ]
    )
    result = api.check_app_updates()
    assert result["version"] == "v1.1.0"
    assert [r["version"] for r in result["newer_releases"]] == ["v1.1.0"]


def test_drafts_are_skipped(api_with_releases) -> None:
    api, _calls = api_with_releases(
        [
            _release("v2.0.0", "## New\n- draft", draft=True),
            _release("v1.0.0", "## New\n- current"),
        ]
    )
    result = api.check_app_updates()
    assert result["version"] == "v1.0.0"
    assert result["newer_releases"] == []


def test_network_error_returns_failure_and_retries(api_with_releases) -> None:
    api, calls = api_with_releases(URLError("offline"))
    result = api.check_app_updates()
    assert result["success"] is False
    assert result["error"]
    assert len(calls) == 1


def test_no_stable_release_is_a_failure(api_with_releases) -> None:
    api, _calls = api_with_releases([_release("v1.0.0-rc1", "## New\n- x")])
    assert api.check_app_updates()["success"] is False


def test_release_notes_part_needs_both_markers() -> None:
    assert release_notes_part(f"{RELEASE_NOTES_START}\nA\n{RELEASE_NOTES_END}") == "A"
    assert release_notes_part(f"{RELEASE_NOTES_START}\nA") == ""
    assert release_notes_part("## Changes\n- x") == ""


# ------------------------------------------------------------ seen version


def test_seen_version_saves_and_returns() -> None:
    api = Api()
    assert api.get_settings()[WHATS_NEW_SEEN_SETTING] == ""
    assert api.save_settings({WHATS_NEW_SEEN_SETTING: " v1.1.0 "})["success"] is True
    assert get_setting(WHATS_NEW_SEEN_SETTING) == "v1.1.0"
    assert api.get_settings()[WHATS_NEW_SEEN_SETTING] == "v1.1.0"
    failed = api.save_settings({WHATS_NEW_SEEN_SETTING: 3})
    assert failed["success"] is False


def test_seen_version_is_device_local() -> None:
    api = Api()
    assert api.save_settings({WHATS_NEW_SEEN_SETTING: "v1.1.0"})["success"] is True
    assert WHATS_NEW_SEEN_SETTING not in GENERAL_SETTINGS_KEYS
    assert WHATS_NEW_SEEN_SETTING not in library_backup.PATH_SETTINGS_KEYS
    backup = library_backup.build_library_backup(
        {
            "sections": [
                library_backup.SECTION_SETTINGS_GENERAL,
                library_backup.SECTION_SETTINGS_PATHS,
            ]
        }
    )
    assert "settings" in backup
    assert WHATS_NEW_SEEN_SETTING not in json.dumps(backup)
    sync = library_backup.build_sync_backup("2026-12-15T10:00:00", "device-a")
    assert WHATS_NEW_SEEN_SETTING not in json.dumps(sync)
