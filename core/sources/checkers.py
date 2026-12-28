# SPDX-License-Identifier: GPL-3.0-or-later
"""Registry-backed version checkers for `check_all_updates` (design D8)."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import cast, final, override

from core import (
    database,
    extension_bridge,
    game_lookup,
    lewdcorner,
    lewdcorner_updates,
    scraper as f95_scraper,
)
from core.network_policy import request_allowed
from core.source_choices import site_enabled
from core.api_mixins.types import GameRecord
from core.f95zone import extract_thread_id
from core.messages import msg
from core.sources.base import (
    CheckError,
    CheckOptions,
    CheckProgress,
    CheckRunResult,
    CheckSink,
    F95Pages,
    F95Scraper,
    GameSourcesReader,
    LcCheckResultLike,
    SourceRef,
    SourceValues,
)
from core.sources.f95_checks import (
    build_scraper_error,
    fill_empty_tags,
    update_thread_edit_metadata,
    status_check_fields,
    version_check_fields,
)
from core.sources.health import classify_failure
from core.sources.identity import uses_thread
from core.tracking_policy import RolePolicy
from core.versions import actionable_remote_version, normalize_version


_HTTP_STATUS_RE = re.compile(r"\bHTTP\s+(\d{3})\b")


def _extract_http_status(payload: Mapping[str, object]) -> int | None:
    raw = payload.get("http_status")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    error_text = str(payload.get("error") or "")
    match = _HTTP_STATUS_RE.search(error_text)
    return int(match.group(1)) if match else None


def _f95_cooldown_retry_at() -> str:
    remaining = f95_scraper.f95_cooldown_remaining()
    if remaining <= 0:
        return ""
    return (datetime.now(UTC) + timedelta(seconds=remaining)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _string_key_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    return {str(key): item for key, item in cast(dict[object, object], value).items()}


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
        from core.sources.identity import uses_source

        _ = (lc_enabled, catalog_enabled)
        if refresh_info:
            return []
        return [
            dict(game)
            for game in games
            if isinstance(game.get("id"), int) and uses_source(game, "lc")
        ]

    def run(
        self,
        selected: Sequence[Mapping[str, object]],
        sink: CheckSink,
        options: CheckOptions,
    ) -> CheckRunResult:
        from core.sources.identity import uses_source

        lc_results: dict[int, LcCheckResultLike] = {}
        if not selected or not site_enabled(self.site):
            return CheckRunResult()
        if not request_allowed(site=self.site)[0]:
            return CheckRunResult()
        progress = sink.progress
        lc_games: dict[int, Mapping[str, object]] = {
            int(str(game["id"])): game for game in selected
        }
        # LC decides the status of a game that does not use an F95 thread.
        lc_only = {
            game_id
            for game_id, game in lc_games.items()
            if not uses_source(game, "f95")
        }
        # A library-wide check saves the feed cursors, so it also stores the
        # feed items of the muted LC games it leaves out (no request, no
        # result); else the cursors would hide them when checks resume.
        muted_lc_games = {
            int(str(game["id"])): game
            for game in options.muted_games
            if options.game_ids is None
            and not options.refresh_info
            and isinstance(game.get("id"), int)
            and uses_source(game, "lc")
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
        feed_attempted = False
        if not options.single and extension_bridge.is_available(site="lc"):
            feed_attempted = True
            try:
                feed_read = lewdcorner_updates.read_feed(progress.is_cancelled)
            except lewdcorner.LcUpdateError as exc:
                feed_error = exc
        feed = feed_read.items
        if feed_attempted and feed_error is None:
            sink.report_source_success(self.site, "versions")
        for game_id, game in lc_games.items():
            if progress.is_cancelled() or not site_enabled(self.site):
                return CheckRunResult(game_results=lc_results)
            if not request_allowed(site=self.site)[0]:
                return CheckRunResult(game_results=lc_results)
            url = lc_urls[game_id]
            thread_id = lewdcorner.extract_thread_id(url)
            result = lewdcorner_updates.check_thread(
                game_id,
                url,
                game.get("lc_latest_version"),
                lc_catalog.get(thread_id, {}),
                feed_item=feed.get(thread_id),
                feed_error=feed_error,
                single=options.single,
            )
            if not site_enabled(self.site) or not request_allowed(site=self.site)[0]:
                return CheckRunResult(game_results=lc_results)
            lc_results[game_id] = result
            err_code = result.error.code if result.error else ""
            note_code = result.note.code if result.note else ""
            lc_state = classify_failure(self.site, err_code) if err_code else None
            note_state = classify_failure(self.site, note_code) if note_code else None
            feed_state = (
                classify_failure(self.site, feed_error.code)
                if feed_error is not None
                else None
            )
            if options.automatic:
                # An automatic check hides a missing extension (often no
                # browser is open at startup), so it is no failure either.
                if err_code == "lc_extension_unavailable":
                    lc_state = None
                if note_code == "lc_extension_unavailable":
                    note_state = None
                if (
                    feed_error is not None
                    and feed_error.code == "lc_extension_unavailable"
                ):
                    feed_state = None
            if lc_state is not None:
                sink.report_source_failure(
                    self.site, "versions", lc_state, [game_id], code=err_code
                )
            elif note_state is not None:
                sink.report_source_failure(
                    self.site, "versions", note_state, [game_id], code=note_code
                )
            elif feed_state is not None and feed_error is not None:
                sink.report_source_failure(
                    self.site, "versions", feed_state, [game_id], code=feed_error.code
                )
            elif result.version_checked and (
                feed_attempted or options.single or result.note is None
            ):
                if extension_bridge.is_available(site="lc"):
                    sink.report_source_success(self.site, "versions")
            if game_id in lc_only:
                error_code = err_code
                current = result.game or game
                version = (
                    str(current.get("latest_version") or "") if not result.error else ""
                )
                entry: dict[str, object] = {
                    "id": game_id,
                    "title": str(game.get("title") or ""),
                    **version_check_fields(current, version),
                    **status_check_fields(
                        current, result.newly_finished, result.newly_abandoned
                    ),
                    "error": str(result.error) if result.error else "",
                    "error_code": error_code,
                }
                if result.error:
                    entry["site"] = self.site
                    if lc_state is not None:
                        entry["source_state"] = lc_state
                if result.note:
                    entry["note"] = str(result.note)
                if (
                    result.version_checked or result.newly_finished or result.error
                ) and not (
                    options.automatic and error_code == "lc_extension_unavailable"
                ):
                    progress.append_result(entry)
                progress.increment_checked()
        for game_id, game in muted_lc_games.items():
            if progress.is_cancelled():
                return CheckRunResult(game_results=lc_results)
            url = lewdcorner.normalize_thread_url(game.get("lc_url"))
            item = feed.get(lewdcorner.extract_thread_id(url))
            if item is not None:
                lewdcorner_updates.store_feed_item(
                    game_id, url, game.get("lc_latest_version"), item
                )
        # Only a check of every LC game applied the whole feed; the
        # cursors are saved once the whole check has finished.
        return CheckRunResult(
            feed_cursors=feed_read.cursors if options.game_ids is None else {},
            game_results=lc_results,
        )


@final
class F95VersionChecker:
    """F95Zone thread update checker.

    Every request goes through `scraper`, which keeps the shared F95 throttle
    of `core/scraper.py`. `pages` stores what a thread page read found.
    """

    site: str = "f95"
    check_order: int = 1

    def __init__(self, scraper: F95Scraper, pages: F95Pages) -> None:
        self.scraper: F95Scraper = scraper
        self.pages: F95Pages = pages

    def select(
        self,
        games: Sequence[Mapping[str, object]],
        *,
        lc_enabled: bool = False,
        catalog_enabled: bool = True,
        refresh_info: bool = False,
    ) -> list[dict[str, object]]:
        from core.sources.identity import uses_source

        _ = (lc_enabled, catalog_enabled, refresh_info)
        selected: list[dict[str, object]] = []
        for game in games:
            game_id = game.get("id")
            url = game.get("f95_url")
            if (
                not isinstance(game_id, int)
                or not isinstance(url, str)
                or not url.strip()
                # F95 turned off in Settings or for this game (design D11).
                or not uses_source(game, "f95")
            ):
                continue
            selected.append(dict(game))
        return selected

    def run(
        self,
        selected: Sequence[Mapping[str, object]],
        sink: CheckSink,
        options: CheckOptions,
    ) -> CheckRunResult:
        progress = sink.progress
        if not site_enabled(self.site) or not request_allowed(site=self.site)[0]:
            return CheckRunResult()
        lc_results = cast(
            Mapping[int, LcCheckResultLike], options.earlier_results.get("lc", {})
        )
        games_with_url: list[GameRecord] = []
        empty_f95_tag_ids: set[int] = set()
        for game in selected:
            game_id = int(str(game["id"]))
            url = str(game.get("f95_url") or "").strip()
            baseline = game.get("f95_tags")
            if (
                not options.refresh_info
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
                    "update_checks_off": bool(game.get("update_checks_off")),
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
        page_reads: dict[int, object] = {}
        progress.set_current(games_with_url[0]["title"] if games_with_url else "")

        def check_callback(url: str, result: object) -> bool:
            nonlocal f95_checked
            game = games_by_url.get(url)
            if not game:
                return True

            if (
                progress.is_cancelled()
                or not site_enabled(self.site)
                or not request_allowed(site=self.site)[0]
            ):
                return False  # Stop checking and discard stale results

            result_dict = _string_key_dict(result)
            if result_dict is None:
                result_dict = {}

            if (
                options.single
                and result_dict.get("success")
                and actionable_remote_version(result_dict.get("version"))
            ):
                page_reads[game["id"]] = result_dict

            current: Mapping[str, object] = game
            winner = ""
            lc_result = lc_results.get(game["id"])
            newly_finished = bool(lc_result and lc_result.newly_finished)
            newly_abandoned = bool(lc_result and lc_result.newly_abandoned)
            abandoned_ids: list[int] = []
            thread_metadata: dict[str, object] | None = None
            catalog_entry = f95_catalog.get(extract_thread_id(url), {})
            # Previous rating of each game whose rating a page read changed.
            rating_previous: dict[int, dict[str, object]] = {}
            wishlisted = database.is_game_wishlisted(game)
            callback_error = str(result_dict.get("error") or "")
            callback_error_code = str(result_dict.get("code") or "")
            callback_http_status = _extract_http_status(result_dict)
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
                    build_scraper_error(
                        result_dict, msg("library.update_check.update_check_failed")
                    )["error"]
                )
            f95_version_state = (
                classify_failure(
                    self.site,
                    callback_error_code,
                    http_status=callback_http_status,
                    browser_fallback=callback_browser_fallback or None,
                )
                if not result_dict.get("success")
                else None
            )
            if f95_version_state is not None:
                sink.report_source_failure(
                    self.site,
                    "versions",
                    f95_version_state,
                    [game["id"]],
                    code=callback_error_code
                    or (f"http_{callback_http_status}" if callback_http_status else ""),
                    retry_at=(
                        _f95_cooldown_retry_at()
                        if f95_version_state == "cooldown"
                        else ""
                    ),
                )
            else:
                sink.report_source_success(self.site, "versions")

            if result_dict.get("success") and actionable_remote_version(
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
                        wishlisted = database.is_game_wishlisted(saved)
                except Exception as exc:
                    callback_error = msg(
                        "updates.message.failed_to_save_update_data", reason=exc
                    )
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
                    not options.single
                    and not callback_error
                    and not page_metadata
                    and wishlisted
                    and str(game.get("f95_latest_version") or "").strip()
                    and normalize_version(game.get("f95_latest_version"))
                    != normalize_version(remote_version)
                ):
                    try:
                        metadata = self._thread_metadata(url)
                        thread_metadata = metadata
                        if metadata and metadata.get("success"):
                            if not options.refresh_info:
                                _ = self.pages.record_page_values(url, metadata)
                            finished_ids = update_thread_edit_metadata(
                                url, metadata, abandoned_ids
                            )
                            newly_finished = (
                                newly_finished or game["id"] in finished_ids
                            )
                            rating_previous.update(
                                self.pages.store_rating(url, metadata)
                            )
                    except Exception:
                        pass
            elif result_dict.get("success"):
                callback_error = msg(
                    "updates.message.could_not_extract_version_from_thread"
                )
                callback_error_code = "extract_failed"

            # A page fallback may have read the thread even when its
            # version could not be used: keep the Completed flag,
            # screenshots, links and edit metadata it found.
            # A refresh records the reused page while collecting Undo. Publishing
            # it here would let the rating or background pass apply its cover.
            reuse_page = (
                "cover_image" in result_dict
                and "thread_main_post_checked_at" in result_dict
            )
            if not (options.refresh_info and reuse_page) and any(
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
                _ = self.pages.record_page_values(url, result_dict)
            if options.single or any(
                key in result_dict
                for key in ("thread_completed", "screenshots", "store_links")
            ):
                try:
                    finished_ids = update_thread_edit_metadata(
                        url, result_dict, abandoned_ids
                    )
                    newly_finished = newly_finished or (
                        wishlisted and game["id"] in finished_ids
                    )
                except Exception:
                    pass
                try:
                    rating_previous.update(self.pages.store_rating(url, result_dict))
                except Exception:
                    pass

            info_previous: dict[str, object] = {}
            if options.refresh_info and not progress.is_cancelled():
                try:
                    if thread_metadata is None:
                        if reuse_page:
                            # The page fallback already read the thread.
                            thread_metadata = dict(result_dict)
                            thread_metadata["success"] = True
                        else:
                            thread_metadata = self._thread_metadata(url)
                    if thread_metadata and thread_metadata.get("success"):
                        sink.report_source_success(self.site, "values")
                        for game_id, old in self.pages.store_rating(
                            url, thread_metadata
                        ).items():
                            _ = rating_previous.setdefault(game_id, old)
                        info_previous.update(
                            self.pages.refresh_info(url, thread_metadata).get(
                                game["id"], {}
                            )
                        )
                    elif thread_metadata is not None:
                        meta_code = str(thread_metadata.get("code") or "")
                        meta_fb = thread_metadata.get("browser_fallback")
                        meta_state = classify_failure(
                            self.site,
                            meta_code,
                            http_status=_extract_http_status(thread_metadata),
                            browser_fallback=(
                                str(meta_fb)
                                if meta_fb in ("unavailable", "failed", "logged_out")
                                else None
                            ),
                        )
                        if meta_state is not None:
                            sink.report_source_failure(
                                self.site,
                                "values",
                                meta_state,
                                [game["id"]],
                                code=meta_code,
                                retry_at=(
                                    _f95_cooldown_retry_at()
                                    if meta_state == "cooldown"
                                    else ""
                                ),
                            )
                        else:
                            sink.report_source_success(self.site, "values")
                except Exception:
                    pass  # A failed thread read keeps the current info.
                info_previous.update(rating_previous.get(game["id"], {}))

            if (
                not options.single
                and game["id"] in empty_f95_tag_ids
                and not progress.is_cancelled()
            ):
                tag_source = catalog_entry
                if thread_metadata and thread_metadata.get("success"):
                    tag_source = thread_metadata
                elif "thread_main_post_checked_at" in result_dict:
                    tag_source = result_dict
                if tags := tag_source.get("tags"):
                    _ = fill_empty_tags(url, tags)

            note = ""
            if lc_result:
                if callback_error and lc_result.version_checked and lc_result.game:
                    note = callback_error
                    current = lc_result.game
                    winner = str(current.get("latest_version") or "")
                    callback_error = callback_error_code = callback_browser_fallback = (
                        ""
                    )
                elif lc_result.note and options.single:
                    note = str(lc_result.note)
                elif lc_result.error and not (
                    options.automatic
                    and lc_result.error.code == "lc_extension_unavailable"
                ):
                    note = str(lc_result.error)

            result_entry: dict[str, object] = {
                "id": game["id"],
                "title": game["title"],
                **version_check_fields(current, winner),
                **status_check_fields(
                    current,
                    newly_finished,
                    newly_abandoned or game["id"] in abandoned_ids,
                ),
                "error": callback_error,
                "error_code": callback_error_code,
            }
            if callback_error:
                result_entry["site"] = self.site
                entry_state = classify_failure(
                    self.site,
                    callback_error_code,
                    http_status=callback_http_status,
                    browser_fallback=callback_browser_fallback or None,
                )
                if entry_state is not None:
                    result_entry["source_state"] = entry_state
            if note:
                result_entry["note"] = note
            if callback_browser_fallback:
                result_entry["browser_fallback"] = callback_browser_fallback
            if options.refresh_info:
                # Only a visible change counts; a new F95 tag
                # baseline alone is bookkeeping.
                result_entry["info_changed"] = any(
                    field in info_previous
                    for field in ("cover_image_path", "rating", "tags")
                )
                result_entry["previous"] = info_previous
            progress.finish_game(result_entry, next_title_by_url.get(url, ""))
            f95_checked += 1
            return True

        if options.single:
            for url in urls:
                _ = check_callback(
                    url, self.scraper.get_thread_version(url, include_metadata=True)
                )
            return CheckRunResult(game_results=page_reads)

        bulk_results = _string_key_dict(
            self.scraper.check_versions(urls, check_callback)
        )
        batch_error_payload = _string_key_dict(
            (bulk_results or {}).get("__batch_error__")
        )
        if batch_error_payload is None:
            batch_error_payload = {}

        if batch_error_payload and f95_checked == 0 and bool(games_with_url):
            message = str(
                batch_error_payload.get(
                    "error", msg("updates.message.batch_update_check_failed")
                )
            )
            code = str(batch_error_payload.get("code", "batch_failed"))
            raw_fb = batch_error_payload.get("browser_fallback")
            fallback = (
                str(raw_fb)
                if raw_fb in ("unavailable", "failed", "logged_out")
                else None
            )
            http_status = _extract_http_status(batch_error_payload)
            for game in games_with_url:
                sink.report_error(
                    game,
                    self.site,
                    CheckError(
                        message,
                        code,
                        http_status=http_status,
                        browser_fallback=fallback,
                    ),
                )
        return CheckRunResult(batch_error_payload=batch_error_payload)

    def _thread_metadata(self, url: str) -> dict[str, object] | None:
        return _string_key_dict(self.scraper.get_thread_metadata(url))


class RyuugamesVersionChecker:
    """Ryuugames version checker: live post reads, the catalog as fallback (design D6).

    Stores state in `game_source_state`. A game counts only while it uses an
    own Ryuugames link and no F95 or LC thread (design D8).
    """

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
        from core.sources.tracking import read_global_policy

        _ = (lc_enabled, catalog_enabled)
        if refresh_info:
            return []
        policy = read_global_policy()
        return [
            dict(game) for game in games if _ryuugames_ref(game, policy) is not None
        ]

    def run(
        self,
        selected: Sequence[Mapping[str, object]],
        sink: CheckSink,
        options: CheckOptions,
    ) -> CheckRunResult:
        from core import ryuugames
        from core.sources.tracking import read_global_policy

        progress = sink.progress
        policy = read_global_policy()
        refs = [(game, _ryuugames_ref(game, policy)) for game in selected]
        wanted = [(game, ref) for game, ref in refs if ref is not None]
        if (
            not wanted
            or progress.is_cancelled()
            or not site_enabled(self.site)
            or not request_allowed(site=self.site)[0]
        ):
            return CheckRunResult()
        try:
            read = ryuugames.post_versions([ref.external_id for _, ref in wanted])
        except Exception:
            read = ryuugames.PostVersions(
                failed={ref.external_id for _, ref in wanted},
                error_code="ryuugames_unreachable",
            )
        failed_game_ids = [
            int(str(game["id"]))
            for game, ref in wanted
            if ref.external_id in read.failed
        ]
        succeeded_any = any(ref.external_id not in read.failed for _, ref in wanted)
        if failed_game_ids:
            ryuu_code = read.error_code or "ryuugames_unreachable"
            ryuu_state = classify_failure(
                self.site, ryuu_code, http_status=read.http_status
            )
            if ryuu_state is not None:
                sink.report_source_failure(
                    self.site,
                    "versions",
                    ryuu_state,
                    failed_game_ids,
                    code=ryuu_code,
                )
            if succeeded_any:
                sink.report_source_success(self.site, "versions")
        else:
            sink.report_source_success(self.site, "versions")
        for game, ref in wanted:
            if (
                progress.is_cancelled()
                or not site_enabled(self.site)
                or not request_allowed(site=self.site)[0]
            ):
                break
            progress.set_current(str(game.get("title") or ""))
            try:
                found = read.found.get(ref.external_id)
                if found is not None:
                    version, at = found.version, _version_time(found.modified)
                elif ref.external_id in read.failed and options.catalog_enabled:
                    version, at = _catalog_version(ref.url), database.utc_now_iso()
                else:
                    # A missing post keeps the stored version; a failed read
                    # without the catalog is skipped. No game shows an error.
                    continue
                if not actionable_remote_version(version):
                    continue
                game_id = int(str(game["id"]))
                current = database.get_game(game_id)
                if current is None:
                    continue
                current["links"] = database.get_game_links(game_id)
                active = _ryuugames_ref(current, read_global_policy())
                if active is None or active.external_id != ref.external_id:
                    continue
                with_thread = uses_thread(current)
                version = str(version).strip()
                # The row and the legacy columns change together.
                sink.record_version(game_id, self.site, ref.external_id, version, at=at)
                if with_thread:
                    # An explicit version policy tracks this post beside the
                    # thread: the thread's checker reports and counts the game,
                    # with the tracked version, once every checker has run.
                    continue
                progress.append_result(
                    {
                        "id": game_id,
                        "title": str(current.get("title") or ""),
                        **version_check_fields(
                            {**current, "latest_site": self.site}, version
                        ),
                        "newly_finished": False,
                        "error": "",
                        "error_code": "",
                    }
                )
            except Exception:
                pass  # Ryuugames problems never fail a library update pass.
            finally:
                if not uses_thread(game):
                    progress.increment_checked()
                progress.set_current("")
        return CheckRunResult()


def _tracks_ryuugames(
    game: Mapping[str, object], policy: Mapping[str, RolePolicy]
) -> bool:
    """Whether an explicit version policy of the game lists Ryuugames."""
    from core.sources.tracking import role_policies

    version, _origin = role_policies(game, policy)["version"]
    return not version.automatic and "ryuugames" in version.sources


def _ryuugames_ref(
    game: Mapping[str, object], policy: Mapping[str, RolePolicy] | None = None
) -> SourceRef | None:
    """The own Ryuugames link in use of a game Ryuugames is checked for.

    Automatic tracking: a game that uses no F95 or LC thread. An explicit
    version policy that lists Ryuugames also checks it beside a thread. Only
    an own link counts: a catalog partner never gains a live check.
    """
    from core.sources.identity import sources_in_use

    refs = sources_in_use(game)
    if any(ref.site in ("f95", "lc") for ref in refs) and not (
        policy is not None and _tracks_ryuugames(game, policy)
    ):
        return None
    return next(
        (ref for ref in refs if ref.site == "ryuugames" and ref.origin == "own"), None
    )


_GMT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")


def _version_time(modified_gmt: str) -> str:
    """A post's `modified_gmt` as the stored UTC time, else now."""
    value = modified_gmt.strip()
    return f"{value}Z" if _GMT_RE.match(value) else database.utc_now_iso()


