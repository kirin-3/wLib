# SPDX-License-Identifier: GPL-3.0-or-later
"""Normalized values of forum first-post labels, shared by the F95 and
LewdCorner readers (enrich-community-provider-metadata).

Each reader keeps the label text as the post shows it and adds a normalized
value only when the text is clear. Unknown text gives no normalized value:
a missing or odd label never becomes a negative fact. A translation marker
is a hint about the listing, never a verified translation status.
"""

import re
from collections.abc import Iterable
from datetime import UTC, date, datetime

# Normalized platform names, in display order.
PLATFORMS: tuple[str, ...] = ("windows", "linux", "mac", "android", "ios", "web")

_PLATFORM_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("windows", re.compile(r"^(?:win(?:dows)?(?:\d+|xp|vista)?|pc)$")),
    ("linux", re.compile(r"^(?:linux\w*|steamdeck)$")),
    ("mac", re.compile(r"^(?:mac(?:osx?|intosh)?|osx|os x)$")),
    ("android", re.compile(r"^android\w*$")),
    ("ios", re.compile(r"^(?:ios|iphone|ipad)$")),
    ("web", re.compile(r"^(?:web(?:gl|based)?|browser|html5?|online)$")),
)
_PLATFORM_SPLIT_RE = re.compile(r"\s*(?:,|;|/|\||\band\b|&)\s*", re.I)
_PLATFORM_NOISE_RE = re.compile(r"\(.*?\)|\b(?:32|64)[- ]?bit\b|\bx(?:86|64)\b", re.I)

_MACHINE_RE = re.compile(
    r"\bmtl\b|machine[ -]?trans|\bai[ -]?(?:tl|trans)|google[ -]?trans|\bdeepl\b",
    re.I,
)
_FAN_RE = re.compile(r"\bfan[ -]?(?:tl|trans)|\bunofficial\b", re.I)
_OFFICIAL_RE = re.compile(r"\bofficial\b", re.I)
_ISO_DATE_RE = re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})\s*$")


def split_platforms(text: str | None) -> list[str]:
    """`Windows, Linux, Mac` → the listed names as written."""
    if not text:
        return []
    return [part.strip() for part in _PLATFORM_SPLIT_RE.split(text) if part.strip()]


def normalize_platforms(names: Iterable[str]) -> list[str]:
    """Known platform names (`PLATFORMS`) for the listed ones, each once, in
    `PLATFORMS` order. Names no rule knows are left out."""
    found: set[str] = set()
    for name in names:
        token = " ".join(_PLATFORM_NOISE_RE.sub(" ", name).casefold().split())
        token = token.replace("-", "").replace(" ", "") if token != "os x" else token
        for platform, rule in _PLATFORM_RULES:
            if rule.match(token):
                found.add(platform)
                break
    return [platform for platform in PLATFORMS if platform in found]


def translation_hint(*texts: str | None) -> str | None:
    """`machine`, `fan` or `official` when a text states it, else None.

    Machine wins over fan, fan over official, so "official MTL" is machine.
    """
    joined = " ".join(text for text in texts if text)
    if not joined:
        return None
    if _MACHINE_RE.search(joined):
        return "machine"
    if _FAN_RE.search(joined):
        return "fan"
    if _OFFICIAL_RE.search(joined):
        return "official"
    return None


def censorship(text: str | None) -> str | None:
    """`yes` or `no` for a clear Censored label, else None (unknown)."""
    value = " ".join((text or "").casefold().split())
    if not value:
        return None
    # A prefix like "No" also matches "Not known" and "No information".
    value = re.sub(r"\s*\([^()]*\)$", "", value).rstrip(".! ")
    if value in {"no", "uncensored", "not censored"}:
        return "no"
    if value in {"yes", "mosaic", "mosaics", "censored", "black bar", "black bars"}:
        return "yes"
    return None


def iso_date(text: str | None) -> str | None:
    """`2026-09-06` for a valid `YYYY-MM-DD` text, else None."""
    match = _ISO_DATE_RE.match(text or "")
    if match is None:
        return None
    try:
        return date(
            int(match.group(1)), int(match.group(2)), int(match.group(3))
        ).isoformat()
    except ValueError:
        return None


def utc_time(text: str | None) -> str | None:
    """An ISO time with an offset as `YYYY-MM-DDTHH:MM:SSZ`, else None."""
    value = (text or "").strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
