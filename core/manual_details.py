# SPDX-License-Identifier: GPL-3.0-or-later
"""Portable user-authored game details and validation.

These fields are authored by the user and remain distinct from source-owned
observations (`screenshots`, `thread_completed`, `thread_onhold`,
`thread_abandoned`, `rating`, `rating_count`) and play tracking (`play_status`).
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Mapping
from typing import Literal, cast
from urllib.parse import urlsplit

from core.messages import msg

TranslationStatus = Literal[
    "original", "official", "fan", "machine", "partial", "untranslated"
]
DevelopmentStatus = Literal["ongoing", "completed", "on_hold", "abandoned"]

MANUAL_DETAIL_FIELDS: tuple[str, ...] = (
    "publisher",
    "release_date",
    "translation_status",
    "development_status",
    "user_screenshots",
)

TRANSLATION_STATUS_VALUES: tuple[TranslationStatus, ...] = (
    "original",
    "official",
    "fan",
    "machine",
    "partial",
    "untranslated",
)
_TRANSLATION_STATUS_SET = frozenset(TRANSLATION_STATUS_VALUES)

DEVELOPMENT_STATUS_VALUES: tuple[DevelopmentStatus, ...] = (
    "ongoing",
    "completed",
    "on_hold",
    "abandoned",
)
_DEVELOPMENT_STATUS_SET = frozenset(DEVELOPMENT_STATUS_VALUES)

MAX_SHORT_TEXT = 200
MAX_USER_SCREENSHOTS = 50
MAX_URL_CHARS = 2048

_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
# Provider-owned domains only. Shared image hosts cannot identify a provider.
_MEDIA_DOMAINS: dict[str, str] = {
    "f95zone.to": "f95",
    "lewdcorner.com": "lc",
    "dlsite.com": "dlsite",
    "dlsite.jp": "dlsite",
    "vndb.org": "vndb",
    "ryuugames.com": "ryuugames",
    "steampowered.com": "steam",
    "steamstatic.com": "steam",
    "itch.io": "itch",
    "itch.zone": "itch",
    "anime-sharing.com": "animesharing",
}


class ManualDetailError(ValueError):
    """Raised when a user-authored detail fails validation before writing."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


def validate_publisher(value: object) -> str:
    if not isinstance(value, str):
        raise ManualDetailError(
            "invalid_publisher", msg("internal.manual_details.publisher_must_text")
        )
    text = value.strip()
    if len(text) > MAX_SHORT_TEXT:
        raise ManualDetailError(
            "invalid_publisher",
            msg("game.message.publisher_must_at_most_characters", limit=MAX_SHORT_TEXT),
        )
    return text


def validate_release_date(value: object) -> str:
    if not isinstance(value, str):
        raise ManualDetailError(
            "invalid_release_date", msg("game.details.enter_a_valid_date")
        )
    text = value.strip()
    if not text:
        return ""
    match = _ISO_DATE_RE.fullmatch(text)
    if match is None:
        raise ManualDetailError(
            "invalid_release_date", msg("game.details.enter_a_valid_date")
        )
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    try:
        parsed = datetime.date(year, month, day)
    except ValueError as exc:
        raise ManualDetailError(
            "invalid_release_date", msg("game.details.enter_a_real_calendar_date")
        ) from exc
    return parsed.isoformat()


def validate_translation_status(value: object) -> str:
    if not isinstance(value, str):
        raise ManualDetailError(
            "invalid_translation_status",
            msg("internal.manual_details.choose_supported_translation_status"),
        )
    text = value.strip().lower()
    if not text:
        return ""
    if text not in _TRANSLATION_STATUS_SET:
        raise ManualDetailError(
            "invalid_translation_status",
            msg(
                "internal.manual_details.translation_status_must_original_official_fan"
            ),
        )
    return text


def validate_development_status(value: object) -> str:
    if not isinstance(value, str):
        raise ManualDetailError(
            "invalid_development_status",
            msg("internal.manual_details.choose_supported_development_status"),
        )
    text = value.strip().lower()
    if not text:
        return ""
    if text not in _DEVELOPMENT_STATUS_SET:
        raise ManualDetailError(
            "invalid_development_status",
            msg("internal.manual_details.development_status_must_ongoing_completed"),
        )
    return text


