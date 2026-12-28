# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-game and per-field metadata locks.

Two portable layers compose into effective protection:
- `metadata_locked` (`BOOLEAN DEFAULT 0`): whole-game lock covering all
  lockable descriptive metadata while preserving individual `locked_fields`
  choices underneath.
- `locked_fields` (`TEXT NOT NULL DEFAULT '[]'`): JSON list of canonical
  field IDs locked individually.

Operational fields (installations, versions, update tracking, thread status
flags, play sessions and source state rows) remain independent of metadata
locks.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Literal, cast

from core.messages import msg

METADATA_LOCKED_COLUMN = "metadata_locked"
LOCKED_FIELDS_COLUMN = "locked_fields"

LockableField = Literal[
    "title",
    "original_title",
    "developer",
    "engine",
    "cover_image_path",
    "overview",
    "language",
    "tags",
    "screenshots",
    "rating",
    "aliases",
    "external_links",
]

# Canonical lockable descriptive field IDs in stable display/storage order.
LOCKABLE_FIELDS: tuple[LockableField, ...] = (
    "title",
    "original_title",
    "developer",
    "engine",
    "cover_image_path",
    "overview",
    "language",
    "tags",
    "screenshots",
    "rating",
    "aliases",
    "external_links",
)
LOCKABLE_FIELD_SET: frozenset[str] = frozenset(LOCKABLE_FIELDS)
_ALL_LOCKED: frozenset[str] = LOCKABLE_FIELD_SET

# Map database columns written by automatic metadata paths to their atomic lock ID.
COLUMN_TO_LOCK_FIELD: dict[str, LockableField] = {
    **{field: field for field in LOCKABLE_FIELDS},
    "rating_count": "rating",
    "rating_updated_at": "rating",
    "f95_tags": "tags",
    "source_tags": "tags",
    "user_f95_tags": "tags",
}


class MetadataLockError(ValueError):
    """Raised when a metadata lock payload fails validation before writing."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


def coerce_metadata_locked(value: object) -> bool:
    """Leniently coerce a stored or imported `metadata_locked` value."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


def is_valid_imported_metadata_locked(value: object) -> bool:
    """True when an imported backup/sync `metadata_locked` value is usable."""
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return value in (0, 1)
    if isinstance(value, str):
        return value.strip().lower() in {
            "0",
            "1",
            "true",
            "false",
            "yes",
            "no",
            "on",
            "off",
        }
    return False


def validate_metadata_locked(value: object) -> bool:
    """Strictly validate an explicit `metadata_locked` write."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise MetadataLockError(
        "invalid_metadata_locked",
        msg("internal.metadata_locks.metadata_lock_must_true_or_false"),
    )


def normalize_locked_fields(value: object) -> list[LockableField]:
    """Leniently decode and normalize `locked_fields` for read and import paths.

    Accepts a JSON string or list, drops unknown or malformed entries, and
    returns deduplicated field IDs in canonical `LOCKABLE_FIELDS` order.
    """
    decoded: object = value
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        try:
            decoded = cast(object, json.loads(stripped))
        except ValueError:
            return []
    if not isinstance(decoded, list):
        return []
    present: set[str] = set()
    for item in cast(list[object], decoded):
        if not isinstance(item, str):
            continue
        key = item.strip().lower()
        if key in LOCKABLE_FIELD_SET:
            present.add(key)
    return [field for field in LOCKABLE_FIELDS if field in present]


def validate_locked_fields(value: object) -> list[LockableField]:
    """Strictly validate an explicit `locked_fields` write before saving."""
    if not isinstance(value, list | tuple):
        raise MetadataLockError(
            "invalid_locked_fields",
            msg("internal.metadata_locks.locked_fields_must_list_of_field"),
        )
    present: set[str] = set()
    for item in cast(Sequence[object], value):
        if not isinstance(item, str):
            raise MetadataLockError(
                "invalid_locked_fields",
                msg("internal.metadata_locks.locked_field_ids_must_text"),
            )
        key = item.strip().lower()
        if key not in LOCKABLE_FIELD_SET:
            raise MetadataLockError(
                "invalid_locked_fields",
                msg(
                    "internal.metadata_locks.unknown_lockable_field",
                    name=item.strip() or item,
                ),
            )
        present.add(key)
    return [field for field in LOCKABLE_FIELDS if field in present]


def encode_locked_fields(fields: Sequence[str]) -> str:
    """Encode normalized `locked_fields` for SQLite storage."""
    return json.dumps(normalize_locked_fields(list(fields)), ensure_ascii=False)


def lock_field_for_column(column: str) -> LockableField | None:
    """Return the canonical lock ID governing `column`, or None if operational."""
    return COLUMN_TO_LOCK_FIELD.get(column)


def effective_locked_fields(row: Mapping[str, object]) -> frozenset[str]:
    """Union of the whole-game lock and validated individual field locks."""
    if coerce_metadata_locked(row.get(METADATA_LOCKED_COLUMN)):
        return _ALL_LOCKED
    return frozenset(normalize_locked_fields(row.get(LOCKED_FIELDS_COLUMN)))


def is_metadata_locked(row: Mapping[str, object]) -> bool:
    """True when the whole-game metadata lock is active."""
    return coerce_metadata_locked(row.get(METADATA_LOCKED_COLUMN))


def is_field_locked(row: Mapping[str, object], field_or_column: str) -> bool:
    """True when `field_or_column` is protected by the game lock or field lock."""
    canonical = lock_field_for_column(field_or_column)
    if canonical is None:
        return False
    return canonical in effective_locked_fields(row)
