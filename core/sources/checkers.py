# SPDX-License-Identifier: GPL-3.0-or-later
"""Registry-backed version checkers for `check_all_updates` (design D8)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast, final

from core import database, extension_bridge, game_lookup, lewdcorner, lewdcorner_updates
from core.api_mixins.types import GameRecord
from core.f95zone import extract_thread_id
from core.sources.base import UpdateCheckContext
from core.store_links import coerce_store_links
from core.versions import normalize_version


@final
class LcVersionChecker:
    """LewdCorner feed and thread update checker."""

    site: str = "lc"
    check_order: int = 0

    def select(
        self,
        games: Sequence[Mapping[str, object]],
        *,
        lc_enabled: bool = False,
        catalog_enabled: bool = True,
        refresh_info: bool = False,
    ) -> list[dict[str, object]]:
        _ = catalog_enabled
        if refresh_info:
            return []
        return [
            dict(game)
            for game in games
            if isinstance(game.get("id"), int)
            and lewdcorner.lc_active(game, lc_enabled)
        ]

    def run(
        self,
        selected: Sequence[Mapping[str, object]],
        ctx: UpdateCheckContext,
    ) -> None:
        if not selected:
            return
        lc_games: dict[int, Mapping[str, object]] = {
            int(str(game["id"])): game for game in selected
        }
        lc_only = {
            game_id for game_id, game in lc_games.items() if not game.get("f95_url")
        }
        # A library-wide check saves the feed cursor, so it also stores the
        # feed items of the Archived LC games it leaves out (no request, no
        # result); else the cursor would hide them once they are unarchived.
        archived_lc_games = {
            int(str(game["id"])): game
            for game in ctx.archived_games
            if ctx.game_ids is None
            and not ctx.refresh_info
            and isinstance(game.get("id"), int)
            and lewdcorner.lc_active(game, ctx.lc_enabled)
        }

        lc_urls = {
            game_id: lewdcorner.normalize_thread_url(game.get("lc_url"))
            for game_id, game in lc_games.items()
        }
        lc_catalog = game_lookup.lc_thread_entries(
            [lewdcorner.extract_thread_id(url) for url in lc_urls.values()]
        )
        feed_read = lewdcorner_updates.FeedRead({})
        feed_error: lewdcorner.LcUpdateError | None = None
        if extension_bridge.is_available(site="lc"):
            try:
                feed_read = lewdcorner_updates.read_feed(ctx.is_cancelled)
            except lewdcorner.LcUpdateError as exc:
                feed_error = exc
        feed = feed_read.items
        for game_id, game in lc_games.items():
            if ctx.is_cancelled():
                return
            url = lc_urls[game_id]
            thread_id = lewdcorner.extract_thread_id(url)
            result = lewdcorner_updates.check_thread(
                game_id,
                url,
                game.get("lc_latest_version"),
                lc_catalog.get(thread_id, {}),
                feed_item=feed.get(thread_id),
                feed_error=feed_error,
            )
            ctx.lc_results[game_id] = result
            if game_id in lc_only:
                error_code = result.error.code if result.error else ""
                current = result.game or game
                version = (
                    str(current.get("latest_version") or "") if not result.error else ""
                )
                entry: dict[str, object] = {
                    "id": game_id,
                    "title": str(game.get("title") or ""),
                    **ctx.version_check_fields(current, version),
                    "newly_finished": result.newly_finished,
                    "newly_abandoned": result.newly_abandoned,
                    "error": str(result.error) if result.error else "",
                    "error_code": error_code,
                }
                if (
                    result.version_checked or result.newly_finished or result.error
                ) and not (ctx.automatic and error_code == "lc_extension_unavailable"):
                    ctx.append_result(entry)
                ctx.increment_checked()
        for game_id, game in archived_lc_games.items():
            if ctx.is_cancelled():
                return
            url = lewdcorner.normalize_thread_url(game.get("lc_url"))
            item = feed.get(lewdcorner.extract_thread_id(url))
            if item is not None:
                lewdcorner_updates.store_feed_item(
                    game_id, url, game.get("lc_latest_version"), item
                )
        # Only a check of every LC game applied the whole feed; the
        # cursor is saved once the whole check has finished.
        if ctx.game_ids is None:
            ctx.feed_cursor = feed_read.cursor


@final
class F95VersionChecker:
    """F95Zone thread update checker."""

    site: str = "f95"
    check_order: int = 1

    def select(
        self,
        games: Sequence[Mapping[str, object]],
        *,
        lc_enabled: bool = False,
        catalog_enabled: bool = True,
        refresh_info: bool = False,
    ) -> list[dict[str, object]]:
        _ = (lc_enabled, catalog_enabled, refresh_info)
        selected: list[dict[str, object]] = []
        for game in games:
            game_id = game.get("id")
            url = game.get("f95_url")
            if (
                not isinstance(game_id, int)
                or not isinstance(url, str)
                or not url.strip()
            ):
                continue
            selected.append(dict(game))
        return selected

    def run(
        self,
        selected: Sequence[Mapping[str, object]],
        ctx: UpdateCheckContext,
    ) -> None:
        games_with_url: list[GameRecord] = []
        empty_f95_tag_ids: set[int] = set()
        for game in selected:
            game_id = int(str(game["id"]))
            url = str(game.get("f95_url") or "").strip()
            baseline = game.get("f95_tags")
            if (
                not ctx.refresh_info
                and isinstance(baseline, str)
                and not baseline.strip()
            ):
                empty_f95_tag_ids.add(game_id)
            games_with_url.append(
                {
                    "id": game_id,
                    "title": str(game.get("title") or ""),
                    "version": str(game.get("version") or ""),
                    "f95_url": url,
                    "exe_path": str(game.get("exe_path") or ""),
                    "latest_version": str(game.get("latest_version") or ""),
                    "f95_latest_version": str(
                        game.get("f95_latest_version")
                        or (
                            game.get("latest_version")
                            if not game.get("latest_site")
                            else ""
                        )
                        or ""
                    ),
                    "skipped_version": str(game.get("skipped_version") or ""),
                    "thread_completed": bool(game.get("thread_completed")),
                    "play_status": str(game.get("play_status") or ""),
                }
            )

        games_by_url = {g["f95_url"]: g for g in games_with_url}
        next_title_by_url = {
            g["f95_url"]: nxt["title"]
            for g, nxt in zip(games_with_url, games_with_url[1:], strict=False)
        }
        urls = [game["f95_url"] for game in games_with_url]
        f95_catalog = game_lookup.f95_thread_entries(
            [extract_thread_id(url) for url in urls]
        )
        f95_checked = 0
        ctx.set_current(games_with_url[0]["title"] if games_with_url else "")

        def check_callback(url: str, result: object) -> bool:
            nonlocal f95_checked
            game = games_by_url.get(url)
            if not game:
                return True

            if ctx.is_cancelled():
                return False  # Stop checking

            result_dict = ctx.coerce_dict(result)
            if result_dict is None:
                result_dict = {}

            current: Mapping[str, object] = game
            winner = ""
            lc_result = ctx.lc_results.get(game["id"])
            newly_finished = bool(lc_result and lc_result.newly_finished)
            newly_abandoned = bool(lc_result and lc_result.newly_abandoned)
            abandoned_ids: list[int] = []
            thread_metadata: dict[str, object] | None = None
            catalog_entry = f95_catalog.get(extract_thread_id(url), {})
            # Previous rating of each game whose rating a page read changed.
            rating_previous: dict[int, dict[str, object]] = {}
            wishlisted = not str(game.get("exe_path") or "").strip()
            callback_error = str(result_dict.get("error") or "")
            callback_error_code = str(result_dict.get("code") or "")
            callback_fallback = result_dict.get("browser_fallback")
            callback_browser_fallback = (
                str(callback_fallback)
                if callback_fallback in ("unavailable", "failed", "logged_out")
                else ""
            )
            if not result_dict.get("success"):
                # Same guidance as a single check, so the results list
                # says what to do about blocked and login pages.
                callback_error = str(
                    ctx.build_scraper_error(result_dict, "Update check failed")["error"]
                )

            if result_dict.get("success") and ctx.is_actionable_version(
                result_dict.get("version")
            ):
                remote_version = str(result_dict.get("version") or "").strip()
                try:
                    stored = lewdcorner_updates.store_f95_version(
                        game["id"],
                        url,
                        remote_version,
                        catalog_entry,
                        fallback_states=cast(
                            database.ThreadStates | None,
                            lc_result.states if lc_result else None,
                        ),
                        page_read=database.thread_states_from(result_dict) is not None,
                    )
                    if stored is not None:
                        saved, stored_abandoned = stored
                        newly_abandoned = newly_abandoned or stored_abandoned
                        current = saved
                        winner = str(saved.get("latest_version") or "")
                        wishlisted = not str(saved.get("exe_path") or "").strip()
                except Exception as exc:
                    callback_error = f"Failed to save update data: {exc}"
                    callback_error_code = "db_write_failed"
                # A page fallback already read the thread; store what it
                # found for this game too, not only wishlist prefixes.
                page_metadata = any(
                    key in result_dict
                    for key in (
                        "thread_main_post_checked_at",
                        "thread_completed",
                        "screenshots",
                        "store_links",
                    )
                )
                if (
                    not callback_error
                    and not page_metadata
                    and wishlisted
                    and str(game.get("f95_latest_version") or "").strip()
                    and normalize_version(game.get("f95_latest_version"))
                    != normalize_version(remote_version)
                ):
                    try:
                        metadata = ctx.get_f95_thread_metadata(url)
                        thread_metadata = metadata
                        if metadata and metadata.get("success"):
                            _ = ctx.record_f95_page_values(url, metadata)
                            finished_ids = ctx.update_thread_edit_metadata(
                                url, metadata, abandoned_ids
                            )
                            newly_finished = (
                                newly_finished or game["id"] in finished_ids
                            )
                            rating_previous.update(ctx.store_f95_rating(url, metadata))
                    except Exception:
                        pass
            elif result_dict.get("success"):
                callback_error = "Could not extract a version from thread"
                callback_error_code = "extract_failed"

            # A page fallback may have read the thread even when its
            # version could not be used: keep the Completed flag,
            # screenshots, links and edit metadata it found.
            if any(
                key in result_dict
                for key in (
                    "thread_main_post_checked_at",
                    "thread_completed",
                    "screenshots",
                    "store_links",
                    "cover_image",
                    "rating",
                )
            ):
                _ = ctx.record_f95_page_values(url, result_dict)
            if any(
                key in result_dict
                for key in ("thread_completed", "screenshots", "store_links")
            ):
                try:
                    finished_ids = ctx.update_thread_edit_metadata(
                        url, result_dict, abandoned_ids
                    )
                    newly_finished = newly_finished or (
                        wishlisted and game["id"] in finished_ids
                    )
                except Exception:
                    pass
                try:
                    rating_previous.update(ctx.store_f95_rating(url, result_dict))
                except Exception:
                    pass

            info_previous: dict[str, object] = {}
            if ctx.refresh_info and not ctx.is_cancelled():
                try:
                    if thread_metadata is None:
                        if "cover_image" in result_dict and (
                            "thread_main_post_checked_at" in result_dict
                        ):
                            # The page fallback already read the thread.
                            thread_metadata = dict(result_dict)
                            thread_metadata["success"] = True
                        else:
                            thread_metadata = ctx.get_f95_thread_metadata(url)
                    if thread_metadata and thread_metadata.get("success"):
                        for game_id, old in ctx.store_f95_rating(
                            url, thread_metadata
                        ).items():
                            _ = rating_previous.setdefault(game_id, old)
                        info_previous.update(
                            ctx.refresh_f95_info(url, thread_metadata).get(
                                game["id"], {}
                            )
                        )
                except Exception:
                    pass  # A failed thread read keeps the current info.
                info_previous.update(rating_previous.get(game["id"], {}))

            if game["id"] in empty_f95_tag_ids and not ctx.is_cancelled():
                tag_source = catalog_entry
                if thread_metadata and thread_metadata.get("success"):
                    tag_source = thread_metadata
                elif "thread_main_post_checked_at" in result_dict:
                    tag_source = result_dict
                if tags := tag_source.get("tags"):
                    _ = ctx.fill_empty_f95_tags(url, tags)

            note = ""
            if lc_result:
                if callback_error and lc_result.version_checked and lc_result.game:
                    note = callback_error
                    current = lc_result.game
                    winner = str(current.get("latest_version") or "")
                    callback_error = callback_error_code = callback_browser_fallback = (
                        ""
                    )
                elif lc_result.error and not (
                    ctx.automatic and lc_result.error.code == "lc_extension_unavailable"
                ):
                    note = str(lc_result.error)

            result_entry: dict[str, object] = {
                "id": game["id"],
                "title": game["title"],
                **ctx.version_check_fields(current, winner),
                "newly_finished": newly_finished,
                "newly_abandoned": newly_abandoned or game["id"] in abandoned_ids,
                "error": callback_error,
                "error_code": callback_error_code,
            }
            if note:
                result_entry["note"] = note
            if callback_browser_fallback:
                result_entry["browser_fallback"] = callback_browser_fallback
            if ctx.refresh_info:
                # Only a visible change counts; a new F95 tag
                # baseline alone is bookkeeping.
                result_entry["info_changed"] = any(
                    field in info_previous
                    for field in ("cover_image_path", "rating", "tags")
                )
                result_entry["previous"] = info_previous
            ctx.record_f95_result(result_entry, next_title_by_url.get(url, ""))
            f95_checked += 1
            return True

        bulk_results = ctx.check_f95_versions(urls, check_callback)
        batch_error_payload = ctx.coerce_dict(bulk_results.get("__batch_error__"))
        if batch_error_payload is None:
            batch_error_payload = {}

        batch_error = bool(batch_error_payload)
        ctx.batch_error = batch_error
        ctx.batch_error_payload = batch_error_payload

        if batch_error and f95_checked == 0 and bool(games_with_url):
            for game in games_with_url:
                ctx.append_result(
                    {
                        "id": game["id"],
                        "title": game["title"],
                        "current_version": game["version"],
                        "latest_version": "",
                        "has_update": False,
                        "error": str(
                            batch_error_payload.get(
                                "error", "Batch update check failed"
                            )
                        ),
                        "error_code": str(
                            batch_error_payload.get("code", "batch_failed")
                        ),
                    }
                )


@final
class RyuugamesVersionChecker:
    """Ryuugames catalog version checker (stores state in `game_source_state`)."""

    site: str = "ryuugames"
    check_order: int = 2

    def select(
        self,
        games: Sequence[Mapping[str, object]],
        *,
        lc_enabled: bool = False,
        catalog_enabled: bool = True,
        refresh_info: bool = False,
    ) -> list[dict[str, object]]:
        if refresh_info or not catalog_enabled:
            return []
        selected: list[dict[str, object]] = []
        for game in games:
            game_id = game.get("id")
            if not isinstance(game_id, int):
                continue
            if lewdcorner.lc_active(game, lc_enabled):
                continue
            if str(game.get("f95_url") or "").strip():
                continue
            ryuu_link = next(
                (
                    link
                    for link in coerce_store_links(game.get("links"))
                    if link["source"] == "ryuugames"
                ),
                None,
            )
            if ryuu_link is not None:
                selected.append(dict(game))
        return selected

    def run(
        self,
        selected: Sequence[Mapping[str, object]],
        ctx: UpdateCheckContext,
    ) -> None:
        for catalog_game in selected:
            ryuu_link = next(
                (
                    link
                    for link in coerce_store_links(catalog_game.get("links"))
                    if link["source"] == "ryuugames"
                ),
                None,
            )
            if ryuu_link is None:
                continue
            page_url = ryuu_link["url"]
            external_id = ryuu_link["id"]
            if ctx.is_cancelled():
                break
            ctx.set_current(str(catalog_game.get("title") or ""))
            try:
                resolved = game_lookup.resolve_page(page_url)
                remote = resolved["catalog_entry"].get("version")
                if ctx.is_actionable_version(remote):
                    game_id = int(str(catalog_game["id"]))
                    current = database.get_game(game_id)
                    if current is not None and not current.get("f95_url"):
                        version = str(remote).strip()
                        checked_at = database.utc_now_iso()
                        database.upsert_game_source_state(
                            game_id,
                            self.site,
                            external_id,
                            "own",
                            latest_version=version,
                            latest_at=checked_at,
                        )
                        _ = database.update_game(
                            game_id,
                            {
                                "latest_version": version,
                                "latest_site": self.site,
                            },
                        )
                        catalog_result: dict[str, object] = {
                            "id": game_id,
                            "title": str(current.get("title") or ""),
                            **ctx.version_check_fields(
                                {**current, "latest_site": self.site}, version
                            ),
                            "newly_finished": False,
                            "error": "",
                            "error_code": "",
                        }
                        ctx.append_result(catalog_result)
            except Exception:
                pass  # Catalog problems never fail a library update pass.
            finally:
                ctx.increment_checked()
                ctx.set_current("")
