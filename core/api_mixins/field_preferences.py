# SPDX-License-Identifier: GPL-3.0-or-later
"""PyWebView bridge methods for field preferences (configure-metadata-preferences).

Global field orders (Settings): read, preview, apply, reset and undo. Per game
(Game details): follow a listing for one field, return to the inherited
order, or copy a source value as a personal value.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping, Sequence
from typing import cast

from core import database
from core.api_mixins.base import ApiBase
from core.messages import msg
from core.metadata_locks import effective_locked_fields
from core.metadata_preferences import (
    COPYABLE_FIELDS,
    FIELD_CHOICES_COLUMN,
    ORDERABLE_FIELDS,
    PERSONAL_FIELDS_COLUMN,
    PreferenceError,
    effective_order,
    eligible_providers,
    field_choices,
    personal_fields,
    read_field_orders,
    split_choice,
    validate_choice,
    validate_field_order,
    write_field_orders,
)
from core.source_choices import normalize_listing_id, sites_off
from core.sources.game_sources import sources_for_games_detailed
from core.sources.registry import get_provider
from core.sources.service import effective_source_state

_UNDO_LIMIT = 20


def _load_game(game_id: int) -> dict[str, object] | None:
    game = database.get_game(game_id)
    if game is None:
        return None
    game["links"] = database.get_game_links(game_id)
    return game


def _not_found() -> dict[str, object]:
    return {
        "success": False,
        "error": msg("common.message.game_not_found_3"),
        "error_code": "game_not_found",
    }


def _error(exc: PreferenceError, field: object = None) -> dict[str, object]:
    result: dict[str, object] = {
        "success": False,
        "error": str(exc),
        "error_code": exc.code,
    }
    if isinstance(field, str):
        result["field"] = field
    return result


def _orders_payload(orders: Mapping[str, Sequence[str]]) -> list[dict[str, object]]:
    off = sites_off()
    rows: list[dict[str, object]] = []
    for field in ORDERABLE_FIELDS:
        providers: list[dict[str, object]] = []
        for site in effective_order(field, orders):
            provider = get_provider(site)
            providers.append(
                {
                    "site": site,
                    "display_name": provider.display_name if provider else site,
                    # Dormant on this device: kept in the order, skipped here.
                    "enabled": site not in off,
                }
            )
        rows.append(
            {
                "field": field,
                "order": list(orders.get(field, [])),
                "automatic": field not in orders,
                "providers": providers,
            }
        )
    return rows


class FieldPreferencesMixin(ApiBase):
    # ---------------------------------------------------------------------
    # Global field orders
    # ---------------------------------------------------------------------

    def get_metadata_field_orders(self) -> dict[str, object]:
        """Each field's stored order, its full effective order and its providers."""
        return {"success": True, "fields": _orders_payload(read_field_orders())}

    def _parse_order_request(
        self, field: object, order: object
    ) -> tuple[str, list[str]] | dict[str, object]:
        try:
            return validate_field_order(field, order)
        except PreferenceError as exc:
            return _error(exc, field)

    def preview_metadata_field_order(
        self, field: object, order: object
    ) -> dict[str, object]:
        """What the order would change, without saving it (read-only)."""
        from core.sources.preferences import preview_field_orders

        parsed = self._parse_order_request(field, order)
        if isinstance(parsed, dict):
            return parsed
        name, sites = parsed
        current = read_field_orders()
        proposed = {**current, name: sites}
        if not sites:
            _ = proposed.pop(name, None)
        preview = preview_field_orders(proposed, current, (name,))
        return {
            "success": True,
            "field": name,
            "changed": preview.changed.get(name, 0),
            "kept": preview.kept.get(name, 0),
            "checked": preview.checked,
            "samples": [
                {
                    "game_id": item.game_id,
                    "title": item.title,
                    "before": item.before,
                    "after": item.after,
                    "site": item.site,
                }
                for item in preview.samples
            ],
        }

    def _remember_order_undo(
        self, written: Mapping[str, list[str]], previous: Mapping[str, list[str]]
    ) -> str:
        token = secrets.token_urlsafe(18)
        with self._field_order_undo_lock:
            self._field_order_undo[token] = {
                field: (list(written.get(field, [])), list(previous.get(field, [])))
                for field in set(written) | set(previous)
            }
            while len(self._field_order_undo) > _UNDO_LIMIT:
                _ = self._field_order_undo.popitem(last=False)
        return token

    def set_metadata_field_order(
        self, field: object, order: object
    ) -> dict[str, object]:
        """Save one field's order (an empty list resets it to automatic).

        Other fields keep their orders. Returns an Undo token.
        """
        parsed = self._parse_order_request(field, order)
        if isinstance(parsed, dict):
            return parsed
        name, sites = parsed
        written = write_field_orders({name: sites})
        if written is None:  # pragma: no cover - no expectation was given
            return {
                "success": False,
                "error": msg("settings.field_order.could_not_save_the_order"),
            }
        before, after = written
        changed = before.get(name, []) != after.get(name, [])
        token = ""
        if changed:
            token = self._remember_order_undo(
                {name: after.get(name, [])}, {name: before.get(name, [])}
            )
            self._field_orders_changed()
        return {
            "success": True,
            "changed": changed,
            "undo_token": token,
            "fields": _orders_payload(after),
        }

    def set_metadata_field_orders(self, orders: object) -> dict[str, object]:
        """Save the orders of several fields as one change with one Undo token.

        `orders` is `{field: [provider, ...]}`; an empty list resets that field
        and fields that are not in it keep their orders. One bad order refuses
        the whole change.
        """
        if not isinstance(orders, dict) or not orders:
            return {
                "success": False,
                "error": msg(
                    "internal.field_preferences.orders_must_list_at_least_one_text"
                ),
                "error_code": "invalid_order",
            }
        changes: dict[str, list[str]] = {}
        for field, order in cast(dict[object, object], orders).items():
            parsed = self._parse_order_request(field, order)
            if isinstance(parsed, dict):
                return parsed
            changes[parsed[0]] = parsed[1]
        written = write_field_orders(changes)
        if written is None:  # pragma: no cover - no expectation was given
            return {
                "success": False,
                "error": msg("settings.field_order.could_not_save_the_orders"),
            }
        before, after = written
        changed = [
            field for field in changes if before.get(field, []) != after.get(field, [])
        ]
        token = ""
        if changed:
            token = self._remember_order_undo(
                {field: after.get(field, []) for field in changed},
                {field: before.get(field, []) for field in changed},
            )
            self._field_orders_changed()
        return {
            "success": True,
            "changed": bool(changed),
            "undo_token": token,
            "fields": _orders_payload(after),
        }

    def reset_metadata_field_orders(self) -> dict[str, object]:
        """Reset every field to the automatic order. Returns an Undo token."""
        written = write_field_orders({field: [] for field in ORDERABLE_FIELDS})
        if written is None:  # pragma: no cover - no expectation was given
            return {
                "success": False,
                "error": msg("settings.field_order.could_not_reset_the_orders"),
            }
        before, after = written
        token = ""
        if before:
            token = self._remember_order_undo({}, before)
            self._field_orders_changed()
        return {
            "success": True,
            "changed": bool(before),
            "undo_token": token,
            "fields": _orders_payload(after),
        }

    def undo_metadata_field_order(self, token: object) -> dict[str, object]:
        """Put back the orders a change replaced, if nothing changed them since."""
        if not isinstance(token, str) or not token:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_undo_token"),
            }
        with self._field_order_undo_lock:
            snapshot = self._field_order_undo.pop(token, None)
        if snapshot is None:
            return {
                "success": False,
                "error": msg("common.message.change_can_no_longer_undone"),
                "error_code": "undo_expired",
            }
        written = write_field_orders(
            {field: previous for field, (_now, previous) in snapshot.items()},
            expected={field: now for field, (now, _previous) in snapshot.items()},
        )
        if written is None:
            return {
                "success": False,
                "error": msg("settings.message.order_changed_again_since"),
                "error_code": "changed_since",
            }
        self._field_orders_changed()
        return {"success": True, "fields": _orders_payload(written[1])}

    # ---------------------------------------------------------------------
    # Per-game choices
    # ---------------------------------------------------------------------

    def set_game_field_choice(
        self, game_id: object, field: object, choice: object
    ) -> dict[str, object]:
        """Follow a source listing for one field, or '' to inherit again.

        Follow makes the field show that listing's value now (it ends a copy or
        an edit of that field); a locked field must be unlocked first. Inherit
        only removes the choice: a personal value stays until Reset. The
        result's `previous` restores this field with `update_game` (Undo).
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game(gid)
        if game is None:
            return _not_found()
        try:
            name, normalized = validate_choice(field, choice)
        except PreferenceError as exc:
            return _error(exc, field)
        if normalized and name in effective_locked_fields(game):
            return {
                "success": False,
                "error": msg("settings.message.unlock_field_before_can_follow_source"),
                "error_code": "field_locked",
                "locked_fields": [name],
            }
        if normalized:
            site, external_id = split_choice(normalized)
            detail = sources_for_games_detailed([game]).get(gid)
            active = detail.sources if detail is not None else []
            if not any(
                ref.site == site
                and (
                    not external_id
                    or normalize_listing_id(site, ref.external_id) == external_id
                )
                for ref in active
            ):
                return {
                    "success": False,
                    "error": msg("settings.message.listing_not_source_of_game_now"),
                    "error_code": "unavailable_listing",
                }
        before = database.field_snapshot(game, [name])
        choices = field_choices(game)
        copied = set(personal_fields(game))
        if normalized:
            choices[name] = normalized
            copied.discard(name)
        else:
            _ = choices.pop(name, None)
        updates: dict[str, object] = {}
        if choices != field_choices(game):
            updates[FIELD_CHOICES_COLUMN] = choices
        if copied != set(personal_fields(game)):
            updates[PERSONAL_FIELDS_COLUMN] = sorted(copied)
        if updates:
            _ = database.update_game(gid, updates)
        resolved = self.source_resolver.resolve_now(
            [gid], force_fields={gid: frozenset({name})} if normalized else None
        )
        changed = bool(updates) or gid in resolved.changed_ids
        if changed:
            self.cover_cache.wake()
            self._schedule_steam_sync()
        return {
            "success": True,
            "changed": changed,
            "previous": self._remember_game_field_undo(before),
            "changed_game_ids": sorted({gid, *resolved.changed_ids}),
        }

    def copy_game_field_value(
        self, game_id: object, field: object, site: object, external_id: object = ""
    ) -> dict[str, object]:
        """Copy a source's current value of one field as a personal value.

        The copy stays the user's value even when it equals the source value,
        until Reset. Site ratings cannot be copied.
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        if not isinstance(field, str) or field not in COPYABLE_FIELDS:
            return {
                "success": False,
                "error": msg("settings.message.field_cannot_copied"),
                "error_code": "invalid_field",
            }
        if not isinstance(site, str) or site.strip().lower() not in (
            eligible_providers(field)
        ):
            return {
                "success": False,
                "error": msg("settings.message.source_cannot_give_field"),
                "error_code": "incapable_provider",
            }
        site_id = site.strip().lower()
        wanted_id = normalize_listing_id(site_id, external_id)
        if external_id != "" and not wanted_id:
            return {
                "success": False,
                "error_code": "invalid_listing",
                "error": msg("internal.field_preferences.invalid_source_listing"),
            }
        game = _load_game(gid)
        if game is None:
            return _not_found()
        detail = sources_for_games_detailed([game]).get(gid)
        active = detail.sources if detail is not None else []
        values, _evidence = effective_source_state(game, active)
        value = ""
        for ref in active:
            if ref.site != site_id or (
                wanted_id
                and normalize_listing_id(site_id, ref.external_id) != wanted_id
            ):
                continue
            raw = cast(Mapping[str, object], values.get(ref.site, {})).get(field)
            value = raw.strip() if isinstance(raw, str) else ""
            break
        if not value:
            return {
                "success": False,
                "error": msg("settings.message.source_has_no_value_for_field"),
                "error_code": "unavailable_listing",
            }
        before = database.field_snapshot(game, [field])
        choices = field_choices(game)
        updates: dict[str, object] = {
            field: value,
            PERSONAL_FIELDS_COLUMN: sorted({*personal_fields(game), field}),
        }
        if field in choices:
            _ = choices.pop(field)
            updates[FIELD_CHOICES_COLUMN] = choices
        try:
            _ = database.update_game(gid, updates)
        except (ValueError, TypeError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("settings.message.could_not_copy_value"),
            }
        self.cover_cache.wake()
        self._schedule_steam_sync()
        return {
            "success": True,
            "changed": True,
            "value": value,
            "previous": self._remember_game_field_undo(before),
            "changed_game_ids": [gid],
        }