def is_valid_web_url(url: str) -> bool:
    if (
        not url
        or len(url) > MAX_URL_CHARS
        or "\\" in url
        or any(ch.isspace() or ord(ch) < 32 for ch in url)
    ):
        return False
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    return bool(parsed.hostname)


def _split_screenshot_items(value: object) -> list[object]:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                decoded = cast(object, json.loads(stripped))
            except ValueError:
                decoded = None
            if isinstance(decoded, list):
                return list(cast(list[object], decoded))
        return [line for line in value.splitlines() if line.strip()]
    if isinstance(value, list):
        return list(cast(list[object], value))
    raise ManualDetailError(
        "invalid_user_screenshots",
        msg("internal.manual_details.screenshot_links_must_list_of_http"),
    )


def validate_user_screenshots(value: object) -> list[str]:
    raw_items = _split_screenshot_items(value)
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, str):
            raise ManualDetailError(
                "invalid_user_screenshots",
                msg("game.details.screenshot_links_must_be_http"),
            )
        url = item.strip()
        if not url:
            continue
        if not is_valid_web_url(url):
            raise ManualDetailError(
                "invalid_user_screenshots",
                msg("game.details.screenshot_links_must_be_http"),
            )
        if url in seen:
            continue
        seen.add(url)
        cleaned.append(url)
        if len(cleaned) > MAX_USER_SCREENSHOTS:
            raise ManualDetailError(
                "invalid_user_screenshots",
                msg(
                    "game.details.enter_at_most_screenshot_links",
                    max=MAX_USER_SCREENSHOTS,
                ),
            )
    return cleaned


def validate_manual_fields(fields: Mapping[str, object]) -> dict[str, object]:
    """Validate every present manual detail field before any database write.

    Returns normalized column values ready for SQLite (`user_screenshots` as JSON text).
    """
    validated: dict[str, object] = {}
    if "publisher" in fields:
        validated["publisher"] = validate_publisher(fields["publisher"])
    if "release_date" in fields:
        validated["release_date"] = validate_release_date(fields["release_date"])
    if "translation_status" in fields:
        validated["translation_status"] = validate_translation_status(
            fields["translation_status"]
        )
    if "development_status" in fields:
        validated["development_status"] = validate_development_status(
            fields["development_status"]
        )
    if "user_screenshots" in fields:
        validated["user_screenshots"] = json.dumps(
            validate_user_screenshots(fields["user_screenshots"]), ensure_ascii=False
        )
    return validated


def decode_user_screenshots(raw: object) -> list[str]:
    """Safely decode stored user screenshot references for read paths."""
    items: object = raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return []
        try:
            items = cast(object, json.loads(stripped))
        except ValueError:
            return []
    if not isinstance(items, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in cast(list[object], items):
        if not isinstance(item, str):
            continue
        url = item.strip()
        if not url or url in seen or not is_valid_web_url(url):
            continue
        seen.add(url)
        cleaned.append(url)
        if len(cleaned) >= MAX_USER_SCREENSHOTS:
            break
    return cleaned


def coerce_manual_field(field: str, value: object) -> str:
    """Leniently normalize a manual detail field for backup/sync import."""
    if value is None:
        return "[]" if field == "user_screenshots" else ""
    if field == "publisher":
        return str(value).strip()[:MAX_SHORT_TEXT] if isinstance(value, str) else ""
    if field == "release_date":
        try:
            return validate_release_date(value)
        except ManualDetailError:
            return ""
    if field == "translation_status":
        try:
            return validate_translation_status(value)
        except ManualDetailError:
            return ""
    if field == "development_status":
        try:
            return validate_development_status(value)
        except ManualDetailError:
            return ""
    if field == "user_screenshots":
        return json.dumps(decode_user_screenshots(value), ensure_ascii=False)
    return ""


def screenshot_provider_for_url(url: str) -> str:
    """Return the provider id hosting a screenshot URL, or '' for general web hosts."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return _MEDIA_DOMAINS.get(".".join(host.rstrip(".").rsplit(".", 2)[-2:]), "")
