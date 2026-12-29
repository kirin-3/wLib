# SPDX-License-Identifier: GPL-3.0-or-later
"""Field preferences: global field orders, per-game choices and Copy markers.

Three portable records (configure-metadata-preferences):

- `metadata_field_order` (general setting, exported and synced): a JSON object
  `{field: [provider, ...]}`. Sparse: a field that is not in the object uses
  the automatic order. Providers left out of a list follow it in built-in
  order. Blank means never set; `{}` is an explicit reset of every field, so an
  older file that lacks the key never resets an order.
- `games.metadata_field_choices`: a JSON object `{field: choice}`, where a
  choice is a provider id (`"steam"`) or an exact listing (`"dlsite:RJ01"`).
  F95 and LC choices are always a bare provider id: they follow the thread in
  `f95_url` or `lc_url` (the legacy thread slot), never a stored thread id.
  Blank means never chosen; `{}` is an explicit clear.
- `games.metadata_personal_fields`: a JSON list of fields the user copied as a
  personal value (Copy). A field in it stays personal even when it equals the
  source value. Blank means never written; `[]` is an explicit clear.

This module imports only `core.source_choices` at load time, so
`core.database` can use it. Provider capabilities come from
`core.sources.fields`, read when a function runs.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import cast

from core.messages import msg
from core.source_choices import (
    BUILTIN_PROVIDER_ORDER,
    FORUM_PROVIDERS,
    normalize_listing_id,
)

FIELD_ORDER_SETTING = "metadata_field_order"
FIELD_CHOICES_COLUMN = "metadata_field_choices"
PERSONAL_FIELDS_COLUMN = "metadata_personal_fields"

# The fields with an order and a per-game choice: the shared selector's fields
# (`core.sources.base.RESOLVED_FIELDS`, same order; a test keeps them equal).
ORDERABLE_FIELDS: tuple[str, ...] = (
    "title",
    "developer",
    "cover_image_path",
    "rating",
    "engine",
    "overview",
    "original_title",
    "language",
)
# Site ratings stay read-only: a rating can follow a site, never be copied.
COPYABLE_FIELDS: tuple[str, ...] = tuple(
    field for field in ORDERABLE_FIELDS if field != "rating"
)


# How to read and rewrite a setting; `core.database` registers both when it is
# imported (this module cannot import it: `core.database` imports this one).
_SettingRead = Callable[[str], "str | None"]
_SettingModify = Callable[
    [str, Callable[["str | None"], "str | None"]], "tuple[str | None, str | None]"
]
_setting_io: tuple[_SettingRead, _SettingModify] | None = None


def register_setting_io(read: _SettingRead, modify: _SettingModify) -> None:
    """Set how the order setting is read and written (called by `core.database`)."""
    global _setting_io
    _setting_io = (read, modify)


class PreferenceError(ValueError):
    """An invalid order or choice, with a plain message for the UI."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


def eligible_providers(field: str) -> tuple[str, ...]:
    """The providers that can supply `field`, in built-in order."""
    from core.sources.fields import field_contract

    if field not in ORDERABLE_FIELDS:
        return ()
    return tuple(
        site
        for site in BUILTIN_PROVIDER_ORDER
        if field_contract(site, field) is not None
    )


def _decode(value: object) -> object:
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            return cast(object, json.loads(value))
        except (ValueError, TypeError):
            return None
    return value


# ---------------------------------------------------------------------------
# Global field orders
# ---------------------------------------------------------------------------


