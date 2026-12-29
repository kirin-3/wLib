# SPDX-License-Identifier: GPL-3.0-or-later
"""Personal web bookmarks and manual URL classification.

Personal bookmarks are user-managed references stored separately from
operational store/thread identities (`f95_url`, `lc_url`, `game_links`).
They never drive matching, provider requests, previews, updates or downloads.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Literal, TypedDict, cast
from urllib.parse import urlsplit, urlunsplit

from core.messages import msg
from core.sources.identity import thread_identity
from core.store_links import (
    KNOWN_SITE_LABELS,
    StoreLink,
    known_site_for_host,
    parse_store_link,
)

MAX_PERSONAL_BOOKMARKS = 50
MAX_BOOKMARK_URL_CHARS = 2048
MAX_BOOKMARK_LABEL_CHARS = 200


class PersonalBookmark(TypedDict):
    label: str
    url: str


ManualLinkKind = Literal[
    "thread",
    "store_link",
    "unknown_host",
    "malformed_known_site",
    "thread_conflict",
    "invalid",
]


class ManualLinkClassification(TypedDict, total=False):
    kind: ManualLinkKind
    site: str
    id: str
    url: str
    host: str
    link: StoreLink
    error: str
    error_code: str


class PersonalBookmarkError(ValueError):
    """Raised when a bookmark or web address fails validation before writing."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def validate_web_url(
    raw: object, *, error_code: str = "invalid_site_url"
) -> tuple[str, str]:
    """Validate an http(s) web address and return `(normalized_url, host)`.

    Normalizes scheme and host case and strips default ports (80/443), while
    keeping path, query string and fragment intact. Rejects credentials,
    non-web schemes, control characters, whitespace, backslashes, missing
    hosts, invalid ports and oversized addresses.
    """
    if not isinstance(raw, str):
        raise PersonalBookmarkError(error_code, msg("game.links.enter_a_web_address"))
    if _has_control_chars(raw):
        raise PersonalBookmarkError(
            error_code,
            msg("game.message.web_addresses_cannot_contain_control_characters"),
        )
    text = raw.strip()
    if not text:
        raise PersonalBookmarkError(error_code, msg("game.links.enter_a_web_address"))
    if len(text) > MAX_BOOKMARK_URL_CHARS:
        raise PersonalBookmarkError(
            error_code,
            msg("game.links.web_addresses", max=MAX_BOOKMARK_URL_CHARS),
        )
    if "\\" in text or any(
        ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text
    ):
        raise PersonalBookmarkError(error_code, msg("game.links.enter_a_valid_http"))
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise PersonalBookmarkError(
            error_code, msg("game.links.enter_a_valid_http")
        ) from exc

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise PersonalBookmarkError(
            error_code, msg("game.links.only_http_and_https_web")
        )
    if parts.username is not None or parts.password is not None:
        raise PersonalBookmarkError(
            error_code, msg("game.links.web_links_cannot_contain")
        )
    host = (parts.hostname or "").lower()
    if (
        not host
        or host.startswith(".")
        or ".." in host
        or any(ch in host for ch in "%<>^|")
    ):
        raise PersonalBookmarkError(error_code, msg("game.links.enter_a_valid_http"))
    # A fully qualified hostname may end in a DNS root dot. Compare it
    # with the same provider rules as the ordinary spelling.
    host = host.removesuffix(".")
    if "[" in parts.netloc and ":" not in host:
        raise PersonalBookmarkError(error_code, msg("game.links.enter_a_valid_http"))

    default_port = (scheme == "http" and port == 80) or (
        scheme == "https" and port == 443
    )
    netloc_host = f"[{host}]" if ":" in host else host
    netloc = netloc_host if port is None or default_port else f"{netloc_host}:{port}"
    normalized = urlunsplit((scheme, netloc, parts.path, parts.query, parts.fragment))
    return normalized, host


def bookmark_dedup_key(url: str) -> str:
    """Return the deduplication key for a validated bookmark URL.

    Uses normalized scheme, host, non-default port, path (`/` when empty),
    query and fragment so equivalent root addresses collapse while distinct
    schemes, queries and fragments remain separate.
    """
    normalized, _host = validate_web_url(url, error_code="invalid_personal_bookmarks")
    parts = urlsplit(normalized)
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path or "/", parts.query, parts.fragment)
    )


def _validate_label(raw: object) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise PersonalBookmarkError(
            "invalid_personal_bookmarks",
            msg("internal.personal_bookmarks.bookmark_labels_must_text"),
        )
    if _has_control_chars(raw):
        raise PersonalBookmarkError(
            "invalid_personal_bookmarks",
            msg("game.links.bookmark_labels_cannot_contain_control"),
        )
    label = raw.strip()
    if len(label) > MAX_BOOKMARK_LABEL_CHARS:
        raise PersonalBookmarkError(
            "invalid_personal_bookmarks",
            msg("game.links.bookmark_labels", max=MAX_BOOKMARK_LABEL_CHARS),
        )
    return label


def _coerce_label(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in raw)
    return cleaned.strip()[:MAX_BOOKMARK_LABEL_CHARS]