def _catalog_version(page_url: str) -> object:
    resolved = game_lookup.resolve_page(page_url)
    return resolved["catalog_entry"].get("version")


# A full check reads a live source again only after this many hours, so a
# daily automatic check reads it each day and hourly checks do not
# (vndb-steam-providers, design D3).
LIVE_READ_HOURS = 20
_LIVE_SOURCE_KEY = "live_source"


def _hours_since(moment: str, now: str) -> float | None:
    from datetime import datetime

    try:
        then = datetime.fromisoformat(moment.replace("Z", "+00:00"))
        current = datetime.fromisoformat(now.replace("Z", "+00:00"))
    except ValueError:
        return None
    if then.tzinfo is None or current.tzinfo is None:
        return None
    return (current - then).total_seconds() / 3600


class LiveValuesChecker(ABC):
    """Shared runner of the providers that read values live (VNDB, Steam).

    Selects the games that use a source of `site` (own or from a catalog
    group), reads each source at most once per `LIVE_READ_HOURS` in a full
    check (a single-game check reads when `single_reads`), and stores what it
    read through the sink. Adds no rows to the Updates list and never fails a
    check: a problem is logged and the game keeps its stored values.
    """

    site: str = ""
    check_order: int = 0
    single_reads: bool = False
    # No Updates rows and no progress: the games only these checkers select
    # do not count in the check's total.
    adds_results: bool = False

    def __init__(self, sources: GameSourcesReader | None = None) -> None:
        self._sources: GameSourcesReader | None = sources

    def select(
        self,
        games: Sequence[Mapping[str, object]],
        *,
        lc_enabled: bool = False,
        catalog_enabled: bool = True,
        refresh_info: bool = False,
    ) -> list[dict[str, object]]:
        from core.sources.identity import sources_in_use

        _ = (lc_enabled, catalog_enabled)
        if refresh_info:
            return []
        candidates = [game for game in games if isinstance(game.get("id"), int)]
        if not candidates:
            return []
        try:
            sources: Mapping[int, Sequence[SourceRef]] = (
                self._sources(candidates)
                if self._sources is not None
                else {int(str(game["id"])): sources_in_use(game) for game in candidates}
            )
        except Exception:
            return []
        selected: list[dict[str, object]] = []
        for game in candidates:
            ref = next(
                (
                    ref
                    for ref in sources.get(int(str(game["id"])), [])
                    if ref.site == self.site
                ),
                None,
            )
            if ref is not None:
                selected.append({**game, _LIVE_SOURCE_KEY: ref})
        return selected

    def run(
        self,
        selected: Sequence[Mapping[str, object]],
        sink: CheckSink,
        options: CheckOptions,
    ) -> CheckRunResult:
        progress = sink.progress
        if (
            not selected
            or progress.is_cancelled()
            or not site_enabled(self.site)
            or not request_allowed(site=self.site)[0]
        ):
            return CheckRunResult()
        if options.single and not self.single_reads:
            return CheckRunResult()
        try:
            wanted = self._due(selected, single=options.single)
            if not wanted:
                return CheckRunResult()
            read = self.read([ref.external_id for _, ref in wanted], progress)
            if not site_enabled(self.site) or not request_allowed(site=self.site)[0]:
                return CheckRunResult()
            self.report_health(wanted, read, sink)
            if progress.is_cancelled():
                return CheckRunResult()
            read_at = database.utc_now_iso()
            game_results: dict[int, object] = {}
            for game_id, ref in wanted:
                if (
                    progress.is_cancelled()
                    or not site_enabled(self.site)
                    or not request_allowed(site=self.site)[0]
                ):
                    break
                try:
                    if self.store(game_id, ref, read, sink, options, read_at):
                        game_results[game_id] = ref.external_id
                except Exception as exc:
                    print(
                        f"[wLib] {self.site} read of game {game_id} not stored: {exc}"
                    )
            return CheckRunResult(game_results=game_results)
        except Exception as exc:
            print(f"[wLib] {self.site} live read failed: {exc}")
            return CheckRunResult()

    def _due(
        self, selected: Sequence[Mapping[str, object]], *, single: bool
    ) -> list[tuple[int, SourceRef]]:
        pairs: list[tuple[int, SourceRef]] = []
        for game in selected:
            ref = game.get(_LIVE_SOURCE_KEY)
            if isinstance(ref, SourceRef):
                pairs.append((int(str(game["id"])), ref))
        if single or not pairs:
            return pairs
        now = database.utc_now_iso()
        states = database.get_game_source_states([game_id for game_id, _ in pairs])
        due: list[tuple[int, SourceRef]] = []
        for game_id, ref in pairs:
            row = states.get(game_id, {}).get(ref.site)
            live_at = (
                str(row.get("live_at") or "")
                if row is not None and row.get("external_id") == ref.external_id
                else ""
            )
            hours = _hours_since(live_at, now) if live_at else None
            if hours is None or hours >= LIVE_READ_HOURS or hours < 0:
                due.append((game_id, ref))
        return due

    @abstractmethod
    def read(self, external_ids: list[str], progress: CheckProgress) -> object:
        """Read every ID from the site; never raises for a site problem."""

    def report_health(
        self,
        wanted: Sequence[tuple[int, SourceRef]],
        read: object,
        sink: CheckSink,
    ) -> None:
        """Report provider-level outcomes of `read` to `sink`."""
        _ = (wanted, read, sink)

    @abstractmethod
    def store(
        self,
        game_id: int,
        ref: SourceRef,
        read: object,
        sink: CheckSink,
        options: CheckOptions,
        read_at: str,
    ) -> bool:
        """Store one source's read; True when the site answered for it."""

    def mark_read(self, game_id: int, ref: SourceRef, read_at: str) -> None:
        """Keep the read time (device-local `game_source_state.live_at`)."""
        database.upsert_game_source_state(
            game_id, ref.site, ref.external_id, ref.origin, live_at=read_at
        )


