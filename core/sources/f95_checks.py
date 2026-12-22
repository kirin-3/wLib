# SPDX-License-Identifier: GPL-3.0-or-later
"""F95 update-check steps: thread page reads and what they store.

The F95 version checker (`core/sources/checkers.py`) and the single-game
check in `core/api_mixins/` use these. Every F95 request goes through the
shared `Scraper` throttle (`core/scraper.py`); nothing here sends one.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from typing import Protocol, cast

from core import database
from core.database import is_archived
from core.f95_tags import fill_empty_f95_tags, split_tags
from core.f95zone import normalize_thread_url
from core.metadata_locks import is_field_locked
from core.sources.identity import F95_NOT_TURNED_OFF_SQL, f95_off_marker
from core.source_tags import (
    SETTING as SOURCE_TAGS_SETTING,
    TAG_EDITS_COLUMN,
    TAG_POLICY_COLUMN,
    parse_source_tags,
    reconcile_row,
    setting_enabled as source_tags_enabled,
)
from core.versions import has_update, normalize_version


class ResolveOutcome(Protocol):
    """The part of `service.ResolveResult` the F95 page steps read."""

    @property
    def previous_by_game(self) -> Mapping[int, Mapping[str, object]]: ...


class SourceResolver(Protocol):
    """The part of `SourceResolveService` the F95 page steps use."""

    def enqueue(
        self,
        game_ids: Sequence[int] | None = None,
        *,
        on_done: Callable[[], None] | None = None,
    ) -> None: ...

    def resolve_now(
        self,
        game_ids: Sequence[int] | None = None,
        *,
        force_fields: Mapping[int, frozenset[str]] | None = None,
        snapshot_previous: bool = False,
    ) -> ResolveOutcome: ...


def normalize_tags_csv(tags: object) -> str:
    if isinstance(tags, str):
        values: list[str] = [part.strip() for part in tags.split(",") if part.strip()]
    elif isinstance(tags, list):
        tag_items = cast(list[object], tags)
        values = [str(part).strip() for part in tag_items if str(part).strip()]
    else:
        values = []

    deduped: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(value)
    return ", ".join(deduped)


def fill_empty_tags(url: str, tags: object) -> list[int]:
    normalized_url = normalize_thread_url(url)
    thread_tags = split_tags(normalize_tags_csv(tags))
    if not normalized_url or not thread_tags:
        return []

    changed: list[int] = []
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        rows = cast(
            list[tuple[int, object, object, object, object, object, object]],
            conn.execute(
                "SELECT id, tags, f95_tags, user_f95_tags, source_tags, "
                + "metadata_locked, locked_fields FROM games WHERE f95_url = ? AND trim(f95_tags) = '' "
                + f"AND {F95_NOT_TURNED_OFF_SQL}",
                (normalized_url, f95_off_marker(normalized_url)),
            ).fetchall(),
        )
        for (
            game_id,
            current,
            baseline,
            kept,
            source_lists,
            metadata_locked,
            locked_fields,
        ) in rows:
            if is_field_locked(
                {
                    "metadata_locked": metadata_locked,
                    "locked_fields": locked_fields,
                },
                "tags",
            ):
                continue
            merged = fill_empty_f95_tags(
                split_tags(current) or [],
                split_tags(baseline),
                thread_tags,
                split_tags(kept) or [],
                parse_source_tags(source_lists),
            )
            if merged is not None:
                _ = conn.execute(
                    "UPDATE games SET tags = ?, f95_tags = ?, user_f95_tags = ? WHERE id = ?",
                    (*(", ".join(value) for value in merged), game_id),
                )
                changed.append(game_id)
    return changed


def update_thread_edit_metadata(
    url: str,
    metadata: Mapping[str, object],
    abandoned_ids: list[int] | None = None,
) -> list[int]:
    """Store what an F95 thread page read found; return newly finished ids.

    The ids of games that became newly abandoned are added to
    `abandoned_ids` when the caller passes a list.
    """
    normalized_url = normalize_thread_url(url)
    if not normalized_url:
        return []

    checked_at_value = str(metadata.get("thread_main_post_checked_at") or "").strip()
    has_edit_metadata = bool(checked_at_value)
    has_completion = "thread_completed" in metadata
    thread_states = database.thread_states_from(metadata)
    raw_screenshots = metadata.get("screenshots")
    incoming_screenshots: list[str] = []
    if isinstance(raw_screenshots, list):
        for item in cast(list[object], raw_screenshots):
            if isinstance(item, str) and item.strip():
                incoming_screenshots.append(item.strip())
    has_screenshots = len(incoming_screenshots) > 0
    from core.store_links import coerce_store_links

    incoming_links = coerce_store_links(metadata.get("store_links"))
    if not (
        has_edit_metadata
        or has_completion
        or thread_states
        or has_screenshots
        or incoming_links
    ):
        return []

    last_edit_raw = str(metadata.get("thread_main_post_last_edit_at") or "").strip()
    last_edit_value: str | None = last_edit_raw or None

    import json
    import sqlite3

    from core.database import get_connection, replace_game_links

    newly_finished_ids: list[int] = []
    link_game_ids: list[int] = []
    from core.sources.identity import uses_source
    from core.sources.legacy_state import reconcile_legacy_state

    updated_ids: list[int] = []
    updated_rows = 0
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        # Match the rows under the write lock: a URL edit that lands
        # between the match and the writes would get the old thread's data.
        _ = conn.execute("BEGIN IMMEDIATE")
        _ = cursor.execute(
            """SELECT id, f95_url, lc_url, lc_mode, thread_main_post_last_edit_at,
                      thread_main_post_checked_at, thread_completed, screenshots,
                      thread_onhold, thread_abandoned, thread_states_at, play_status, update_checks_off,
                      lc_thread_completed, metadata_locked, locked_fields
               FROM games WHERE f95_url = ? AND """
            + F95_NOT_TURNED_OFF_SQL,
            (normalized_url, f95_off_marker(normalized_url)),
        )
        games = cast(list[sqlite3.Row], cursor.fetchall())

        for game in games:
            game_id = cast(object, game["id"])
            if not isinstance(game_id, int):
                continue

            if incoming_links:
                link_game_ids.append(game_id)
            current_last_edit = cast(object, game["thread_main_post_last_edit_at"])
            current_checked_at = cast(object, game["thread_main_post_checked_at"])
            fields: dict[str, object] = {}
            if has_edit_metadata and (
                current_last_edit != last_edit_value
                or current_checked_at != checked_at_value
            ):
                fields["thread_main_post_last_edit_at"] = last_edit_value
                fields["thread_main_post_checked_at"] = checked_at_value
            if has_completion:
                completed = bool(metadata["thread_completed"])
                was_completed = bool(cast(object, game["thread_completed"]))
                if (
                    was_completed
                    and not completed
                    and uses_source(
                        {key: cast(object, game[key]) for key in game.keys()}, "lc"
                    )
                ):
                    # Either active site can mark this game complete. Keep the
                    # flag while the last LC read had the Completed prefix, or
                    # while no LC read has said (NULL).
                    completed = cast(object, game["lc_thread_completed"]) != 0
                if completed != was_completed:
                    fields["thread_completed"] = int(completed)
                    if completed:
                        newly_finished_ids.append(game_id)
            state_fields, newly_abandoned = database.thread_state_fields(
                {key: cast(object, game[key]) for key in game.keys()}, thread_states
            )
            fields.update(state_fields)
            if newly_abandoned and abandoned_ids is not None:
                abandoned_ids.append(game_id)
            if has_screenshots and not is_field_locked(
                {
                    "metadata_locked": cast(object, game["metadata_locked"]),
                    "locked_fields": cast(object, game["locked_fields"]),
                },
                "screenshots",
            ):
                try:
                    stored_raw = cast(object, game["screenshots"])
                    parsed_screenshots = cast(
                        object, json.loads(str(stored_raw or "[]"))
                    )
                    if isinstance(parsed_screenshots, list):
                        stored_values = cast(list[object], parsed_screenshots)
                    else:
                        stored_values = []
                except (ValueError, TypeError):
                    stored_values = []
                if stored_values != incoming_screenshots:
                    fields["screenshots"] = json.dumps(incoming_screenshots)
            if not fields:
                continue

            set_clause = ", ".join(f"{field} = ?" for field in fields)
            _ = cursor.execute(
                f"UPDATE games SET {set_clause} WHERE id = ?",
                (*fields.values(), game_id),
            )
            updated_rows += 1
            updated_ids.append(game_id)

        for game_id in link_game_ids:
            replace_game_links(game_id, "f95_post", incoming_links, connection=conn)
        if updated_ids:
            # The F95 and LC state rows follow the status columns.
            _ = reconcile_legacy_state(updated_ids, connection=conn)
        if updated_rows or link_game_ids:
            conn.commit()

    return newly_finished_ids


def build_scraper_error(
    payload: object, fallback_message: str
) -> dict[str, str | bool]:
    code: str | None = None
    message = fallback_message
    browser_fallback: str | None = None

    if isinstance(payload, dict):
        payload_dict = cast(dict[str, object], payload)
        code_value = payload_dict.get("code")
        if isinstance(code_value, str) and code_value.strip():
            code = code_value.strip()
        message = str(
            payload_dict.get("error") or payload_dict.get("message") or fallback_message
        )
        fallback_value = payload_dict.get("browser_fallback")
        if fallback_value in ("unavailable", "failed", "logged_out"):
            browser_fallback = cast(str, fallback_value)
    elif isinstance(payload, str) and payload.strip():
        message = payload.strip()

    result = {"success": False, "error": message}
    if code:
        result["error_code"] = code
    if browser_fallback is not None:
        result["browser_fallback"] = browser_fallback

    if code == "blocked":
        if browser_fallback == "unavailable":
            result["error"] = (
                f"{message}. Keep a browser with the wLib extension open and try again."
            )
        elif browser_fallback == "failed":
            result["error"] = (
                f"{message}. Open F95Zone in that browser, complete any "
                "check it shows, and try again."
            )
        elif browser_fallback is None:
            result["error"] = (
                f"{message}. F95Zone is challenging HTTP requests; try again later."
            )
    elif code == "login_required":
        if browser_fallback == "unavailable":
            result["error"] = (
                f"{message}. The wLib browser extension is not connected; "
                "keep the browser where it is installed open and try again."
            )
        elif browser_fallback == "logged_out":
            result["error"] = (
                f"{message}. The wLib extension loaded it without an F95Zone "
                "login. Log in to F95Zone in that browser and keep an "
                "F95Zone tab open."
            )
        elif browser_fallback == "failed":
            result["error"] = (
                f"{message}. The wLib extension could not load it; try again."
            )
        else:
            result["error"] = (
                f"{message}. Log in to F95Zone in the browser where the wLib "
                "extension is installed."
            )
    elif code == "rate_limited":
        result["error"] = f"{message}; try again later."
    return result


def version_check_fields(game: Mapping[str, object], version: str) -> dict[str, object]:
    skipped = normalize_version(game.get("skipped_version"))
    archived = is_archived(game)
    return {
        "current_version": str(game.get("version") or ""),
        "latest_version": version,
        "latest_site": str(game.get("latest_site") or ""),
        "has_update": not database.updates_muted(game)
        and database.is_game_installed(game)
        and has_update(game.get("version"), version, game.get("skipped_version")),
        "skipped": bool(skipped) and skipped == normalize_version(version),
        "archived": archived,
        "checks_off": bool(game.get("update_checks_off")),
    }


class F95PageStore:
    """Stores F95 thread-page values and lets each game's sources decide.

    Holds the source resolver and the cover cache wake-up of the running app.
    """

    def __init__(
        self, resolver: SourceResolver, wake_covers: Callable[[], None]
    ) -> None:
        self.resolver: SourceResolver = resolver
        self.wake_covers: Callable[[], None] = wake_covers

    def record_page_values(
        self,
        url: str,
        metadata: Mapping[str, object],
        *,
        enqueue: bool = True,
    ) -> list[int]:
        """Store F95 thread-page values in `game_source_state` with their read time."""
        from core.sources.resolve import (
            extract_f95_page_values,
            store_page_values_for_url,
        )

        values = extract_f95_page_values(metadata)
        if not values:
            return []
        try:
            updated_ids = store_page_values_for_url("f95", url, values)
        except Exception:
            return []
        if enqueue and updated_ids:
            self.resolver.enqueue(updated_ids)
        return updated_ids

    def store_rating(
        self, url: str, metadata: Mapping[str, object]
    ) -> dict[int, dict[str, object]]:
        """Apply the thread page's F95 rating to each game with ``url``.

        The rating ("X.X/5 (count)", or "X.X/5" with no readable count)
        becomes the F95 source's value with the read time, and the game's
        rating then follows its sources (`game-sources`), so a game whose
        primary source is not F95 keeps that source's rating. A page with no
        rating changes nothing. Returns, for each game whose visible fields
        changed, their previous values for an Undo.
        """
        normalized_url = normalize_thread_url(url)
        raw_rating = metadata.get("rating")
        if (
            not normalized_url
            or isinstance(raw_rating, bool)
            or not isinstance(raw_rating, int | float)
            or not 0 < raw_rating <= 5
        ):
            return {}
        from core.sources.resolve import resolution_write_lock

        with resolution_write_lock:
            game_ids = self.record_page_values(
                normalized_url,
                {"rating": raw_rating, "rating_count": metadata.get("rating_count")},
                enqueue=False,
            )
            return self.resolve_for_undo(game_ids)

    def resolve_for_undo(
        self, game_ids: Sequence[int], force_fields: frozenset[str] | None = None
    ) -> dict[int, dict[str, object]]:
        """Resolve ``game_ids`` now; return each changed game's old visible values.

        ``force_fields`` take the chosen source value even when the user set
        them. A game whose only change is the rating read time is left out.
        """
        from core.sources.resolve import undo_values

        if not game_ids:
            return {}
        result = self.resolver.resolve_now(
            list(game_ids),
            force_fields={game_id: force_fields for game_id in game_ids}
            if force_fields
            else None,
            snapshot_previous=True,
        )
        previous: dict[int, dict[str, object]] = {}
        for game_id, snapshot in result.previous_by_game.items():
            values = undo_values(snapshot)
            if set(values) - {"rating_updated_at"}:
                previous[game_id] = values
        if any("cover_image_path" in values for values in previous.values()):
            self.wake_covers()
        return previous

    def refresh_info(
        self, url: str, metadata: Mapping[str, object]
    ) -> dict[int, dict[str, object]]:
        """Refresh the source fields and the F95 tags of each game with ``url``.

        The page values become the F95 source's values and the games'
        cover, rating and other source fields follow their sources
        (`game-sources`), so a field the user set stays. The thread's tags
        merge with the user's tag changes (``core.f95_tags``). Returns, for
        each game where a field changed, the previous values of only the
        changed fields. Only "Refresh F95 info" calls this.
        """
        normalized_url = normalize_thread_url(url)
        if not normalized_url:
            return {}
        from core.sources.resolve import resolution_write_lock

        with resolution_write_lock:
            return self._refresh_info_locked(normalized_url, metadata)

    def _refresh_info_locked(
        self, normalized_url: str, metadata: Mapping[str, object]
    ) -> dict[int, dict[str, object]]:
        recorded_ids = self.record_page_values(normalized_url, metadata, enqueue=False)
        f95_tags = split_tags(normalize_tags_csv(metadata.get("tags"))) or []

        import sqlite3

        from core.database import get_connection

        changes: dict[int, dict[str, object]] = {}
        others_enabled = source_tags_enabled(database.get_setting(SOURCE_TAGS_SETTING))
        with closing(get_connection()) as conn:
            conn.row_factory = sqlite3.Row
            _ = conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            _ = cursor.execute(
                "SELECT id, tags, f95_tags, user_f95_tags, tags_user_edited, source_tags, "
                + f"{TAG_POLICY_COLUMN}, {TAG_EDITS_COLUMN}, "
                + "metadata_locked, locked_fields FROM games WHERE f95_url = ? "
                + f"AND {F95_NOT_TURNED_OFF_SQL}",
                (normalized_url, f95_off_marker(normalized_url)),
            )
            for game in cast(list[sqlite3.Row], cursor.fetchall()):
                game_id = cast(object, game["id"])
                if not isinstance(game_id, int):
                    continue
                if is_field_locked(
                    {
                        "metadata_locked": cast(object, game["metadata_locked"]),
                        "locked_fields": cast(object, game["locked_fields"]),
                    },
                    "tags",
                ):
                    continue
                row = {str(key): cast(object, game[key]) for key in game.keys()}
                fields = reconcile_row(
                    row, {"f95": f95_tags}, others_enabled=others_enabled
                )
                # Undo restores the edit record too, so it is not read as an edit.
                previous = {
                    key: str(row.get(key) or "")
                    if key in ("tags", "user_f95_tags", TAG_EDITS_COLUMN)
                    else row.get(key)
                    for key in fields
                }
                if fields:
                    set_clause = ", ".join(f"{key} = ?" for key in fields)
                    _ = cursor.execute(
                        f"UPDATE games SET {set_clause} WHERE id = ?",
                        (*fields.values(), game_id),
                    )
                    changes[game_id] = previous
            if changes:
                conn.commit()
        # "Refresh F95 info" is the user's request for the source cover, so it
        # replaces a cover that drifted from its source, as it always did.
        refreshed = self.resolve_for_undo(
            recorded_ids, force_fields=frozenset({"cover_image_path"})
        )
        for game_id, old_values in refreshed.items():
            game_changes = changes.setdefault(game_id, {})
            for key, value in old_values.items():
                _ = game_changes.setdefault(key, value)
        return changes


def status_check_fields(
    game: Mapping[str, object], finished: bool, abandoned: bool
) -> dict[str, bool]:
    enabled = not game.get("update_checks_off")
    return {
        "newly_finished": enabled and finished,
        "newly_abandoned": enabled and abandoned,
    }