def validate_personal_bookmarks(value: object) -> list[PersonalBookmark]:
    """Strictly validate an ordered list of `{label, url}` personal bookmarks."""
    if not isinstance(value, list):
        raise PersonalBookmarkError(
            "invalid_personal_bookmarks",
            msg("internal.personal_bookmarks.personal_bookmarks_must_list"),
        )
    cleaned: list[PersonalBookmark] = []
    seen: set[str] = set()
    for item in cast(list[object], value):
        if not isinstance(item, Mapping):
            raise PersonalBookmarkError(
                "invalid_personal_bookmarks",
                msg("internal.personal_bookmarks.each_personal_bookmark_must_object"),
            )
        entry = cast(Mapping[str, object], item)
        normalized_url, _host = validate_web_url(
            entry.get("url"), error_code="invalid_personal_bookmarks"
        )
        label = _validate_label(entry.get("label"))
        key = bookmark_dedup_key(normalized_url)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append({"label": label, "url": normalized_url})
        if len(cleaned) > MAX_PERSONAL_BOOKMARKS:
            raise PersonalBookmarkError(
                "invalid_personal_bookmarks",
                msg(
                    "game.links.save_at_most_personal_bookmarks",
                    max=MAX_PERSONAL_BOOKMARKS,
                ),
            )
    return cleaned


def decode_personal_bookmarks(raw: object) -> list[PersonalBookmark]:
    """Leniently decode and validate bookmarks for DB reads and backup/sync restore.

    Drops unsafe or invalid entries, deduplicates while preserving order and
    retains meaningful URL fragments. Never promotes or drops a bookmark
    because its host is recognized as a game site.
    """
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
    cleaned: list[PersonalBookmark] = []
    seen: set[str] = set()
    for item in cast(list[object], items):
        if not isinstance(item, Mapping):
            continue
        entry = cast(Mapping[str, object], item)
        try:
            normalized_url, _host = validate_web_url(
                entry.get("url"), error_code="invalid_personal_bookmarks"
            )
        except PersonalBookmarkError:
            continue
        key = bookmark_dedup_key(normalized_url)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(
            {"label": _coerce_label(entry.get("label")), "url": normalized_url}
        )
        if len(cleaned) >= MAX_PERSONAL_BOOKMARKS:
            break
    return cleaned


def coerce_personal_bookmarks(value: object) -> str:
    """Normalize a backup/sync bookmark list into JSON text for SQLite."""
    return json.dumps(decode_personal_bookmarks(value), ensure_ascii=False)


def classify_manual_link_url(
    raw_url: object,
    *,
    f95_url: str = "",
    lc_url: str = "",
    resolve_ryuu: Callable[[str], StoreLink | None] | None = None,
) -> ManualLinkClassification:
    """Classify one hand-entered URL without mutating state or sending network requests.

    Distinguishes:
    - `invalid`: non-web scheme, credentials, control characters or malformed URL.
    - `malformed_known_site`: recognized work/creator host whose page format is not
      supported (never falls back to a personal bookmark).
    - `thread_conflict`: valid F95/LC thread that conflicts with the game's existing thread.
    - `thread`: valid F95 or LewdCorner thread URL.
    - `store_link`: valid known store work or creator page.
    - `unknown_host`: valid http(s) URL on an unfamiliar host; caller must obtain
      explicit user confirmation before saving it as a personal bookmark.
    """
    if not isinstance(raw_url, str) or not raw_url.strip():
        return {
            "kind": "invalid",
            "error_code": "invalid_site_url",
            "error": msg("game.links.enter_a_web_address"),
        }
    text = raw_url.strip(" ")
    candidate = (
        f"https://{text}"
        if text.lower().startswith(("f95zone.to/", "www.f95zone.to/"))
        else text
    )
    try:
        normalized_url, host = validate_web_url(
            candidate, error_code="invalid_site_url"
        )
    except PersonalBookmarkError as exc:
        return {
            "kind": "invalid",
            "error_code": exc.code,
            "error": str(exc),
        }

    known_site = known_site_for_host(host)
    if known_site in ("f95", "lc"):
        site_label = KNOWN_SITE_LABELS[known_site]
        ref = thread_identity(known_site, normalized_url)
        if ref is None:
            return {
                "kind": "malformed_known_site",
                "site": known_site,
                "error_code": "malformed_known_site",
                "error": msg("game.message.not_valid_thread_url", site=site_label),
            }
        existing = f95_url if known_site == "f95" else lc_url
        current_ref = thread_identity(known_site, existing)
        if existing and (
            current_ref is None or current_ref.external_id != ref.external_id
        ):
            return {
                "kind": "thread_conflict",
                "site": known_site,
                "error_code": "thread_conflict",
                "error": msg(
                    "common.message.game_already_has_different_thread", site=site_label
                ),
            }
        return {
            "kind": "thread",
            "site": known_site,
            "id": ref.external_id,
            "url": ref.url,
        }

    if known_site is not None:
        link = parse_store_link(normalized_url)
        if link is None and known_site == "ryuugames" and resolve_ryuu is not None:
            parts = urlsplit(normalized_url)
            if parts.port is None:
                link = resolve_ryuu(normalized_url)
        if link is not None and link["source"] != "other":
            return {
                "kind": "store_link",
                "site": link["source"],
                "id": link["id"],
                "url": link["url"],
                "link": link,
            }
        site_label = KNOWN_SITE_LABELS[known_site]
        return {
            "kind": "malformed_known_site",
            "site": known_site,
            "error_code": "malformed_known_site",
            "error": msg("game.message.not_supported_page_url", site=site_label),
        }

    return {
        "kind": "unknown_host",
        "url": normalized_url,
        "host": host,
        "error_code": "unknown_site",
        "error": msg("add.form.wlib_does_not_know"),
    }
