# SPDX-License-Identifier: GPL-3.0-or-later
"""PyWebView bridge methods for a game's tag sources (customize-game-artwork-and-tags).

Game details show where each tag comes from, let the user choose which
sources contribute (all, a preferred source with fallback, or selected
sources), exclude tags, restore a tag they removed, and return to the default.
Each change can be undone while nothing changed the tags since.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from typing import cast

from core import database
from core.api_mixins.base import ApiBase
from core.messages import msg
from core.metadata_locks import is_field_locked
from core.source_tags import (
    DEFAULT_TAG_POLICY,
    MAX_TAG_EDITS,
    SETTING as SOURCE_TAGS_SETTING,
    SITES,
    TAG_EDITS_COLUMN,
    TAG_POLICY_COLUMN,
    TAG_POLICY_MODES,
    TagEdits,
    TagPolicy,
    clean_tags,
    contributors,
    encode_tag_policy,
    explicit_edits,
    normalize_tag_policy,
    reconcile_row,
    setting_enabled,
    split_tags,
    tag_key,
    tag_origins,
    tag_policy_payload,
    tag_policy_written,
    user_edit_record,
)
from core.sources.registry import get_provider

_UNDO_LIMIT = 20
# The tag columns an Undo compares and puts back.
_UNDO_COLUMNS = (
    "tags",
    "f95_tags",
    "user_f95_tags",
    "source_tags",
    TAG_POLICY_COLUMN,
    TAG_EDITS_COLUMN,
)
_MAX_TAG_LENGTH = 100


class TagPolicyError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


def parse_tag_policy(value: object) -> TagPolicy:
    """Check a submitted policy; nothing is dropped silently."""
    if not isinstance(value, Mapping):
        raise TagPolicyError(
            "invalid_policy", msg("internal.tag_policy.tag_policy_must_object")
        )
    raw = cast(Mapping[str, object], value)
    mode = raw.get("mode", "all")
    if not isinstance(mode, str) or mode not in TAG_POLICY_MODES:
        raise TagPolicyError(
            "invalid_mode", msg("settings.message.choose_all_preferred_or_selected")
        )
    raw_sources = raw.get("sources", [])
    if not isinstance(raw_sources, list):
        raise TagPolicyError(
            "invalid_sources", msg("internal.arguments.sources_must_list")
        )
    sources: list[str] = []
    for item in cast(list[object], raw_sources):
        if not isinstance(item, str) or item not in SITES:
            raise TagPolicyError(
                "invalid_sources", msg("settings.message.source_cannot_give_tags")
            )
        if item in sources:
            raise TagPolicyError(
                "duplicate_source", msg("common.message.each_source_can_in_list")
            )
        sources.append(item)
    raw_exclude = raw.get("exclude", [])
    if not isinstance(raw_exclude, list):
        raise TagPolicyError(
            "invalid_exclude", msg("internal.tag_policy.excluded_tags_must_list")
        )
    exclude_items = cast(list[object], raw_exclude)
    if len(exclude_items) > MAX_TAG_EDITS:
        raise TagPolicyError(
            "invalid_exclude", msg("internal.tag_policy.too_many_excluded_tags")
        )
    for item in exclude_items:
        if not isinstance(item, str) or len(item) > _MAX_TAG_LENGTH or "," in item:
            raise TagPolicyError(
                "invalid_exclude", msg("internal.tag_policy.excluded_tag_not_valid")
            )
    exclude = tuple(clean_tags(cast(list[str], exclude_items)))
    return TagPolicy(mode, tuple(sources) if mode != "all" else (), exclude)


def _others_enabled() -> bool:
    return setting_enabled(database.get_setting(SOURCE_TAGS_SETTING))


def _display_name(site: str) -> str:
    provider = get_provider(site)
    return provider.display_name if provider is not None else site


def tag_sources_payload(row: Mapping[str, object]) -> dict[str, object]:
    """What Game details shows about the tags of one stored game row."""
    others_enabled = _others_enabled()
    policy = normalize_tag_policy(row.get(TAG_POLICY_COLUMN))
    edits, lists = explicit_edits(row, others_enabled=others_enabled)
    contributing = contributors(policy, lists, others_enabled)
    tags = split_tags(row.get("tags")) or []
    origins = tag_origins(tags, lists, contributing)
    added = {tag_key(tag) for tag in edits.added}
    excluded = {tag_key(tag) for tag in policy.exclude}
    visible = {tag_key(tag) for tag in tags}
    listed_anywhere = {tag_key(tag) for site in SITES for tag in lists[site] or []}
    return {
        "success": True,
        "policy": tag_policy_payload(policy),
        "is_default": policy.is_default,
        "policy_written": tag_policy_written(row.get(TAG_POLICY_COLUMN)),
        "others_enabled": others_enabled,
        "locked": is_field_locked(row, "tags"),
        "sources": [
            {
                "site": site,
                "display_name": _display_name(site),
                "has_list": lists[site] is not None,
                "tags": list(lists[site] or []),
                "contributing": site in contributing,
                # Off by the switch "Add tags from other sources".
                "gated": site != "f95" and not others_enabled,
            }
            for site in SITES
        ],
        "tags": [
            {
                "tag": tag,
                "sources": origins.get(tag_key(tag), []),
                "personal": tag_key(tag) in added,
                "excluded": tag_key(tag) in excluded,
            }
            for tag in tags
        ],
        # Removed tags that a source still lists: these can be restored.
        "removed": [
            tag
            for tag in edits.removed
            if tag_key(tag) in listed_anywhere and tag_key(tag) not in visible
        ],
    }


class TagPolicyMixin(ApiBase):
    def _remember_tag_undo(
        self, game_id: int, before: Mapping[str, object], after: Mapping[str, object]
    ) -> str:
        token = secrets.token_urlsafe(18)
        with self._field_order_undo_lock:
            store = self._tag_policy_undo
            store[token] = (
                game_id,
                {key: before.get(key) for key in _UNDO_COLUMNS},
                {
                    **{key: after.get(key) for key in _UNDO_COLUMNS},
                    "locked": is_field_locked(after, "tags"),
                },
            )
            while len(store) > _UNDO_LIMIT:
                _ = store.popitem(last=False)
        return token

    def _tag_change_result(
        self,
        game_id: int,
        written: tuple[dict[str, object], dict[str, object]],
    ) -> dict[str, object]:
        before, after = written
        changed = any(before.get(key) != after.get(key) for key in _UNDO_COLUMNS)
        token = self._remember_tag_undo(game_id, before, after) if changed else ""
        payload = tag_sources_payload(after)
        payload.update(
            changed=changed,
            undo_token=token,
            tags_text=str(after.get("tags") or ""),
            changed_game_ids=[game_id] if changed else [],
        )
        return payload

    def get_game_tag_sources(self, game_id: object) -> dict[str, object]:
        """Where each tag of a game comes from, and its tag policy (read-only)."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        written = database.change_game_tags(gid, lambda _row: None)
        if written is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        return tag_sources_payload(written[0])

    def set_game_tag_policy(self, game_id: object, policy: object) -> dict[str, object]:
        """Save a game's tag policy and merge its tags under it now.

        While the tags are locked the policy is saved and the tags stay as
        they are until unlock. Returns an Undo token.
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        try:
            parsed = parse_tag_policy(policy)
        except TagPolicyError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        return self._apply_tag_policy(gid, parsed)

    def reset_game_tag_policy(self, game_id: object) -> dict[str, object]:
        """Return a game to the default tag policy; removed tags stay removed."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        return self._apply_tag_policy(gid, DEFAULT_TAG_POLICY)

    def _apply_tag_policy(self, gid: int, policy: TagPolicy) -> dict[str, object]:
        others_enabled = _others_enabled()

        def change(row: dict[str, object]) -> dict[str, object]:
            encoded = encode_tag_policy(policy)
            if not tag_policy_written(row.get(TAG_POLICY_COLUMN)) and policy.is_default:
                # Never written and still the default: nothing to record.
                return {}
            updates: dict[str, object] = {}
            if row.get(TAG_POLICY_COLUMN) != encoded:
                updates[TAG_POLICY_COLUMN] = encoded
            if not is_field_locked(row, "tags"):
                updates.update(
                    reconcile_row(
                        row,
                        {},
                        others_enabled=others_enabled,
                        policy=policy,
                        force_edits=True,
                    )
                )
            return updates

        written = database.change_game_tags(gid, change)
        if written is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        return self._tag_change_result(gid, written)

    def restore_game_tag(self, game_id: object, tag: object) -> dict[str, object]:
        """Stop treating a tag as removed by the user; its sources give it again."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        if not isinstance(tag, str) or not tag_key(tag):
            return {
                "success": False,
                "error": msg("internal.tag_policy.invalid_tag"),
                "error_code": "invalid_tag",
            }
        key = tag_key(tag)
        others_enabled = _others_enabled()
        locked = False

        def change(row: dict[str, object]) -> dict[str, object]:
            nonlocal locked
            if is_field_locked(row, "tags"):
                locked = True
                return {}
            edits, _lists = explicit_edits(row, others_enabled=others_enabled)
            removed = tuple(item for item in edits.removed if tag_key(item) != key)
            return reconcile_row(
                row,
                {},
                others_enabled=others_enabled,
                edits=TagEdits(removed, edits.added, edits.visible),
            )

        written = database.change_game_tags(gid, change)
        if written is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        if locked:
            return {
                "success": False,
                "error": msg("game.message.unlock_tags_before_restore_tag"),
                "error_code": "field_locked",
            }
        return self._tag_change_result(gid, written)

    def undo_game_tag_change(self, token: object) -> dict[str, object]:
        """Put back a game's tags and tag policy, if nothing changed them since."""
        if not isinstance(token, str) or not token:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_undo_token"),
            }
        with self._field_order_undo_lock:
            entry = self._tag_policy_undo.pop(token, None)
        if entry is None:
            return {
                "success": False,
                "error": msg("common.message.change_can_no_longer_undone"),
                "error_code": "undo_expired",
            }
        gid, before, after = entry
        conflict = False

        def change(row: dict[str, object]) -> dict[str, object]:
            nonlocal conflict
            if is_field_locked(row, "tags") != after["locked"] or any(
                row.get(key) != after.get(key) for key in _UNDO_COLUMNS
            ):
                conflict = True
                return {}
            updates = {key: before.get(key) for key in _UNDO_COLUMNS}
            for key in (TAG_POLICY_COLUMN, TAG_EDITS_COLUMN):
                if not updates[key] and after.get(key):
                    updates[key] = "{}"
            return updates

        written = database.change_game_tags(gid, change)
        if written is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        if conflict:
            return {
                "success": False,
                "error": msg("game.message.tags_changed_again_since"),
                "error_code": "changed_since",
            }
        payload = tag_sources_payload(written[1])
        payload.update(
            changed=True,
            tags_text=str(written[1].get("tags") or ""),
            changed_game_ids=[gid],
        )
        return payload


def user_tag_edit_fields(
    stored: Mapping[str, object], fields: Mapping[str, object]
) -> dict[str, object]:
    """The `tag_edits` value to save with a user's tag edit, or {}.

    Only an edit marked as the user's (`tags_user_edited`) that does not
    bring its own edit record (an Undo does) is recorded.
    """
    if (
        "tags" not in fields
        or TAG_EDITS_COLUMN in fields
        or not fields.get("tags_user_edited")
    ):
        return {}
    raw = fields["tags"]
    if isinstance(raw, list):
        edited = [str(item) for item in cast(list[object], raw)]
    else:
        edited = split_tags(raw) or []
    return {
        TAG_EDITS_COLUMN: user_edit_record(
            stored, edited, others_enabled=_others_enabled()
        )
    }