def _named_tags(site: str, tag_ids: Sequence[str]) -> list[str] | None:
    """Tag IDs named with the installed catalog's map of `site`; None without one."""
    site_map = game_lookup.catalog_tag_names().sites.get(site)
    if site_map is None:
        return None
    return game_lookup.mapped_source_tags(site_map, list(tag_ids), [])


@final
class VndbChecker(LiveValuesChecker):
    """Live VNDB values and development status (design D3, D4).

    A single-game check always reads the game's VNDB source. When VNDB cannot
    be reached and the catalog is on, the status comes from the catalog.
    """

    site: str = "vndb"
    check_order: int = 3
    single_reads: bool = True

    def __init__(self, sources: GameSourcesReader | None = None) -> None:
        super().__init__(sources)
        self._catalog_statuses: dict[str, int] | None = None

    @override
    def read(self, external_ids: list[str], progress: CheckProgress) -> object:
        from core import vndb

        try:
            return vndb.read_vns(external_ids, cancelled=progress.is_cancelled)
        except Exception:
            return vndb.VnReads(failed=set(external_ids), error_code="vndb_unreachable")

    @override
    def report_health(
        self,
        wanted: Sequence[tuple[int, SourceRef]],
        read: object,
        sink: CheckSink,
    ) -> None:
        from core import vndb

        if not isinstance(read, vndb.VnReads) or not wanted:
            return
        failed_ids = [
            game_id for game_id, ref in wanted if ref.external_id.lower() in read.failed
        ]
        succeeded_any = any(
            ref.external_id.lower() not in read.failed for _, ref in wanted
        )
        if read.rate_limited:
            state = classify_failure(self.site, "rate_limited", http_status=429)
            if state is not None:
                sink.report_source_failure(
                    self.site, "values", state, failed_ids, code="rate_limited"
                )
            return
        if failed_ids and not (read.cancelled and not read.error_code):
            code = read.error_code or "vndb_unreachable"
            state = classify_failure(self.site, code, http_status=read.http_status)
            if state is not None:
                sink.report_source_failure(
                    self.site, "values", state, failed_ids, code=code
                )
            if succeeded_any:
                sink.report_source_success(self.site, "values")
        elif succeeded_any:
            sink.report_source_success(self.site, "values")

    @override
    def store(
        self,
        game_id: int,
        ref: SourceRef,
        read: object,
        sink: CheckSink,
        options: CheckOptions,
        read_at: str,
    ) -> bool:
        from core import vndb

        if not isinstance(read, vndb.VnReads):
            return False
        vn_id = ref.external_id.lower()
        found = read.found.get(vn_id)
        if found is not None:
            values: SourceValues = {**found.values}
            tags = _named_tags(self.site, found.tag_ids)
            if tags is not None:
                values["tags"] = tags
            # The sink may resolve immediately; it needs the live-read marker.
            self.mark_read(game_id, ref, read_at)
            sink.record_values(game_id, self.site, ref.external_id, values)
            if found.dev_status is not None:
                sink.record_status(
                    game_id, self.site, ref.external_id, found.dev_status, at=read_at
                )
            return True
        if vn_id in read.failed:
            if options.catalog_enabled:
                if self._catalog_statuses is None:
                    # One catalog read for every source VNDB did not answer.
                    self._catalog_statuses = game_lookup.vndb_dev_statuses(
                        sorted(read.failed)
                    )
                status = vndb.dev_status(self._catalog_statuses.get(vn_id))
                if status is not None:
                    sink.record_status(
                        game_id, self.site, ref.external_id, status, at=read_at
                    )
            return False
        # Missing from VNDB's answer (deleted): the stored values stay.
        self.mark_read(game_id, ref, read_at)
        return True