def _clean_order(field: str, raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    allowed = set(eligible_providers(field))
    order: list[str] = []
    for item in cast(list[object], raw):
        if not isinstance(item, str):
            continue
        site = item.strip().lower()
        if site in allowed and site not in order:
            order.append(site)
    return order


def normalize_field_orders(value: object) -> dict[str, list[str]]:
    """`{field: [provider, ...]}` of a stored or imported order value.

    Unknown fields, unknown or incapable providers and repeats are dropped
    (a newer wLib may know more); a field with no usable provider is left out.
    Fields come in `ORDERABLE_FIELDS` order.
    """
    decoded = _decode(value)
    if not isinstance(decoded, Mapping):
        return {}
    raw = cast(Mapping[object, object], decoded)
    orders: dict[str, list[str]] = {}
    for field in ORDERABLE_FIELDS:
        if field not in raw:
            continue
        order = _clean_order(field, raw[field])
        if order:
            orders[field] = order
    return orders


def field_orders_written(value: object) -> bool:
    """Whether a stored order value was ever written (`{}` included)."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, Mapping)


def encode_field_orders(orders: Mapping[str, Sequence[str]]) -> str:
    """The stored form; `{}` (an explicit reset) when no field has an order."""
    return json.dumps(normalize_field_orders(dict(orders)), separators=(",", ":"))


def validate_field_order(field: object, order: object) -> tuple[str, list[str]]:
    """Check one field's submitted order; raises `PreferenceError`.

    Nothing is dropped silently: an unknown field, a non-list, an unknown or
    incapable provider and a repeated provider are all errors, so a bad
    order never replaces the stored one in part. An empty list is a reset.
    """
    if not isinstance(field, str) or field not in ORDERABLE_FIELDS:
        raise PreferenceError(
            "invalid_field",
            msg("internal.metadata_preferences.field_has_no_source_order"),
        )
    if not isinstance(order, list):
        raise PreferenceError(
            "invalid_order",
            msg("internal.metadata_preferences.order_must_list_of_sources"),
        )
    allowed = set(eligible_providers(field))
    seen: list[str] = []
    for item in cast(list[object], order):
        if not isinstance(item, str) or not item.strip():
            raise PreferenceError(
                "invalid_order", msg("settings.field_sources.error_unknown")
            )
        site = item.strip().lower()
        if site in seen:
            raise PreferenceError(
                "duplicate_provider", msg("settings.field_sources.error_twice")
            )
        if site not in BUILTIN_PROVIDER_ORDER:
            raise PreferenceError(
                "invalid_order", msg("settings.field_sources.error_unknown")
            )
        if site not in allowed:
            raise PreferenceError(
                "incapable_provider", msg("settings.field_sources.error_cannot_give")
            )
        seen.append(site)
    return field, seen


def effective_order(field: str, orders: Mapping[str, Sequence[str]]) -> list[str]:
    """The full order of `field`: the user's list, then the others built-in."""
    chosen = [site for site in orders.get(field, ()) if site]
    return [
        *chosen,
        *(site for site in eligible_providers(field) if site not in chosen),
    ]


def orders_key(orders: Mapping[str, Sequence[str]], fields: Iterable[str]) -> str:
    """A stable text key of the orders of `fields` (cache keys, index meta)."""
    wanted = set(fields)
    return json.dumps(
        {
            field: list(order)
            for field, order in normalize_field_orders(dict(orders)).items()
            if field in wanted
        },
        separators=(",", ":"),
        sort_keys=True,
    )


# ---------------------------------------------------------------------------
# Per-game field choices
# ---------------------------------------------------------------------------


# A cover choice can name one store artwork asset of a listing by its role:
# `steam:413150@library_capsule` (customize-game-artwork-and-tags). Only Steam
# listings have artwork roles; an older wLib drops such a choice.
COVER_ROLE_PROVIDERS: frozenset[str] = frozenset({"steam"})


def strip_role(choice: str) -> str:
    """The choice without its artwork role."""
    return choice.partition("@")[0]


def choice_role(choice: str) -> str:
    """The artwork role of a cover choice, or ''."""
    return choice.partition("@")[2]


def split_choice(choice: str) -> tuple[str, str]:
    """`(provider, listing id)` of a stored choice; the id is '' for a provider."""
    site, _sep, external_id = strip_role(choice).partition(":")
    return site, external_id


def normalize_choice(field: str, value: object) -> str:
    """One choice in stored form, or '' when it is unusable for `field`."""
    from core.catalog_format import GALLERY_ART_ROLES

    if not isinstance(value, str):
        return ""
    text, _at, role = value.strip().partition("@")
    site, sep, raw_id = text.partition(":")
    site = site.strip().lower()
    if site not in eligible_providers(field):
        return ""
    if site in FORUM_PROVIDERS or not sep:
        # Forum choices follow the thread slot, never a stored thread id.
        return site if not role else ""
    external_id = normalize_listing_id(site, raw_id)
    if not external_id:
        return ""
    if role:
        if (
            field != "cover_image_path"
            or site not in COVER_ROLE_PROVIDERS
            or role not in GALLERY_ART_ROLES
        ):
            return ""
        return f"{site}:{external_id}@{role}"
    return f"{site}:{external_id}"


def normalize_field_choices(value: object) -> dict[str, str]:
    """`{field: choice}` of a stored or imported value, in field order."""
    decoded = _decode(value)
    if not isinstance(decoded, Mapping):
        return {}
    raw = cast(Mapping[object, object], decoded)
    choices: dict[str, str] = {}
    for field in ORDERABLE_FIELDS:
        if field not in raw:
            continue
        choice = normalize_choice(field, raw[field])
        if choice:
            choices[field] = choice
    return choices


def field_choices_written(value: object) -> bool:
    """Whether a stored choices value was ever written (`{}` included)."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, Mapping)


def validate_choice(field: object, choice: object) -> tuple[str, str]:
    """Check a submitted per-game choice; '' clears it. Raises `PreferenceError`."""
    if not isinstance(field, str) or field not in ORDERABLE_FIELDS:
        raise PreferenceError(
            "invalid_field",
            msg("internal.metadata_preferences.field_cannot_follow_source"),
        )
    if choice is None or choice == "":
        return field, ""
    if not isinstance(choice, str):
        raise PreferenceError(
            "invalid_choice", msg("settings.message.choose_source_listing")
        )
    normalized = normalize_choice(field, choice)
    if not normalized:
        raise PreferenceError(
            "incapable_provider", msg("settings.message.source_cannot_give_field")
        )
    return field, normalized


# ---------------------------------------------------------------------------
# Copy markers
# ---------------------------------------------------------------------------


def normalize_personal_fields(value: object) -> list[str]:
    """The copied fields of a stored or imported value, in field order."""
    decoded = _decode(value)
    if not isinstance(decoded, list):
        return []
    names = {item for item in cast(list[object], decoded) if isinstance(item, str)}
    return [field for field in COPYABLE_FIELDS if field in names]


def personal_fields_written(value: object) -> bool:
    """Whether a stored marker value was ever written (`[]` included)."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, list)


def personal_fields(row: Mapping[str, object]) -> frozenset[str]:
    """The fields a game row holds as explicit personal copies."""
    return frozenset(normalize_personal_fields(row.get(PERSONAL_FIELDS_COLUMN)))


def field_choices(row: Mapping[str, object]) -> dict[str, str]:
    """The per-field choices of a game row."""
    return normalize_field_choices(row.get(FIELD_CHOICES_COLUMN))


def read_field_orders() -> dict[str, list[str]]:
    """The stored global orders (reads the setting; automatic when unreadable)."""
    if _setting_io is None:
        return {}
    try:
        return normalize_field_orders(_setting_io[0](FIELD_ORDER_SETTING))
    except sqlite3.Error:
        return {}


def write_field_orders(
    changes: Mapping[str, Sequence[str]],
    *,
    expected: Mapping[str, Sequence[str]] | None = None,
) -> tuple[dict[str, list[str]], dict[str, list[str]]] | None:
    """Set the orders of the fields in `changes` (an empty list resets one).

    Other fields keep their stored order. With `expected`, nothing is written
    unless each of those fields still has that order (an Undo that must not
    replace a later change); the call then returns None. Otherwise returns
    the orders `(before, after)`.
    """
    if _setting_io is None:
        raise RuntimeError(
            msg("internal.metadata_preferences.settings_store_not_ready")
        )
    modify_setting = _setting_io[1]
    conflict = False

    def change(raw: str | None) -> str | None:
        nonlocal conflict
        orders = normalize_field_orders(raw or "")
        for field, order in (expected or {}).items():
            if orders.get(field, []) != list(order):
                conflict = True
                return None
        for field, order in changes.items():
            if order:
                orders[field] = list(order)
            else:
                _ = orders.pop(field, None)
        return encode_field_orders(orders)

    before, after = modify_setting(FIELD_ORDER_SETTING, change)
    if conflict:
        return None
    return normalize_field_orders(before or ""), normalize_field_orders(after or "")