@final
class SteamChecker(LiveValuesChecker):
    """Live Steam store values (design D5).

    Steam is not a status source, so a single-game check does not read it.
    """

    site: str = "steam"
    check_order: int = 4

    @override
    def read(self, external_ids: list[str], progress: CheckProgress) -> object:
        from core import steam_store

        try:
            return steam_store.read_apps(external_ids, cancelled=progress.is_cancelled)
        except Exception:
            return steam_store.AppReads(
                failed=set(external_ids), error_code="steam_error"
            )

    @override
    def report_health(
        self,
        wanted: Sequence[tuple[int, SourceRef]],
        read: object,
        sink: CheckSink,
    ) -> None:
        from core import steam_store

        if not isinstance(read, steam_store.AppReads) or not wanted:
            return
        failed_ids = [
            game_id for game_id, ref in wanted if ref.external_id in read.failed
        ]
        succeeded_any = any(ref.external_id not in read.failed for _, ref in wanted)
        if read.refused:
            status = read.http_status if read.http_status in (403, 429) else 429
            state = classify_failure(self.site, "refused", http_status=status)
            if state is not None:
                sink.report_source_failure(
                    self.site,
                    "values",
                    state,
                    failed_ids,
                    code="rate_limited" if status == 429 else "blocked",
                )
            return
        if failed_ids and not (read.cancelled and not read.error_code):
            code = read.error_code or "steam_error"
            state = classify_failure(self.site, code, http_status=read.http_status)
            if state is not None:
                sink.report_source_failure(
                    self.site, "values", state, failed_ids, code=code
                )
            if succeeded_any:
                sink.report_source_success(self.site, "values")
        elif succeeded_any:
            sink.report_source_success(self.site, "values")

    @override
    def store(
        self,
        game_id: int,
        ref: SourceRef,
        read: object,
        sink: CheckSink,
        options: CheckOptions,
        read_at: str,
    ) -> bool:
        from core import steam_store

        _ = options
        if not isinstance(read, steam_store.AppReads):
            return False
        if ref.external_id in read.failed:
            return False
        # Mark successful reads before the sink can enqueue a resolver.
        # A delisted or unknown app keeps its stored values until it is read again.
        self.mark_read(game_id, ref, read_at)
        found = read.found.get(ref.external_id)
        if found is not None:
            values: SourceValues = {**found.values}
            tags = _named_tags(self.site, found.tag_ids)
            if tags is not None:
                values["tags"] = tags
            sink.record_values(game_id, self.site, ref.external_id, values)
        return found is not None
