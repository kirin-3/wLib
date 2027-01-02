# SPDX-License-Identifier: GPL-3.0-or-later
"""Games, folder scan, path checks, covers and collections."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import closing
from typing import TYPE_CHECKING, Literal, cast, overload

from core import database, display_server, game_lookup, lewdcorner
from core.bridge_exposure import python_only
from core.f95zone import extract_thread_id, is_thread_url, thread_urls_match
from core.database import (
    normalize_launch_mode,
)
from core.host_platform import (
    host_which,
    is_linux,
)
from core.api_mixins.base import ApiBase, normalize_thread_url
from core.api_mixins.tag_policy import user_tag_edit_fields
from core.artwork import (
    CONTENT_UNCLASSIFIED,
    STORE_SCREENSHOT_ROLES,
    ContentFilter,
    GalleryImage,
    asset_key,
    build_gallery,
    chosen_sources,
    classify_urls,
    content_filter,
    full_url,
    merge_images,
    reference_content,
    vndb_cover_classes,
    temporary_artwork_url,
    store_host_provider,
    thumb_url,
)
from core.gallery_choice import (
    DEFAULT_GALLERY_CHOICE,
    GALLERY_CHOICE_COLUMN,
    GALLERY_SOURCES,
    STORE_GALLERY_SOURCES,
    gallery_choice_payload,
    normalize_gallery_choice,
)
from core.catalog_format import GALLERY_ROLE_SCREENSHOT, gallery_url_allowed
from core.api_mixins.types import (
    ExecutableModifiedTimeResponse,
)
from core.i18n import file_type

from core.source_tags import TAG_POLICY_COLUMN
from core.sources.game_sources import sources_for_game
from core.sources.identity import (
    game_identities,
    has_identity,
    source_in_use,
    sources_in_use,
    thread_identity,
)

from core.launch_commands import LaunchCommandError
from core.manual_details import (
    ManualDetailError,
    decode_user_screenshots,
    screenshot_provider_for_url,
    validate_user_screenshots,
)
from core.messages import msg
from core.metadata_locks import (
    LOCKED_FIELDS_COLUMN,
    METADATA_LOCKED_COLUMN,
    MetadataLockError,
    effective_locked_fields,
    is_field_locked,
)
from core.personal_bookmarks import (
    PersonalBookmark,
    PersonalBookmarkError,
    classify_manual_link_url,
    decode_personal_bookmarks,
    validate_personal_bookmarks,
)
from core.series import SeriesError
from core.store_links import StoreLink, coerce_store_links


_MAX_COPY_PLAN_FOLDERS = 100
# The games on screen that a request for a cover copy can name.
_MAX_COVER_COPY_GAMES = 200


def _image_file_types() -> tuple[str, str]:
    return (
        file_type("common.file_type.images", "*.jpg;*.jpeg;*.png;*.webp;*.gif;*.avif"),
        file_type("common.file_type.all_files", "*.*"),
    )


class _SiteLinkError(ValueError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        bookmark_candidate: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code: str = code
        self.bookmark_candidate: dict[str, str] | None = bookmark_candidate


def _store_gallery_ids(game: Mapping[str, object]) -> list[tuple[str, str]]:
    # Resolve the user's selected listing once, including catalog-only choices.
    active = {ref.site: ref.external_id for ref in sources_for_game(game)}
    return [(site, active[site]) for site in STORE_GALLERY_SOURCES if site in active]


# Images each source row of "Where screenshots come from" previews.
GALLERY_PREVIEW_LIMIT = 4

_GALLERY_NAMES = {
    "f95": "F95Zone",
    "lc": "LewdCorner",
    "stored": msg("game.message.saved_with_game"),
    "itch": "itch.io",
    "steam": "Steam",
    "dlsite": "DLsite",
    "vndb": "VNDB",
}


def _store_images(site: str, external_id: str) -> list[dict[str, object]]:
    """One store listing's screenshots from the optional package, with class."""
    if site == "itch":
        urls = game_lookup.itch_gallery(external_id) or []
        return [
            {
                "url": url,
                "provider": "itch",
                "listing_id": external_id,
                "role": GALLERY_ROLE_SCREENSHOT,
                "content": CONTENT_UNCLASSIFIED,
            }
            for url in urls
            if gallery_url_allowed(site, url)
        ]
    refs = game_lookup.store_gallery(site, [external_id], STORE_SCREENSHOT_ROLES)
    images: list[dict[str, object]] = []
    for items in refs.values():
        for ref in items:
            image: dict[str, object] = dict(cast(Mapping[str, object], ref))
            if not gallery_url_allowed(site, str(image.get("url") or "")):
                continue
            image["content"] = reference_content(site, image)
            images.append(image)
    return images


def _gallery_sources(
    game: Mapping[str, object],
    *,
    stores: list[tuple[str, str]] | None = None,
    stored: list[str] | None = None,
) -> tuple[dict[str, list[dict[str, object]]], bool]:
    """Every gallery the game can show, by source, and whether the core
    catalog has an entry for one of its threads. Local data only."""
    threads = [
        (ref.site, ref.external_id)
        for ref in sources_in_use(game)
        if ref.site in ("f95", "lc")
    ]
    blocked = game_lookup.unavailable_metadata_sources(threads)
    ids = {site: ext for site, ext in threads if (site, ext) not in blocked}
    f95 = game_lookup.f95_thread_screenshots(ids["f95"]) if "f95" in ids else None
    lc = game_lookup.lc_thread_screenshots(ids["lc"]) if "lc" in ids else None
    available: dict[str, list[dict[str, object]]] = {
        "f95": [{"url": url, "provider": "f95"} for url in f95 or []],
        "lc": [{"url": url, "provider": "lc"} for url in lc or []],
        "stored": [{"url": url, "provider": ""} for url in stored or []],
    }
    for site, external_id in _store_gallery_ids(game) if stores is None else stores:
        available[site] = _store_images(site, external_id)
    return available, f95 is not None or lc is not None


def _stored_screenshots(game: Mapping[str, object]) -> list[str]:
    raw = game.get("screenshots")
    if isinstance(raw, list):
        decoded = cast(object, raw)
    else:
        try:
            decoded = cast(object, json.loads(str(raw or "[]")))
        except ValueError:
            decoded = []
    if not isinstance(decoded, list):
        return []
    return [item for item in cast(list[object], decoded) if isinstance(item, str)]


def _catalog_gallery(
    game: Mapping[str, object], *, stores: list[tuple[str, str]] | None = None
) -> list[str] | None:
    """The gallery a lock saves: the game's gallery choice applied to its
    sources (core catalog, stored list, optional store galleries), before
    this device's content switches. None when no source has images."""
    available, _in_catalog = _gallery_sources(
        game, stores=stores, stored=_stored_screenshots(game)
    )
    choice = normalize_gallery_choice(game.get(GALLERY_CHOICE_COLUMN))
    images = build_gallery(choice, available)
    return [
        image["url"] for image in images if not temporary_artwork_url(image["url"])
    ] or None


def _optional_gallery_state(stores: list[tuple[str, str]]) -> str:
    if not stores:
        return "none"
    return "available" if game_lookup.optional_gallery_available() else "unavailable"


def resolve_ryuugames_permalink(url: str) -> StoreLink | None:
    return next(
        (
            entry
            for entry in game_lookup.resolve_page(url)["ids"]
            if entry["source"] == "ryuugames"
        ),
        None,
    )


def _manual_site_links(
    raw: object, f95_url: str, lc_url: str
) -> tuple[dict[str, str], list[StoreLink]]:
    """Resolve URLs entered by hand while keeping existing typed links separate."""
    threads: dict[str, str] = {}
    links: list[StoreLink] = []
    if not isinstance(raw, list):
        return threads, links
    for item in cast(list[object], raw):
        url = item
        manual = True
        if isinstance(item, Mapping):
            entry = cast(Mapping[str, object], item)
            manual = not entry.get("source")
            url = entry.get("url")
        if not isinstance(url, str) or not url.strip():
            continue
        if not manual:
            url = url.strip()
            # Existing typed links can still carry a thread URL (e.g. an F95 or
            # LC URL in a saved list), so check thread conflicts first.
            for site, existing in (("f95", f95_url), ("lc", lc_url)):
                ref = thread_identity(site, url)
                if ref is None:
                    continue
                column = f"{site}_url"
                current = threads.get(column, existing)
                current_ref = thread_identity(site, current)
                if current and (
                    current_ref is None or current_ref.external_id != ref.external_id
                ):
                    label = "F95Zone" if site == "f95" else "LewdCorner"
                    raise _SiteLinkError(
                        "thread_conflict",
                        msg(
                            "add.message.game_already_has_different_thread", name=label
                        ),
                    )
                if not current:
                    threads[column] = ref.url
                break
            continue

        result = classify_manual_link_url(
            url,
            f95_url=threads.get("f95_url", f95_url),
            lc_url=threads.get("lc_url", lc_url),
            resolve_ryuu=resolve_ryuugames_permalink,
        )
        kind = result.get("kind")
        if kind == "thread":
            site = result.get("site", "")
            resolved_url = result.get("url", "")
            column = f"{site}_url"
            current = threads.get(column, f95_url if site == "f95" else lc_url)
            if not current and resolved_url:
                threads[column] = resolved_url
            continue
        if kind == "store_link":
            store_link = result.get("link")
            if store_link is not None:
                links.append(store_link)
            continue
        if kind == "unknown_host":
            raise _SiteLinkError(
                result.get("error_code", "unknown_site"),
                result.get(
                    "error",
                    msg("add.form.wlib_does_not_know"),
                ),
                bookmark_candidate={
                    "url": result.get("url", ""),
                    "host": result.get("host", ""),
                },
            )
        raise _SiteLinkError(
            result.get("error_code", "invalid_site_url"),
            result.get("error", msg("game.links.enter_a_valid_http")),
        )
    return threads, links


def _existing_site_links(raw: object) -> list[StoreLink]:
    return [
        link
        for link in coerce_store_links(raw)
        if thread_identity("f95", link["url"]) is None
    ]


# The Add game dialog's field names for `cleared_fields`, and the library
# column a cleared value stays out of (None: kept empty at add only).
_CLEARABLE_FIELDS: dict[str, str | None] = {
    "title": None,
    "version": None,
    "rating": None,
    "developer": "developer",
    "engine": "engine",
    "coverImage": "cover_image_path",
    "tags": "tags",
}
_MAX_ENTERED_IDENTITIES = 100
_REQUEST_ID_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
)


def _cleared_add_fields(raw: object) -> dict[str, str] | None:
    """`{field: hidden value}` from the bridge, or None when it is not valid."""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        return None
    cleared: dict[str, str] = {}
    for key, value in cast(Mapping[object, object], raw).items():
        if key not in _CLEARABLE_FIELDS or not isinstance(value, str):
            return None
        cleared[cast(str, key)] = value[:4000]
    return cleared


def _checked_collections(
    raw: object,
) -> tuple[list[str] | None, dict[str, object] | None]:
    """Collection names sent with a new game, or the refusal to return.

    None means the request names no choice (the default for new games applies)."""
    if raw is None:
        return None, None
    items = cast(list[object], raw) if isinstance(raw, list) else None
    if items is None or not all(isinstance(item, str) for item in items):
        return None, {
            "success": False,
            "error": msg("internal.library.collections_not_valid"),
            "error_code": "invalid_collections",
        }
    known = database.get_collections()
    names: list[str] = []
    for item in cast(list[str], items):
        name = database.registered_collection(item, known)
        if not name:
            return None, {
                "success": False,
                "error": msg("add.message.collection_does_not_exist", name=item),
                "error_code": "unknown_collection",
                "collection": item,
            }
        names.append(name)
    return names, None


def _checked_site_tags(raw: object) -> tuple[list[str], dict[str, object] | None]:
    from core.source_tags import MAX_TAG_EDITS

    if raw is None:
        return [], None
    if isinstance(raw, list):
        items = cast(list[object], raw)
        if len(items) <= MAX_TAG_EDITS and all(
            isinstance(tag, str) and tag.strip() and "," not in tag for tag in items
        ):
            return cast(list[str], items), None
    return [], {
        "success": False,
        "error": msg("internal.library.original_site_tags_not_valid"),
        "error_code": "invalid_site_tags",
    }


def _entered_identity_keys(raw: object) -> list[str] | None:
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    items = cast(list[object], raw)
    if len(items) > _MAX_ENTERED_IDENTITIES:
        return None
    keys: list[str] = []
    for item in items:
        if not isinstance(item, str) or ":" not in item or len(item) > 300:
            return None
        keys.append(item)
    return keys


def _check_entered_identities(
    entered: Sequence[str], submitted: set[str]
) -> dict[str, object] | None:
    """Each chosen identity must still be sent and its site still allowed."""
    from core.source_choices import sites_off
    from core.store_links import KNOWN_SITE_LABELS

    off = sites_off()
    wanted = {key.casefold() for key in submitted}
    by_site: dict[str, str] = {}
    for key in entered:
        site, _, identity = key.casefold().partition(":")
        if by_site.setdefault(site, identity) != identity:
            return {
                "success": False,
                "error_code": "identity_conflict",
                "error": msg(
                    "add.message.choose_one_link_for_game",
                    site=KNOWN_SITE_LABELS.get(site, site),
                ),
            }
        if site in off:
            label = KNOWN_SITE_LABELS.get(site, site)
            return {
                "success": False,
                "error": msg("add.message.turned_off_in_settings", name=label),
                "error_code": "site_off",
                "site": site,
            }
        if key.casefold() not in wanted:
            return {
                "success": False,
                "error": msg("add.message.chosen_link_changed"),
                "error_code": "stale_selection",
            }
    return None


def _keep_cleared_fields(game_id: int, cleared: Mapping[str, str]) -> None:
    """Keep the fields the user emptied on purpose empty after the add.

    For a source field the hidden value becomes its baseline: the stored
    empty value then differs from the source value, which the source rules
    read as the user's choice (as when a filled field is cleared in Info).
    Cleared tags count as edited tags. Rating follows its source and title
    and version are not filled later, so they need nothing here.
    """
    from core.database import get_game, update_game
    from core.thread_details import BASELINE_COLUMN

    game = get_game(game_id)
    if not game:
        return
    updates: dict[str, object] = {}
    raw = game.get(BASELINE_COLUMN)
    baseline: dict[str, object] = {}
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = cast(object, json.loads(raw))
        except ValueError:
            decoded = None
        if isinstance(decoded, dict):
            baseline = dict(cast(dict[str, object], decoded))
    for field, hidden in cleared.items():
        column = _CLEARABLE_FIELDS.get(field)
        if column is None or str(game.get(column) or "").strip():
            continue
        if column == "tags":
            updates["tags_user_edited"] = True
        elif hidden.strip():
            baseline[column] = hidden.strip()
    if baseline:
        updates[BASELINE_COLUMN] = json.dumps(baseline, ensure_ascii=False)
    if updates:
        _ = update_game(game_id, updates)


def _add_request_key(raw: object) -> str | None:
    """ "" for no ID, None for an ID that is not valid."""
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str) or len(raw) > 100 or not set(raw) <= _REQUEST_ID_CHARS:
        return None
    return raw


class _AddRequests:
    """Results of recent adds by request ID, so a repeated submit adds nothing.

    Only successes are kept; a failed request can be sent again. The list is
    in memory and holds the last 500 IDs.
    """

    _LIMIT: int = 500

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._done: dict[str, dict[str, object]] = {}
        self._running: set[str] = set()

    def begin(self, key: str) -> dict[str, object] | Literal["running"] | None:
        from core.database import get_game

        with self._lock:
            if key in self._running:
                return "running"
            done = self._done.get(key)
            game_id = done.get("id") if done else None
            if done is not None and isinstance(game_id, int) and get_game(game_id):
                return dict(done)
            _ = self._done.pop(key, None)
            self._running.add(key)
            return None

    def finish(self, key: str, result: Mapping[str, object]) -> None:
        with self._lock:
            self._running.discard(key)
            if result.get("success") is True and isinstance(result.get("id"), int):
                self._done[key] = dict(result)
                while len(self._done) > self._LIMIT:
                    del self._done[next(iter(self._done))]


_ADD_REQUESTS = _AddRequests()


if TYPE_CHECKING:
    from core.cover_cards import CoverFolders

# Serializes "attach a thread to a store-only game": the empty-URL check and
# the write must not interleave with a second extension request.
_THREAD_ATTACH_LOCK = threading.Lock()


def _list_revision(games: list[dict[str, object]]) -> str:
    """Names this exact list; the page only compares it."""
    data = json.dumps(games).encode()
    return hashlib.blake2b(data, digest_size=16).hexdigest()


class LibraryMixin(ApiBase):
    @staticmethod
    def _coerce_names_sequence(value: object) -> list[object] | None:
        """Validate a collection/target name list from the JS bridge."""
        if isinstance(value, str) or not isinstance(value, Sequence):
            return None
        return list(value)

    @staticmethod
    def _normalize_compare_path(value: object) -> str:
        raw = str(value or "")
        if not raw.strip():
            return ""
        expanded = os.path.expanduser(raw)
        try:
            resolved = os.path.realpath(os.path.abspath(expanded))
        except (OSError, ValueError):
            resolved = os.path.abspath(expanded)
        return os.path.normcase(resolved)

    @overload
    def get_games(self, known: None = None) -> list[dict[str, object]]: ...
    @overload
    def get_games(self, known: object) -> dict[str, object]: ...
    def get_games(
        self, known: object = None
    ) -> list[dict[str, object]] | dict[str, object]:
        """The library list.

        The page passes `known`, the revision of the list it has ("" for none).
        The answer is then `{"revision", "games"}`, without `games` when the
        list is still the same: a large library takes the page longer to
        receive and compare than to build here.
        """
        try:
            prepared = self._first_library.take()
            if prepared is not None:
                games, revision = prepared
            else:
                games, revision = self._library_records(), ""
            if known is None:
                return games
            revision = revision or _list_revision(games)
            if revision == known:
                return {"revision": revision}
            return {"revision": revision, "games": games}
        finally:
            # Without a window there is no renderer to report the first paint.
            if self.window is None:
                self._catalog_start_ready.set()

    def _library_records(self) -> list[dict[str, object]]:
        games = database.get_all_games()
        with database.settings_snapshot(), game_lookup.catalog_read_batch():
            return self._build_game_records(games, all_games=True)

    @python_only
    def prepare_first_library(self) -> None:
        """Build the list of the first get_games() call while the window loads."""

        def build() -> tuple[list[dict[str, object]], str]:
            games = self._library_records()
            return games, _list_revision(games)

        self._first_library.start(build)

    def get_games_by_ids(self, game_ids: object = None) -> dict[str, object]:
        """The library records of some games, for a partial refresh (design D8).

        Each record equals the same game's record from get_games. Ids of games
        that no longer exist come back in `missing`.
        """
        from core.database import GAMES_BY_IDS_MAX, get_games_by_ids

        if not isinstance(game_ids, list):
            return {
                "success": False,
                "error": msg("internal.library.game_ids_must_list"),
            }
        ids: list[int] = []
        for item in cast(list[object], game_ids):
            game_id = self._coerce_db_id(item)
            if game_id is None:
                return {
                    "success": False,
                    "error": msg("internal.library.game_ids_must_numbers"),
                }
            ids.append(game_id)
        unique = list(dict.fromkeys(ids))
        if len(unique) > GAMES_BY_IDS_MAX:
            return {
                "success": False,
                "error": msg(
                    "library.message.at_most_games_at_once", number=GAMES_BY_IDS_MAX
                ),
            }
        records = get_games_by_ids(unique)
        with database.settings_snapshot(), game_lookup.catalog_read_batch():
            games = self._build_game_records(records)
        found = {int(str(game["id"])) for game in games}
        return {
            "success": True,
            "games": games,
            "missing": [game_id for game_id in unique if game_id not in found],
        }

    def report_first_library_load(self) -> dict[str, object]:
        """Record that the UI finished its first game list load."""
        self._first_library_loaded.set()
        self._catalog_start_ready.set()
        return {"success": True}

    def _build_game_records(
        self, games: list[dict[str, object]], *, all_games: bool = False
    ) -> list[dict[str, object]]:
        """Add the computed fields of the library list to decoded game rows.

        get_games and get_games_by_ids share it, so a partial refresh returns
        the same record as a full one.
        """
        from core.database import get_field_origins
        from core.cover_cards import resolve_cover_folders
        from core.dlsite_import import owned_game_ids
        from core.source_choices import sites_off
        from core.sources.issues import source_issue_report
        from core.sources.resolve import stored_rating_site

        from core.sources.field_state import blocked_cover, unavailable_origins
        from core.sources.tracking import apply_to_record, tracking_for_games

        field_origins = get_field_origins(
            [
                int(str(game["id"]))
                for game in games
                if game.get("rating") or game.get("cover_image_path")
            ]
        )
        blocked = unavailable_origins(field_origins)
        lc_ids = [
            ref.external_id
            if (ref := thread_identity("lc", game.get("lc_url")))
            else ""
            for game in games
        ]
        lc_tiers = game_lookup.lc_thread_tiers(
            [thread_id for thread_id in lc_ids if thread_id]
        )
        with self._metadata_lock:
            pending = set(self._metadata_pending)
        folders = resolve_cover_folders()
        # The build picker offers DLsite for these games (design D4).
        dlsite_owned = owned_game_ids(games)
        off = sites_off()
        report = source_issue_report(
            games,
            off=off,
            all_games=all_games,
            dlsite_owned_ids=dlsite_owned,
        )
        issues_by_game = report.issues
        filters = content_filter()
        restricted: set[int] = (
            set()
            if filters.show_mature and filters.show_unclassified
            else {
                gid
                for gid, content in vndb_cover_classes(games, field_origins).items()
                if not filters.allows(content)
            }
        )
        # Explicit version and status policies change what current wLib shows
        # and acts on; the stored legacy columns keep the automatic values.
        tracked = tracking_for_games(games, explicit_only=True)
        for game, lc_id in zip(games, lc_ids, strict=True):
            game_id = int(str(game["id"]))
            if (tracking := tracked.get(game_id)) is not None:
                apply_to_record(game, tracking)
            origins = field_origins.get(game_id, {})
            if blocked_cover(game, origins, blocked):
                game["cover_image_path"] = ""
            elif game_id in restricted:
                # A class this device hides: no remote or cached copy shows.
                game["cover_image_path"] = ""
                game["cover_restricted"] = True
            if temporary_artwork_url(game.get("cover_image_path")):
                game["cover_link_temporary"] = True
            rating = origins.get("rating")
            game["rating_site"] = (
                ""
                if rating and (rating.site, rating.external_id) in blocked
                else stored_rating_site(game, origins, off)
            )
            if tier := lc_tiers.get(lc_id):
                game["lc_catalog_tier"] = tier
            if game_id in dlsite_owned:
                game["dlsite_owned"] = True
            if issues := issues_by_game.get(game_id):
                game["source_issues"] = issues
            if suggestions := report.suggestions.get(game_id):
                game["source_suggestions"] = [item.as_payload() for item in suggestions]
            self._add_local_cover_url(game, folders)
            if game_id in pending:
                game["metadata_pending"] = True
        return games

    def get_game_screenshots(self, game_id: int) -> dict[str, object]:
        """The gallery the game details show, with credits and content classes.

        The user's own files and links come first, in their one order. The
        game's gallery choice picks and joins the source galleries (a locked
        gallery shows its saved list). Site permissions and this device's
        content switches apply before any address is handed out: a hidden
        image is never requested. Store
        images get a 127.0.0.1:8183/artwork/ address that checks every
        request and redirect. Local data only.
        """
        with (
            database.game_with_settings(game_id) as game,
            game_lookup.catalog_read_batch(),
        ):
            if game is None:
                return {"success": False, "error": msg("common.message.game_not_found")}
            return self._get_game_screenshots_snapshot(game)

    def _screenshot_addresses(
        self, url: str, content: str, *, personal: bool
    ) -> dict[str, str] | None:
        """The thumb and full addresses the window loads for one gallery
        image, or None when it cannot be shown (a LewdCorner URL the
        extension does not fetch)."""
        from core.game_covers import LC_IMAGE_ADDRESS
        from core.game_lookup import screenshot_urls

        if lewdcorner.hosts_url(url):
            if not lewdcorner.fetchable_image_url(url):
                return None
            # The wLib window never loads LC URLs; the local address fetches
            # the image through the browser extension (core/extension_server.py).
            local = f"{LC_IMAGE_ADDRESS}{self.lc_image_keys.add(url)}"
            return {"thumb": local, "full": local}
        store = store_host_provider(url)
        if store and not personal:
            return {
                "thumb": self.artwork_keys.address(thumb_url(url), store, content),
                "full": self.artwork_keys.address(full_url(url), store, content),
            }
        return screenshot_urls(url)

    def _gallery_preview(
        self,
        site: str,
        images: Sequence[Mapping[str, object]],
        known: Mapping[str, str],
        filters: ContentFilter,
        off: set[str],
    ) -> list[dict[str, str]]:
        """The first few images of one gallery source, for its row in
        "Where screenshots come from". The same rules as the shown gallery
        apply: turned-off sites and this device's content switches leave an
        image out before any address is handed out. LewdCorner images are
        never previewed: each one is a fetch through the browser extension."""
        if site == "lc" or site in off:
            return []
        preview: list[dict[str, str]] = []
        for image in images:
            if len(preview) >= GALLERY_PREVIEW_LIMIT:
                break
            url = str(image.get("url") or "")
            if not url or lewdcorner.hosts_url(url):
                continue
            provider = screenshot_provider_for_url(url) or store_host_provider(url)
            if provider and provider in off:
                continue
            content = str(image.get("content") or "")
            if not content and store_host_provider(url):
                # As classify_urls: a store image the package does not know
                # (a saved URL) is unclassified, never all-ages.
                content = known.get(asset_key(url), CONTENT_UNCLASSIFIED)
            if not filters.allows(content):
                continue
            addresses = self._screenshot_addresses(url, content, personal=False)
            if addresses is not None:
                preview.append({**addresses, "content": content})
        return preview

    def _own_screenshot_entries(
        self, game: Mapping[str, object], off: Collection[str]
    ) -> tuple[list[dict[str, object]], set[str]]:
        """The user's own files and links in their order, each with the `item`
        id that arrange and remove take, and every own link, shown or not."""
        from core import user_screenshots as own

        entries: list[dict[str, object]] = []
        links: set[str] = set()
        game_id = int(str(game["id"]))
        for item in own.own_items(
            game_id,
            game.get("user_screenshots"),
            game.get(own.USER_SCREENSHOT_FILES_COLUMN),
        ):
            if item.is_file:
                # Without the server on port 8183 files cannot show, like covers.
                addresses = (
                    own.file_addresses(game_id, item.value)
                    if self.library_sync.server_available
                    else None
                )
            else:
                links.add(item.value)
                provider = screenshot_provider_for_url(
                    item.value
                ) or store_host_provider(item.value)
                addresses = (
                    None
                    if provider and provider in off
                    else self._screenshot_addresses(item.value, "", personal=True)
                )
            if addresses is not None:
                entries.append(
                    {
                        "source": "personal",
                        "credits": [],
                        "content": "",
                        "personal": True,
                        "item": item.item_id,
                        **addresses,
                    }
                )
        return entries, links

    def _get_game_screenshots_snapshot(
        self, game: Mapping[str, object]
    ) -> dict[str, object]:
        from core.source_choices import sites_off

        off = set(sites_off())
        # Stored or locked provider URLs can survive a source switch.
        # Honor the choice without removing the saved gallery.
        stores = _store_gallery_ids(game)
        refs = game_identities(game)
        blocked = game_lookup.unavailable_metadata_sources(
            [(ref.site, ref.external_id) for ref in refs]
        )
        for ref in refs:
            if (ref.site, ref.external_id) in blocked or not source_in_use(
                game, ref, off=off
            ):
                if ref.site not in dict(stores):
                    off.add(ref.site)
        screenshots_locked = is_field_locked(game, "screenshots")
        library = _stored_screenshots(game)
        choice = normalize_gallery_choice(game.get(GALLERY_CHOICE_COLUMN))
        available, in_catalog = _gallery_sources(game, stores=stores, stored=library)
        known = {
            asset_key(image["url"]): image["content"]
            for image in merge_images(
                (site, available.get(site, [])) for site in STORE_GALLERY_SOURCES
            )
        }
        if screenshots_locked:
            # The saved gallery, classed by what the package knows of it.
            gallery = classify_urls(
                build_gallery(DEFAULT_GALLERY_CHOICE, {"stored": available["stored"]}),
                known,
            )
            picked = ["stored"] if gallery else []
        else:
            picked = chosen_sources(choice, available)
            gallery = merge_images((site, available.get(site, [])) for site in picked)
            gallery = classify_urls(gallery, known)
        filters = content_filter()
        # The user's own list comes first and no content switch applies to it.
        screenshots, seen_urls = self._own_screenshot_entries(game, off)
        images: list[GalleryImage] = []
        hidden = 0
        for image in gallery:
            if image["url"] in seen_urls:
                continue
            seen_urls.add(image["url"])
            if not filters.allows(image["content"]):
                hidden += 1
                continue
            images.append(image)
        for image in images:
            url = image["url"]
            provider = screenshot_provider_for_url(url) or store_host_provider(url)
            if provider and provider in off:
                continue
            entry: dict[str, object] = {
                "source": image["credits"][0] if image["credits"] else "personal",
                "credits": list(image["credits"]),
                "content": image["content"],
                "personal": image["personal"],
            }
            width, height = image.get("width"), image.get("height")
            if width is not None and height is not None:
                entry["width"], entry["height"] = width, height
            addresses = self._screenshot_addresses(
                url, image["content"], personal=image["personal"]
            )
            if addresses is None:
                continue  # The extension fetches only full LC attachments.
            entry.update(addresses)
            screenshots.append(entry)
        shown_sources = {
            str(item["source"]) for item in screenshots if not item["personal"]
        }
        return {
            "success": True,
            "screenshots": screenshots,
            "source": "library"
            if screenshots_locked or picked == ["stored"] or not picked
            else "catalog",
            "in_catalog": in_catalog
            or any(available.get(site) for site in STORE_GALLERY_SOURCES),
            "optional_gallery": _optional_gallery_state(stores),
            "locked": screenshots_locked,
            "gallery_choice": gallery_choice_payload(choice),
            "gallery_choice_default": choice.is_default,
            "gallery_sources": [
                {
                    "id": site,
                    "display_name": _GALLERY_NAMES[site],
                    "count": len(available.get(site, [])),
                    "shown": site in shown_sources,
                    "preview": self._gallery_preview(
                        site, available.get(site, []), known, filters, off
                    ),
                }
                for site in GALLERY_SOURCES
                if site == "stored"
                or (site == "f95" and str(game.get("f95_url") or "").strip())
                or (site == "lc" and str(game.get("lc_url") or "").strip())
                or site in dict(stores)
            ],
            # Store images this device's content switches keep out.
            "hidden_count": hidden,
            # Only hidden images: the strip shows a placeholder instead.
            "restricted": hidden > 0
            and not any(not item["personal"] for item in screenshots),
        }

    def _own_screenshots_answer(
        self, game_id: int, *, changed: bool, **extra: object
    ) -> dict[str, object]:
        """The new gallery after a change of the own screenshots."""
        result = self.get_game_screenshots(game_id)
        if result.get("success"):
            result.update(
                added=[],
                refused=[],
                changed_game_ids=[game_id] if changed else [],
            )
            result.update(extra)
        return result

    def _change_own_screenshots(
        self, game_id: object, change: Callable[[int], dict[str, object]]
    ) -> dict[str, object]:
        """Run one change for a checked game id; failures come back in words."""
        import sqlite3

        from core.user_screenshots import OwnScreenshotError

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None or database.get_own_screenshots(coerced_id) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            return change(coerced_id)
        except OwnScreenshotError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        except (OSError, ValueError, sqlite3.Error) as exc:
            reason = exc.strerror if isinstance(exc, OSError) else ""
            return {
                "success": False,
                "error": reason
                or str(exc)
                or msg("game.message.could_not_change_screenshots"),
            }

    def _add_own_screenshots(
        self, game_id: int, sources: Sequence[tuple[str, str | bytes]]
    ) -> dict[str, object]:
        from core.user_screenshots import add_images

        result = add_images(game_id, sources)
        return self._own_screenshots_answer(
            game_id,
            changed=bool(result.added),
            added=result.added,
            refused=result.refused,
        )

    def choose_game_screenshots(self, game_id: object = None) -> dict[str, object]:
        """Pick image files and copy them to the game's own screenshots."""

        def change(gid: int) -> dict[str, object]:
            selected = self._pick_image_paths()
            if not selected:
                return {"success": True, "cancelled": True, "changed_game_ids": []}
            return self._add_own_screenshots(
                gid, [(os.path.basename(path), path) for path in selected]
            )

        return self._change_own_screenshots(game_id, change)

    def add_game_screenshot(
        self, game_id: object = None, data: object = ""
    ) -> dict[str, object]:
        """Add one pasted image, sent as base64."""
        from core.user_screenshots import decode_pasted_image

        def change(gid: int) -> dict[str, object]:
            name = msg("game.message.pasted_image")
            try:
                image = decode_pasted_image(data)
            except ValueError as exc:
                refused = {"name": name, "reason": str(exc), "code": "failed"}
                return self._own_screenshots_answer(
                    gid, changed=False, refused=[refused]
                )
            return self._add_own_screenshots(gid, [(name, image)])

        return self._change_own_screenshots(game_id, change)

    def arrange_game_screenshots(
        self, game_id: object = None, items: object = None
    ) -> dict[str, object]:
        """Put the visible own screenshots in the order of their `item` ids.

        An own link that a turned-off site hides keeps its slot in the list."""
        from core import user_screenshots as own

        if not isinstance(items, list) or not all(
            isinstance(item, str) for item in cast(list[object], items)
        ):
            return {
                "success": False,
                "error": msg("internal.library.screenshots_must_list_of_ids"),
            }
        order = cast(list[str], items)

        def change(gid: int) -> dict[str, object]:
            shown = self.get_game_screenshots(gid)
            visible = {
                str(entry["item"])
                for entry in cast(list[dict[str, object]], shown.get("screenshots", []))
                if "item" in entry
            }
            stored = database.get_own_screenshots(gid) or ("[]", "[]")
            hidden = {item.item_id for item in own.own_items(gid, *stored)} - visible
            own.arrange(gid, order, hidden)
            return self._own_screenshots_answer(gid, changed=True)

        return self._change_own_screenshots(game_id, change)

    def remove_game_screenshot(
        self, game_id: object = None, item: object = ""
    ) -> dict[str, object]:
        """Remove one own file or link. `position` is the place it had, for Undo."""
        from core.user_screenshots import remove

        if not isinstance(item, str) or not item:
            return {
                "success": False,
                "error": msg("game.message.choose_screenshot_to_remove"),
            }

        def change(gid: int) -> dict[str, object]:
            position = remove(gid, item)
            return self._own_screenshots_answer(gid, changed=True, position=position)

        return self._change_own_screenshots(game_id, change)

    def restore_game_screenshot(
        self, game_id: object = None, url: object = "", position: object = 0
    ) -> dict[str, object]:
        """Undo of a removed link: this one link goes back to its old place."""
        from core.user_screenshots import restore_link

        if not isinstance(url, str) or type(position) is not int:
            return {"success": False, "error": msg("game.message.link_cannot_restored")}

        def change(gid: int) -> dict[str, object]:
            restore_link(gid, url, position)
            return self._own_screenshots_answer(gid, changed=True)

        return self._change_own_screenshots(game_id, change)

    def _add_local_cover_url(
        self, game: dict[str, object], folders: CoverFolders | None = None
    ) -> None:
        """Add cover URLs to one game; pass ``folders`` when doing many games."""
        from core.cover_cards import card_file, is_animated, resolve_cover_folders
        from core.game_covers import cached_cover_file, cover_file

        folders = folders or resolve_cover_folders()
        # Only get_game_screenshots shows added files; the list needs no places.
        _ = game.pop(database.USER_SCREENSHOT_FILES_COLUMN, None)
        cached_url = game.pop("cover_cache_url", None)
        name = game.pop("cover_cache", None)
        serving = self.library_sync.server_available
        shown = None
        if serving and cached_url == game.get("cover_image_path"):
            shown = cached_cover_file(name, folder=folders.cache)
            if shown is not None:
                game["cover_cache_url"] = (
                    f"http://127.0.0.1:8183/covers/cache/{shown[0].name}"
                )
        local = (
            cover_file(game.get("cover_local"), folder=folders.covers)
            if serving
            else None
        )
        if local is not None:
            game["cover_local_url"] = f"http://127.0.0.1:8183/covers/{local[0].name}"
            shown = local
        if shown is None:
            return
        # Card copies belong to the source that is shown: local over cached.
        stem = shown[0].name.split(".", 1)[0]
        still = card_file(f"{stem}.still.webp", folder=folders.cards)
        if still is not None:
            base = "http://127.0.0.1:8183/covers/cards/"
            game["cover_card_still_url"] = base + still.name
            anim = card_file(f"{stem}.anim.webp", folder=folders.cards)
            if anim is not None:
                game["cover_card_anim_url"] = base + anim.name
        if is_animated(shown[0], shown[1]):
            # Without a usable still copy (not made yet, Qt cannot make one,
            # or it failed to load) a view draws its own still frame, so the
            # animation setting still applies.
            game["cover_animated"] = True

    def get_cover_cache_status(self) -> dict[str, object]:
        try:
            return self.cover_cache.status()
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def purge_cover_cache(self) -> dict[str, object]:
        try:
            self.cover_cache.purge()
            self.cover_cards.sweep()
            self._refresh_synced_library()
            return self.cover_cache.status()
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def get_cover_copy_job(self, game_ids: object = None) -> dict[str, object]:
        """One cover that Qt cannot read, for the page to make its small copy.

        ``game_ids`` are the games on screen; their covers come first. An older
        job that the page did not answer ends."""
        import base64

        listed = cast(list[object], game_ids) if isinstance(game_ids, list) else []
        ids = [
            game_id
            for value in listed[:_MAX_COVER_COPY_GAMES]
            if (game_id := self._coerce_db_id(value)) is not None
        ]
        try:
            job = self.cover_cards.next_page_copy(database.shown_cover_names(ids))
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        if job is None:
            return {"success": True, "job": None}
        token, data = job
        return {
            "success": True,
            "job": {
                "token": token,
                "type": "image/avif",
                "data": base64.b64encode(data).decode("ascii"),
            },
        }

    def save_cover_copy(
        self, token: object = None, data: object = None
    ) -> dict[str, object]:
        """Store the small copy that the page made for an open job.

        The answer is not trusted: the file name comes from the job, and only a
        still WebP of the expected size is stored. Empty data says that the page
        could not read the cover."""
        import base64

        from core.cover_cards import MAX_PAGE_COPY_BYTES

        if not isinstance(token, str) or not isinstance(data, str):
            return {"success": False, "error": msg("internal.cover_cards.invalid_copy")}
        copy = b""
        if len(data) <= MAX_PAGE_COPY_BYTES * 4 // 3 + 4:
            try:
                copy = base64.b64decode(data, validate=True)
            except ValueError:  # also binascii.Error
                pass
        try:
            if not self.cover_cards.finish_page_copy(token, copy):
                return {
                    "success": False,
                    "error": msg("internal.cover_cards.copy_not_expected"),
                }
        except (OSError, ValueError) as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True}

    def set_game_cover_file(
        self, game_id: object = None, path: object = ""
    ) -> dict[str, object]:
        """Copy an image file as the game's local cover (picker and cover link field)."""
        from core.game_covers import cover_file_problem, validate_cover_file

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None or database.get_game(coerced_id) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        if not isinstance(path, str) or not path.strip():
            return {"success": False, "error": msg("game.message.choose_image_file")}
        source = os.path.expanduser(path.strip())
        try:
            _ = validate_cover_file(source)
        except (OSError, ValueError) as exc:
            return {
                "success": False,
                "error": cover_file_problem(exc),
                "error_code": "invalid_cover_file",
            }
        return self._save_game_cover(coerced_id, source)

    def _save_game_cover(
        self, coerced_id: int, source: str | bytes
    ) -> dict[str, object]:
        import sqlite3

        from core.game_covers import set_cover

        try:
            _ = set_cover(coerced_id, source)
            self.cover_cards.sweep()
            self.cover_cards.wake()
            self._schedule_steam_sync()
            game = database.get_game(coerced_id)
            if game is not None:
                self._add_local_cover_url(game)
            return {"success": True, "game": game, "changed_game_ids": [coerced_id]}
        except (OSError, ValueError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc)}

    def _pick_cover_path(self) -> str:
        picker = (
            self._browse_linux_dialog
            if sys.platform.startswith("linux")
            else self._browse_qt_dialog
        )
        return picker("file", file_types=_image_file_types())

    def _pick_image_paths(self) -> list[str]:
        """The picker for several images, in the order the picker gives them."""
        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", file_types=_image_file_types(), multiple=True
            )
        return self._browse_qt_dialog(
            "file", file_types=_image_file_types(), multiple=True
        )

    def choose_game_cover(self, game_id: object = None) -> dict[str, object]:
        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None or database.get_game(coerced_id) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            selected = self._pick_cover_path()
            if not selected:
                return {"success": True, "cancelled": True, "changed_game_ids": []}
            return self.set_game_cover_file(coerced_id, selected)
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def clear_game_cover(self, game_id: object = None) -> dict[str, object]:
        import sqlite3

        from core.game_covers import clear_cover

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None or database.get_game(coerced_id) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            clear_cover(coerced_id)
            self.cover_cards.sweep()
            self._schedule_steam_sync()
            return {
                "success": True,
                "game": database.get_game(coerced_id),
                "changed_game_ids": [coerced_id],
            }
        except (OSError, ValueError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc)}

    def get_collections(self) -> list[str]:
        from core.database import get_collections as fetch_collections

        return fetch_collections()

    def create_collection(
        self, name: object = "", game_id: object = None
    ) -> dict[str, object]:
        import sqlite3

        from core.database import create_collection

        coerced_game_id: int | None = None
        if game_id is not None:
            coerced_game_id = self._coerce_db_id(game_id)
            if coerced_game_id is None:
                return {
                    "success": False,
                    "error": msg("common.message.no_such_game"),
                    "error_code": "game_not_found",
                }

        try:
            collections = create_collection(name, coerced_game_id)
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except (sqlite3.Error, TypeError, OverflowError) as e:
            return {
                "success": False,
                "error": str(e) or msg("library.message.could_not_create_collection"),
            }
        return {"success": True, "collections": collections}

    def rename_collection(
        self, old_name: object = "", new_name: object = ""
    ) -> dict[str, object]:
        import sqlite3

        from core.database import rename_collection

        try:
            collections = rename_collection(old_name, new_name)
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except (sqlite3.Error, TypeError, OverflowError) as e:
            return {
                "success": False,
                "error": str(e) or msg("library.message.could_not_rename_collection"),
            }
        return {"success": True, "collections": collections}

    def delete_collection(self, name: object = "") -> dict[str, object]:
        import sqlite3

        from core.database import delete_collection

        try:
            collections = delete_collection(name)
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except (sqlite3.Error, TypeError, OverflowError) as e:
            return {
                "success": False,
                "error": str(e) or msg("library.message.could_not_delete_collection"),
            }
        return {"success": True, "collections": collections}

    def reorder_collections(self, names: object = None) -> dict[str, object]:
        import sqlite3

        from core.database import reorder_collections

        coerced = self._coerce_names_sequence(names)
        if coerced is None:
            return {
                "success": False,
                "error": msg(
                    "internal.library.collection_order_must_list_of_collection"
                ),
            }

        try:
            collections = reorder_collections(coerced)
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except (sqlite3.Error, TypeError, OverflowError) as e:
            return {
                "success": False,
                "error": str(e) or msg("library.message.could_not_reorder_collections"),
            }
        return {"success": True, "collections": collections}

    def set_game_collections(
        self, game_id: object = None, names: object = None
    ) -> dict[str, object]:
        import sqlite3

        from core.database import set_game_collections

        coerced_game_id = self._coerce_db_id(game_id)
        if coerced_game_id is None:
            return {
                "success": False,
                "error": msg("common.message.no_such_game"),
                "error_code": "game_not_found",
            }
        coerced_names = self._coerce_names_sequence(names)
        if coerced_names is None:
            return {
                "success": False,
                "error": msg(
                    "internal.library.collections_must_list_of_collection_names"
                ),
            }

        try:
            collections = set_game_collections(coerced_game_id, coerced_names)
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except (sqlite3.Error, TypeError, OverflowError) as e:
            return {
                "success": False,
                "error": str(e)
                or msg("library.message.could_not_update_game_collections"),
            }
        return {"success": True, "collections": collections}

    def check_path(self, path: object = "", kind: object = "") -> dict[str, object]:
        """Report whether a typed path points at what its field expects.

        Purely informational: a not-found result never blocks saving.
        """
        if kind not in ("file", "dir", "parent", "runner"):
            return {
                "success": False,
                "error": msg("library.message.unknown_path_kind", kind=kind),
            }

        value = str(path or "").strip()
        if not value:
            return {"ok": False, "reason": msg("common.message.enter_path")}
        expanded = os.path.expanduser(value)

        if kind == "runner":
            if is_linux() and expanded in ("GE-Proton", "UMU-Proton"):
                return {"ok": True, "reason": ""}
            has_separator = "/" in expanded or os.sep in expanded
            if not has_separator and os.altsep is not None:
                has_separator = os.altsep in expanded
            if not has_separator:
                if host_which(expanded) is not None:
                    return {"ok": True, "reason": ""}
                return {
                    "ok": False,
                    "reason": msg("common.message.command_not_found_on_path"),
                }
            if os.path.isfile(expanded):
                return {"ok": True, "reason": ""}
            if os.path.isdir(expanded):
                return {"ok": False, "reason": msg("common.message.expected_file")}
            return {"ok": False, "reason": msg("common.message.file_not_found")}

        if kind == "file":
            if os.path.isfile(expanded):
                return {"ok": True, "reason": ""}
            if os.path.isdir(expanded):
                return {"ok": False, "reason": msg("common.message.expected_file")}
            return {"ok": False, "reason": msg("common.message.file_not_found")}

        if kind == "dir":
            if os.path.isdir(expanded):
                return {"ok": True, "reason": ""}
            if os.path.isfile(expanded):
                return {"ok": False, "reason": msg("common.message.expected_folder")}
            return {"ok": False, "reason": msg("common.message.folder_not_found")}

        # parent: the file may not exist yet, but its folder must.
        if os.path.isdir(expanded) or expanded.endswith(("/", "\\")):
            return {"ok": False, "reason": msg("common.message.expected_file")}
        parent = os.path.dirname(expanded) or "."
        if os.path.isdir(parent):
            return {"ok": True, "reason": ""}
        return {"ok": False, "reason": msg("common.message.folder_not_found")}

    def inspect_game_path(self, exe_path: object = "") -> dict[str, object]:
        from core.game_scan import inspect_game_path

        exe_path_str = os.path.expanduser(str(exe_path or "").strip())
        if not exe_path_str or not os.path.isfile(exe_path_str):
            return {"success": False, "error": msg("add.message.file_not_found")}
        try:
            return {"success": True, **inspect_game_path(exe_path_str)}
        except (OSError, ValueError) as e:
            return {
                "success": False,
                "error": str(e) or msg("add.message.file_not_found"),
            }

    def scan_games_folder(
        self, folder: object = "", pattern: object = ""
    ) -> dict[str, object]:
        """The games below `folder`, read with an optional folder pattern.

        Rows have the pattern fields of `ScannedGame` only with a pattern.
        """
        from core.database import get_all_games, get_library_folders
        from core.folder_pattern import FolderPatternError, parse_folder_pattern
        from core.game_files import exe_in_folder, import_copy_target
        from core.game_scan import (
            PatternScan,
            scan_games_by_pattern,
            scan_games_folder,
            scan_root,
        )

        folder_str = os.path.expanduser(str(folder or "").strip())
        if not folder_str or not os.path.isdir(folder_str):
            return {"success": False, "error": msg("add.message.folder_not_found")}
        if not isinstance(pattern, str):
            return {
                "success": False,
                "error": msg("internal.library.folder_pattern_must_text"),
                "error_code": "invalid_pattern",
            }
        try:
            levels = parse_folder_pattern(pattern) if pattern.strip() else None
        except FolderPatternError as e:
            return {"success": False, "error": str(e), "error_code": "invalid_pattern"}
        root = scan_root(folder_str)
        try:
            known: set[str] = set()
            folded: dict[str, list[str]] = {}
            for game in get_all_games():
                normalized = self._normalize_compare_path(game.get("exe_path"))
                if not normalized:
                    continue
                known.add(normalized)
                folded.setdefault(normalized.casefold(), []).append(normalized)

            def in_library(exe_path: object) -> bool:
                normalized = self._normalize_compare_path(exe_path)
                if not normalized:
                    return False
                if normalized in known:
                    return True
                # A case-insensitive mount (ntfs3, exFAT) resolves a path whose
                # case differs from the stored row, but the strings never
                # compare equal. Confirm the case-folded candidates by inode.
                for candidate in folded.get(normalized.casefold(), []):
                    try:
                        if os.path.samefile(normalized, candidate):
                            return True
                    except (OSError, ValueError):
                        continue
                return False

            library_folders = [path for path in get_library_folders()[0] if path]

            def copy_in_library(game_folder: str, exe_path: str) -> bool:
                # An earlier import copied this folder: the library game has
                # the same launch file where a copy would be.
                launch_file = exe_in_folder(exe_path, game_folder)
                if not launch_file:
                    return False
                targets = [
                    import_copy_target(game_folder, root, os.path.expanduser(path))
                    for path in library_folders
                ]
                return any(
                    in_library(os.path.join(target, launch_file))
                    for target in targets
                    if target
                )

            scan = (
                scan_games_by_pattern(folder_str, levels)
                if levels
                else PatternScan(scan_games_folder(folder_str))
            )
            games: list[dict[str, object]] = []
            for game in scan.games:
                known_game = in_library(game["exe_path"])
                games.append(
                    {
                        **game,
                        "in_library": known_game,
                        "copy_in_library": not known_game
                        and copy_in_library(game["folder"], game["exe_path"]),
                    }
                )
        except (OSError, ValueError) as e:
            return {
                "success": False,
                "error": str(e) or msg("add.message.could_not_scan_folder"),
            }
        return {
            "success": True,
            "games": games,
            "root": root,
            "limit_reached": scan.limit_reached,
        }

    def classify_manual_link(
        self, url: object = "", f95_url: object = "", lc_url: object = ""
    ) -> dict[str, object]:
        """Classify a hand-entered URL without saving or making network requests."""
        result = classify_manual_link_url(
            url,
            f95_url=f95_url if isinstance(f95_url, str) else "",
            lc_url=lc_url if isinstance(lc_url, str) else "",
            resolve_ryuu=resolve_ryuugames_permalink,
        )
        kind = result.get("kind")
        if kind in ("thread", "store_link", "unknown_host"):
            return {"success": True, **result}
        return {"success": False, **result}

    def lookup_lc_partner(self, url: object = "") -> dict[str, object]:
        """Look up an F95 or LewdCorner thread URL in the installed catalog.

        Returns any unclaimed catalog partner (``lc_url`` for an F95 URL when
        "Find LewdCorner threads" is on and the tier is allowed, or ``f95_url`` for an
        LC URL) together with ``catalog_entry`` for the thread (combining F95
        and LC entries when both are present, with F95 values taking priority).
        """
        from core.game_lookup import (
            combined_thread_entry,
            f95_page_entry,
            f95_thread_entries,
            lc_thread_entries,
            lookup_lc_partner,
        )

        from core.source_choices import sites_off

        own_lc = thread_identity("lc", url)
        off = sites_off()
        if ("lc" if own_lc else "f95") in off:
            return {}
        partner = {} if ("f95" if own_lc else "lc") in off else lookup_lc_partner(url)
        identities = {ref.site: ref.external_id for ref in game_identities(partner)}
        result: dict[str, object] = dict(partner)
        if own_lc:
            entry = lc_thread_entries([own_lc.external_id]).get(own_lc.external_id, {})
            f95_id = identities.get("f95", "")
            if entry:
                result["catalog_entry"] = combined_thread_entry(
                    f95_thread_entries([f95_id]).get(f95_id, {}), entry
                )
        else:
            if own_f95 := thread_identity("f95", url):
                f95_id = own_f95.external_id
                f95_entry = f95_thread_entries([f95_id]).get(f95_id, {})
                partner_lc_id = identities.get("lc", "")
                lc_entry = (
                    lc_thread_entries([partner_lc_id]).get(partner_lc_id, {})
                    if partner_lc_id
                    else {}
                )
                if f95_entry and lc_entry:
                    result["catalog_entry"] = combined_thread_entry(f95_entry, lc_entry)
                elif f95_entry:
                    result["catalog_entry"] = f95_page_entry(f95_entry)
        return result

    def add_game(
        self,
        title: object = "",
        exe_path: object = None,
        f95_url: str = "",
        version: str = "",
        cover_image: str = "",
        tags: str = "",
        rating: str = "",
        developer: str = "",
        engine: str = "",
        run_japanese_locale: bool = False,
        run_wayland: bool = False,
        auto_inject_ce: bool = False,
        custom_prefix: str = "",
        proton_version: str = "",
        launch_mode: str = "auto",
        command_line_args: str = "",
        links: object = None,
        lc_url: str = "",
        lc_mode: str = "",
        lc_dismissed: str = "",
        thread_completed: bool | None = None,
        screenshots: object = None,
        thread_onhold: bool | None = None,
        thread_abandoned: bool | None = None,
        thread_states_seen_at: str = "",
        original_title: str = "",
        ownership: object = "",
        personal_bookmarks: object = None,
        catalog_match: object = None,
        cleared_fields: object = None,
        request_id: object = None,
        entered_identities: object = None,
        dropped_cover_stage: object = None,
        collections: object = None,
        site_tags: object = None,
        *,
        fetch_metadata: bool = True,
        match_links: Sequence[Mapping[str, str]] = (),
    ) -> dict[str, object]:
        """Add one game, or attach its thread to the library game it belongs to.

        The Add game dialog also sends (docs/backend.md "Add game submit"):

        - ``cleared_fields``: fields the user emptied on purpose, with the
          value they hid. No catalog value fills them at add, and later source
          reads keep them empty where the source rules allow it.
        - ``request_id``: one ID per draft or pasted row. A repeated submit
          with an ID that already added a game returns that result again and
          adds nothing; one that is still running is refused.
        - ``entered_identities``: ``site:id`` keys the user chose. Each must
          be in the submission and its site must not be turned off now.
        - ``collections``: the ticked collections, sent only when they differ
          from the default. None keeps the default for a new game and changes
          nothing on a game the add attaches to.
        """
        request_key = _add_request_key(request_id)
        if request_key is None:
            return {
                "success": False,
                "error": msg("internal.library.add_request_id_not_valid"),
                "error_code": "invalid_request_id",
            }
        if request_key:
            seen = _ADD_REQUESTS.begin(request_key)
            if seen == "running":
                return {
                    "success": False,
                    "error": msg("add.message.game_already_added"),
                    "error_code": "add_in_progress",
                }
            if seen is not None:
                return {**seen, "repeated": True}
        result: dict[str, object] = {}
        try:
            result = self._add_game_once(
                title=title,
                exe_path=exe_path,
                f95_url=f95_url,
                version=version,
                cover_image=cover_image,
                tags=tags,
                rating=rating,
                developer=developer,
                engine=engine,
                run_japanese_locale=run_japanese_locale,
                run_wayland=run_wayland,
                auto_inject_ce=auto_inject_ce,
                custom_prefix=custom_prefix,
                proton_version=proton_version,
                launch_mode=launch_mode,
                command_line_args=command_line_args,
                links=links,
                lc_url=lc_url,
                lc_mode=lc_mode,
                lc_dismissed=lc_dismissed,
                thread_completed=thread_completed,
                screenshots=screenshots,
                thread_onhold=thread_onhold,
                thread_abandoned=thread_abandoned,
                thread_states_seen_at=thread_states_seen_at,
                original_title=original_title,
                ownership=ownership,
                personal_bookmarks=personal_bookmarks,
                catalog_match=catalog_match,
                cleared_fields=cleared_fields,
                entered_identities=entered_identities,
                collections=collections,
                site_tags=site_tags,
                fetch_metadata=fetch_metadata,
                match_links=match_links,
            )
            created_id = result.get("id")
            if (
                dropped_cover_stage
                and result.get("success")
                and isinstance(created_id, int)
            ):
                from core import native_drop

                if result.get("attached"):
                    native_drop.staged_covers.discard(dropped_cover_stage)
                    result["cover_error"] = msg("add.message.game_already_exists")
                else:
                    warning = native_drop.save_draft_cover(
                        dropped_cover_stage, created_id
                    )
                    if warning:
                        result["cover_error"] = warning
                    else:
                        self.cover_cards.wake()
            return result
        finally:
            if request_key:
                _ADD_REQUESTS.finish(request_key, result)

    def _add_game_once(
        self,
        title: object = "",
        exe_path: object = None,
        f95_url: str = "",
        version: str = "",
        cover_image: str = "",
        tags: str = "",
        rating: str = "",
        developer: str = "",
        engine: str = "",
        run_japanese_locale: bool = False,
        run_wayland: bool = False,
        auto_inject_ce: bool = False,
        custom_prefix: str = "",
        proton_version: str = "",
        launch_mode: str = "auto",
        command_line_args: str = "",
        links: object = None,
        lc_url: str = "",
        lc_mode: str = "",
        lc_dismissed: str = "",
        thread_completed: bool | None = None,
        screenshots: object = None,
        thread_onhold: bool | None = None,
        thread_abandoned: bool | None = None,
        thread_states_seen_at: str = "",
        original_title: str = "",
        ownership: object = "",
        personal_bookmarks: object = None,
        catalog_match: object = None,
        *,
        cleared_fields: object = None,
        entered_identities: object = None,
        collections: object = None,
        site_tags: object = None,
        fetch_metadata: bool = True,
        match_links: Sequence[Mapping[str, str]] = (),
    ) -> dict[str, object]:
        import sqlite3

        from core import lewdcorner
        from core.database import (
            add_game,
            attach_lc_thread,
            find_game_by_lc_url,
            find_game_by_f95_url,
            find_games_by_links,
            get_game,
            replace_game_links,
            update_game,
        )
        from core.game_lookup import (
            combined_thread_entry,
            f95_for_lc,
            f95_thread_entries,
            lc_thread_entries,
        )
        from core.thread_details import THREAD_DETAIL_FIELDS

        try:
            normalized_lc = lewdcorner.validated_thread_url(lc_url)
        except ValueError as exc:
            return {
                "success": False,
                "error": str(exc),
                "error_code": "invalid_lc_url",
            }
        try:
            lc_mode = lewdcorner.normalize_mode(lc_mode)
        except ValueError as exc:
            return {
                "success": False,
                "error": str(exc),
                "error_code": "invalid_lc_mode",
            }
        validated_bookmarks: list[PersonalBookmark] | None = None
        if personal_bookmarks is not None:
            try:
                validated_bookmarks = validate_personal_bookmarks(personal_bookmarks)
            except PersonalBookmarkError as exc:
                return {"success": False, "error": str(exc), "error_code": exc.code}

        cleared = _cleared_add_fields(cleared_fields)
        if cleared is None:
            return {
                "success": False,
                "error": msg("internal.arguments.cleared_fields_not_valid"),
                "error_code": "invalid_cleared_fields",
            }
        entered = _entered_identity_keys(entered_identities)
        if entered is None:
            return {
                "success": False,
                "error": msg("internal.library.chosen_links_not_valid"),
                "error_code": "invalid_entered_identities",
            }
        chosen_collections, problem = _checked_collections(collections)
        if problem:
            return problem

        try:
            entered_threads, manual_links = _manual_site_links(
                links, f95_url, normalized_lc
            )
            normalized_lc = entered_threads.get("lc_url", normalized_lc)
            f95_url = entered_threads.get("f95_url", f95_url)
        except _SiteLinkError as exc:
            err_resp: dict[str, object] = {
                "success": False,
                "error": str(exc),
                "error_code": exc.code,
            }
            if exc.bookmark_candidate is not None:
                err_resp["bookmark_candidate"] = exc.bookmark_candidate
            return err_resp
        except ValueError as exc:
            return {"success": False, "error": str(exc)}
        # Text that is not an F95 thread would be stored as the game's thread URL.
        if str(f95_url or "").strip() and not is_thread_url(f95_url):
            return {
                "success": False,
                "error": msg("add.message.url_not_f95zone_thread"),
                "error_code": "invalid_f95_url",
            }
        submitted = {
            f"{link['source']}:{link['id']}"
            for link in [*_existing_site_links(links), *manual_links]
        }
        for site, url in (("f95", f95_url), ("lc", normalized_lc)):
            if ref := thread_identity(site, url):
                submitted.add(ref.key)
        if entered and (problem := _check_entered_identities(entered, submitted)):
            return problem
        if catalog_match is not None:
            # Directly entered links remain valid without an index. Only a
            # selection from a match preview needs to survive a fresh lookup.
            from core.match_selection import validate_add_match

            if problem := validate_add_match(
                self.discover_index, self._catalog_enabled(), catalog_match, submitted
            ):
                return problem
        lc_id = lewdcorner.extract_thread_id(normalized_lc)
        if normalized_lc and (existing_lc := find_game_by_lc_url(normalized_lc)):
            resp = self._integrity_error_response(
                sqlite3.IntegrityError(
                    msg(
                        "library.message.lewdcorner_thread_already_in_library",
                        address=normalized_lc,
                    )
                )
            )
            return self._with_existing_game(resp, existing_lc)
        partner_id = f95_for_lc(lc_id) if lc_id else None
        partner_url = f"https://f95zone.to/threads/{partner_id}/" if partner_id else ""
        partner_game = find_game_by_f95_url(partner_url) if partner_url else None
        normalized_url = normalize_thread_url(f95_url)
        attach_lc_id: int | None = None
        if partner_game and (
            not normalized_url or thread_urls_match(normalized_url, partner_url)
        ):
            candidate_id = int(str(partner_game["id"]))
            candidate = get_game(candidate_id)
            if candidate and not has_identity(candidate, "lc"):
                attach_lc_id = candidate_id
            elif candidate:
                resp = self._integrity_error_response(
                    sqlite3.IntegrityError(
                        msg(
                            "add.message.lewdcorner_partner_already_in_library",
                            address=normalized_lc,
                        )
                    )
                )
                return self._with_existing_game(resp, candidate)

        lc_entry = (
            lc_thread_entries([lc_id]).get(lc_id, {}) if attach_lc_id is None else {}
        )
        f95_id = extract_thread_id(normalized_url)
        entry = (
            combined_thread_entry(
                f95_thread_entries([f95_id]).get(f95_id, {}), lc_entry
            )
            if lc_entry
            else {}
        )
        # LC page states apply only to an LC-only game; catalog ones keep the
        # time the catalog builder read the thread.
        caller_states = database.caller_thread_states(
            thread_onhold,
            thread_abandoned,
            thread_states_seen_at,
            has_f95=bool(normalized_url or partner_url),
        )
        thread_onhold, thread_abandoned, states_at = caller_states or (None, None, None)
        if entry:
            # A field the user cleared on purpose stays empty.
            if "title" not in cleared and isinstance(title, str) and not title.strip():
                title = str(entry.get("title") or "")
            # A remote release is a wishlist reference, never evidence of
            # the version installed at an executable path.
            if "version" not in cleared and not (
                isinstance(exe_path, str) and exe_path.strip()
            ):
                version = version or str(entry.get("version") or "")
            if "coverImage" not in cleared:
                cover_image = cover_image or str(entry.get("coverImage") or "")
            if "tags" not in cleared:
                tags = tags or str(entry.get("tags") or "")
            if "rating" not in cleared:
                rating = rating or str(entry.get("rating") or "")
            if "developer" not in cleared:
                developer = developer or str(entry.get("developer") or "")
            if "engine" not in cleared:
                engine = engine or str(entry.get("engine") or "")
            if thread_completed is None and entry.get("thread_completed") is not None:
                thread_completed = bool(entry["thread_completed"])
            if (
                states_at is None
                and entry.get("thread_onhold") is not None
                and entry.get("thread_abandoned") is not None
            ):
                thread_onhold = bool(entry["thread_onhold"])
                thread_abandoned = bool(entry["thread_abandoned"])
                states_at = entry.get("thread_states_seen_at")

        if attach_lc_id is None and (not isinstance(title, str) or not title.strip()):
            return {
                "success": False,
                "error": msg("add.message.game_title_required"),
                "error_code": "invalid_title",
            }
        title = str(title or "").strip()

        if not isinstance(exe_path, str):
            return {
                "success": False,
                "error": msg("internal.library.game_executable_path_must_string"),
                "error_code": "invalid_exe_path",
            }

        parsed_ownership = ""
        if ownership is not None and (
            not isinstance(ownership, str) or ownership.strip() != ""
        ):
            parsed_ownership = database.parse_ownership(ownership)
            if not parsed_ownership:
                return {
                    "success": False,
                    "error": msg(
                        "internal.arguments.ownership_must_owned_wishlist_or_unknown"
                    ),
                    "error_code": "invalid_ownership",
                }

        add_game_fn = cast(
            Callable[..., int | None],
            add_game,
        )

        normalized_launch_mode = normalize_launch_mode(launch_mode)
        incoming_links = _existing_site_links(links)
        manual_keys = {(link["source"], link["id"]) for link in manual_links}
        incoming_links = [
            link
            for link in incoming_links
            if (link["source"], link["id"]) not in manual_keys
        ]
        # An LC add is its catalog F95 partner's game, as resolve_page() reads it.
        # `match_links` (Python callers only): catalog partners of the add,
        # used to find the same game in the library but never saved.
        linked_ids = find_games_by_links(
            [*incoming_links, *manual_links, *coerce_store_links(list(match_links))],
            f95_url=normalized_url or partner_url,
            lc_url=normalized_lc,
        )
        existing_thread = (
            find_game_by_f95_url(normalized_url) if normalized_url else None
        )
        attach_id: int | None = None
        attach_fields: dict[str, object] = {"f95_url": normalized_url}
        if attach_lc_id is None and (existing_thread or linked_ids):
            if not existing_thread and len(linked_ids) == 1 and normalized_url:
                linked_game = get_game(linked_ids[0])
                if linked_game and not has_identity(linked_game, "f95"):
                    attach_id = linked_ids[0]
                    # Adding with an executable installs a wishlisted match
                    # instead of dropping the path the user just chose.
                    if exe_path.strip() and not database.is_game_installed(linked_game):
                        attach_fields["exe_path"] = exe_path
                        if version.strip():
                            attach_fields["version"] = version
                        if parsed_ownership:
                            attach_fields["ownership"] = parsed_ownership
                        elif database.is_game_wishlisted(linked_game):
                            attach_fields["ownership"] = database.OWNERSHIP_OWNED
            if attach_id is None:
                dup_game = existing_thread or (
                    get_game(linked_ids[0]) if linked_ids else None
                )
                dup_resp: dict[str, object] = {
                    "success": False,
                    "error": msg("add.message.game_with_url_already_in_library"),
                    "error_code": "duplicate_url",
                }
                # A store link can belong to several games; a thread cannot.
                return self._with_existing_game(
                    dup_resp,
                    dup_game,
                    same_thread=existing_thread is not None
                    or (
                        bool(partner_url)
                        and dup_game is not None
                        and thread_urls_match(
                            str(dup_game.get("f95_url") or ""), partner_url
                        )
                    ),
                )

        try:
            if attach_lc_id is not None:
                # Adding with an executable installs a wishlisted partner,
                # as the F95 attach below does.
                if not attach_lc_thread(
                    attach_lc_id,
                    normalized_lc,
                    partner_url,
                    exe_path=exe_path,
                    version=version,
                    ownership=parsed_ownership,
                    personal_bookmarks=validated_bookmarks or (),
                ):
                    return self._integrity_error_response(
                        sqlite3.IntegrityError(
                            msg(
                                "add.message.lewdcorner_thread_could_not_attached",
                                address=normalized_lc,
                            )
                        )
                    )
                if manual_links:
                    replace_game_links(
                        attach_lc_id,
                        "user",
                        [*database.get_game_links(attach_lc_id), *manual_links],
                    )
                if chosen_collections:
                    database.add_chosen_collections(attach_lc_id, chosen_collections)
                self.source_resolver.enqueue([attach_lc_id])
                self._refresh_synced_library()
                return {
                    "success": True,
                    "id": attach_lc_id,
                    "attached": True,
                    "attached_lc": True,
                }
            if attach_id is not None:
                with _THREAD_ATTACH_LOCK:
                    # Read again: another request can have attached a thread
                    # since the first check.
                    linked = get_game(attach_id)
                    if not linked or has_identity(linked, "f95"):
                        return self._with_existing_game(
                            {
                                "success": False,
                                "error": msg(
                                    "add.message.game_with_url_already_in_library"
                                ),
                                "error_code": "duplicate_url",
                            },
                            find_game_by_f95_url(normalized_url),
                        )
                    if normalized_lc:
                        if has_identity(linked, "lc"):
                            return self._with_existing_game(
                                self._integrity_error_response(
                                    sqlite3.IntegrityError(
                                        msg(
                                            "library.message.lewdcorner_thread_already_in_library",
                                            address=normalized_lc,
                                        )
                                    )
                                ),
                                find_game_by_lc_url(normalized_lc),
                            )
                        attach_fields["lc_url"] = normalized_lc
                    if validated_bookmarks:
                        existing_bm = decode_personal_bookmarks(
                            linked.get("personal_bookmarks")
                        )
                        attach_fields["personal_bookmarks"] = [
                            *existing_bm,
                            *validated_bookmarks,
                        ]
                    if manual_links:
                        _ = update_game(
                            attach_id,
                            attach_fields,
                            user_links=[
                                *database.get_game_links(attach_id),
                                *manual_links,
                            ],
                        )
                    else:
                        _ = update_game(attach_id, attach_fields)
                if chosen_collections:
                    database.add_chosen_collections(attach_id, chosen_collections)
                game_id = attach_id
            else:
                original_tags, problem = _checked_site_tags(site_tags)
                if problem:
                    return problem
                game_id = add_game_fn(
                    title,
                    exe_path,
                    normalized_url,
                    version=version,
                    cover_image=cover_image,
                    tags=tags,
                    rating=rating,
                    developer=developer,
                    engine=engine,
                    run_japanese_locale=run_japanese_locale,
                    run_wayland=run_wayland,
                    auto_inject_ce=auto_inject_ce,
                    custom_prefix=custom_prefix,
                    proton_version=proton_version,
                    launch_mode=normalized_launch_mode,
                    command_line_args=command_line_args,
                    lc_url=normalized_lc,
                    lc_mode=lc_mode,
                    lc_dismissed=lc_dismissed
                    if lc_dismissed.isascii() and lc_dismissed.isdigit()
                    else "",
                    # Image URLs read from an LC page; F95 adds get theirs from the thread scrape.
                    screenshots=lewdcorner.page_screenshots(screenshots)
                    if normalized_lc
                    else [],
                    original_title=str(original_title or "").strip(),
                    ownership=parsed_ownership,
                    collections=chosen_collections,
                    site_tags=original_tags if "tags" not in cleared else [],
                    **(
                        {"personal_bookmarks": validated_bookmarks}
                        if validated_bookmarks is not None
                        else {}
                    ),
                    **({"user_links": manual_links} if manual_links else {}),
                )
            if game_id is not None and attach_id is None and normalized_lc:
                details = {
                    field: entry[field]
                    for field in THREAD_DETAIL_FIELDS
                    if entry.get(field)
                }
                if thread_completed is not None:
                    details["thread_completed"] = thread_completed
                # Both states come from one prefix read, so they are set together.
                if thread_onhold is not None and thread_abandoned is not None:
                    details["thread_onhold"] = thread_onhold
                    details["thread_abandoned"] = thread_abandoned
                    details[database.THREAD_STATES_AT_COLUMN] = states_at
                if details:
                    _ = update_game(game_id, details)
            if game_id is not None and attach_id is None and cleared:
                _keep_cleared_fields(game_id, cleared)
            if game_id is not None and incoming_links:
                replace_game_links(
                    game_id,
                    "f95_post" if normalized_url and not normalized_lc else "page",
                    incoming_links,
                )
        except sqlite3.IntegrityError as exc:
            return self._integrity_error_response(exc)
        except PersonalBookmarkError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        except (sqlite3.Error, TypeError, ValueError, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("add.message.could_not_add_game"),
            }

        from core.source_choices import automatic_site_allowed

        self.cover_cache.wake()
        self._schedule_steam_sync()
        # Discover adds from catalog data only and sends no F95 request.
        # Under Local only or when F95 is off, skip background F95 backfill.
        metadata_pending = (
            fetch_metadata
            and bool(normalized_url)
            and game_id is not None
            and automatic_site_allowed("f95")
        )
        if metadata_pending:
            assert game_id is not None
            needs_metadata_backfill = (
                attach_id is not None
                or self._is_missing_text(engine)
                or self._is_missing_text(cover_image)
                or not self._normalize_tags_csv(tags)
                or self._is_missing_text(developer)
            )
            # F95 requests are paced app-wide and can queue behind a folder import,
            # so the game is saved now and its card shows a loading state until this finishes.
            with self._metadata_lock:
                self._metadata_pending.add(game_id)
            threading.Thread(
                target=self._fetch_added_game_metadata,
                args=(game_id, normalized_url, needs_metadata_backfill),
                daemon=True,
            ).start()
        elif game_id is not None and fetch_metadata:
            self.source_resolver.enqueue([game_id])

        return {
            "success": True,
            "id": game_id,
            "title": title,
            "metadata_pending": metadata_pending,
            "attached": attach_id is not None,
        }

    @staticmethod
    def _integrity_error_response(exc: Exception) -> dict[str, object]:
        # Both the app-level guard ("duplicate f95_url") and the unique index
        # ("UNIQUE constraint failed: games.f95_url") name the column.
        if "LewdCorner" in str(exc) or "games.lc_url" in str(exc):
            return {"success": False, "error": str(exc), "error_code": "duplicate_url"}
        if "f95_url" in str(exc):
            return {
                "success": False,
                "error": msg("add.message.game_with_url_already_in_library"),
                "error_code": "duplicate_url",
            }
        return {"success": False, "error": str(exc)}

    @staticmethod
    def _with_existing_game(
        response: dict[str, object],
        existing: Mapping[str, object] | None,
        *,
        same_thread: bool = True,
    ) -> dict[str, object]:
        """Name the library game that has the link already.

        `same_thread` lets the UI offer to add the file to it as a part.
        """
        if existing is not None:
            response["existing_game_id"] = existing["id"]
            response["existing_title"] = str(existing.get("title") or "")
            response["same_thread"] = same_thread
        return response

    def add_game_part(
        self, game_id: object = None, fields: object = None
    ) -> dict[str, object]:
        """Add an executable on disk to a game as a part. Changes no files.

        `fields`: `name`, `exe_path`, optional `version`, and `installed_name`
        for a default target without a name. A game without an executable gets
        the file as its default target.
        """
        import sqlite3

        from core.api_mixins.launch import detect_part_root
        from core.archive_install import (
            absolute_game_path,
            is_latest_version,
            part_names_problem,
            real_path,
        )
        from core.game_parts import installed_part_name

        def refused(error: str, code: str, **extra: object) -> dict[str, object]:
            return {"success": False, "error": error, "error_code": code, **extra}

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return refused(msg("common.message.game_not_found"), "game_not_found")
        if not isinstance(fields, Mapping):
            return refused(
                msg("internal.arguments.fields_must_object"), "invalid_fields"
            )
        values = cast(Mapping[str, object], fields)
        texts: dict[str, str] = {}
        for key in ("name", "exe_path", "version", "installed_name"):
            value = values.get(key, "")
            if not isinstance(value, str):
                return refused(
                    msg("internal.library.part_details_must_text"), "invalid_fields"
                )
            texts[key] = value.strip()
        exe_path = absolute_game_path(texts["exe_path"])
        if not exe_path or not os.path.isfile(exe_path):
            return refused(msg("game.message.file_not_found"), "missing_file")
        name, version = texts["name"], texts["version"]
        if not name:
            return refused(msg("add.install.enter_a_name"), "invalid_part_name")

        with self._status_lock:
            busy = self._game_busy_reason(coerced_id)
            if busy:
                return refused(busy, "game_busy")
            game = database.get_game(coerced_id)
            if game is None:
                return refused(msg("common.message.game_not_found"), "game_not_found")
            targets = database.list_game_launch_targets(coerced_id)
            key = os.path.normcase(real_path(exe_path))
            if any(
                path and os.path.normcase(real_path(absolute_game_path(path))) == key
                for path in (
                    str(game.get("exe_path") or ""),
                    *(t["exe_path"] for t in targets),
                )
            ):
                return refused(
                    msg("game.message.game_already_has_executable"),
                    "duplicate_executable",
                )
            release = is_latest_version(game, version)
            try:
                if not str(game.get("exe_path") or "").strip():
                    changes: dict[str, object] = {
                        "exe_path": exe_path,
                        "default_target_label": name,
                        "default_launch_mode": "",
                    }
                    if release:
                        changes["version"] = version
                    if database.is_game_wishlisted(game):
                        changes["ownership"] = database.OWNERSHIP_OWNED
                    _ = database.update_game(
                        coerced_id,
                        changes,
                        default_part=""
                        if release
                        else database.encode_default_part(exe_path, version),
                    )
                else:
                    default_name = str(game.get("default_target_label") or "").strip()
                    if not default_name and not texts["installed_name"]:
                        return refused(
                            msg("add.install.enter_the_name"),
                            "installed_name_required",
                            installed_name=installed_part_name(
                                game, database.default_target_version(game)
                            ),
                        )
                    problem = part_names_problem(
                        game, targets, name, texts["installed_name"]
                    )
                    if problem:
                        return refused(problem, "invalid_part_name")
                    _ = database.add_game_part(
                        coerced_id,
                        label=name,
                        exe_path=exe_path,
                        version=version,
                        install_root=detect_part_root(game, exe_path, version, None),
                        is_release=release,
                        default_label=default_name or texts["installed_name"],
                    )
            except (sqlite3.Error, ValueError) as exc:
                return refused(
                    str(exc) or msg("game.message.could_not_add_part"), "invalid_fields"
                )

        self._schedule_steam_sync()
        self._refresh_synced_library()
        return {"success": True, "changed_game_ids": [coerced_id]}

    def delete_game(self, game_id: object = None) -> dict[str, object]:
        import sqlite3

        from core.database import get_connection, get_game

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }

        try:
            previous_game = get_game(coerced_id)
            with closing(get_connection()) as conn:
                exists = cast(
                    object,
                    conn.execute(
                        "SELECT 1 FROM games WHERE id = ?", (coerced_id,)
                    ).fetchone(),
                )
            if exists is None:
                return {
                    "success": False,
                    "error": msg("common.message.game_not_found"),
                    "error_code": "game_not_found",
                }
            # A running game would keep writing playtime to a deleted row, and
            # an install or mod tool would recreate files for it. The game stays
            # reserved until removal ends, so none of them can start meanwhile.
            with self._status_lock:
                running = coerced_id in self.get_running_games()
                busy = None if running else self._game_busy_reason(coerced_id)
                if not running and not busy:
                    self._removing.add(coerced_id)
            if running:
                return {
                    "success": False,
                    "error": msg("library.message.close_game_before_removing"),
                    "error_code": "game_running",
                }
            if busy:
                return {"success": False, "error": busy, "error_code": "game_busy"}
            try:
                self._remove_game_entry(coerced_id, previous_game)
            finally:
                with self._status_lock:
                    self._removing.discard(coerced_id)
        except (sqlite3.Error, TypeError, ValueError, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("library.message.could_not_delete_game"),
            }
        return {"success": True, "changed_game_ids": [coerced_id]}

    def _retire_save_backups(self, game_id: int) -> None:
        """Save backups outlive the library entry: they move aside, out of
        reach of a later game that gets the same ID."""
        from datetime import datetime

        from core.game_saves import game_backup_dir
        from core.save_backup_folder import REMOVED_FOLDER

        _ = self._wait_for_auto_backup(game_id)
        root = self._save_backups_root()
        backup_dir = game_backup_dir(root, game_id)
        if not os.path.isdir(backup_dir) or os.path.islink(backup_dir):
            return
        removed_root = os.path.join(root, REMOVED_FOLDER)
        os.makedirs(removed_root, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        os.replace(backup_dir, os.path.join(removed_root, f"{game_id}_{stamp}"))

    def _remove_game_entry(
        self, coerced_id: int, previous_game: Mapping[str, object] | None
    ) -> None:
        """The "Remove from library" body, after the running and busy checks.

        Raises sqlite3.Error when the row cannot be deleted; the clean-up
        after that only logs its failures.
        """
        self.cover_cache.delete_game(coerced_id)
        try:
            from core.game_attachments import remove_game_attachments

            remove_game_attachments(coerced_id)
        except Exception as exc:
            print(f"[wLib] Failed to remove attachments for game {coerced_id}: {exc}")
        try:
            from core.game_covers import delete_cover_file

            if previous_game:
                delete_cover_file(previous_game.get("cover_local"))
            self.cover_cards.sweep()
        except Exception as exc:
            print(f"[wLib] Failed to remove cover for game {coerced_id}: {exc}")
        try:
            # A running move reads these folders: then this waits for its end.
            if not self._save_backup_mover.run_after(
                lambda: self._retire_save_backups(coerced_id)
            ):
                self._retire_save_backups(coerced_id)
        except Exception as exc:
            print(f"[wLib] Failed to keep save backups for game {coerced_id}: {exc}")
        try:
            self._download_queue.forget_game(coerced_id)
        except Exception as exc:
            print(
                f"[wLib] Failed to remove downloads of game {coerced_id}: {type(exc).__name__}"
            )
        try:
            from core.downloads.torrents import supervisor as torrent_supervisor

            # Seeding torrents have no queue row; they go here.
            torrent_supervisor.forget_game(coerced_id)
        except Exception as exc:
            print(
                f"[wLib] Failed to remove torrents of game {coerced_id}: {type(exc).__name__}"
            )
        try:
            from core.game_sandbox import retire_sandbox_folder

            _ = retire_sandbox_folder(coerced_id)
        except Exception as exc:
            print(f"[wLib] Failed to move the sandbox of game {coerced_id}: {exc}")
        try:
            from core.game_sandbox import retire_web_player_folder

            _ = retire_web_player_folder(coerced_id)
        except Exception as exc:
            print(
                f"[wLib] Failed to move the web player storage of game {coerced_id}: {exc}"
            )
        try:
            from core.web_video import delete_scan_cache

            _ = delete_scan_cache(coerced_id)
        except Exception as exc:
            print(
                f"[wLib] Failed to delete the video check of game {coerced_id}: {exc}"
            )
        from core.storage_usage import notify_storage_game_changed

        try:
            notify_storage_game_changed(self, coerced_id, "remove")
        except Exception as exc:
            print(
                f"[wLib] Failed to update storage data for removed game {coerced_id}: {exc}"
            )
        with self._metadata_lock:
            self._metadata_pending.discard(coerced_id)
        self._schedule_steam_sync()

    # ── Uninstall and move ──

    @staticmethod
    def _coerce_id_list(value: object) -> list[int] | None:
        if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
            return None
        ids: list[int] = []
        for item in value:
            try:
                game_id = int(str(item))
            except (TypeError, ValueError):
                return None
            if game_id not in ids:
                ids.append(game_id)
        return ids

    def plan_game_uninstall(
        self,
        game_ids: object = None,
        root_overrides: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        """Each game's root, guard result, saves folder and blocked reason."""
        from core.game_files import coerce_overrides, plan_uninstall

        ids = self._coerce_id_list(game_ids)
        if ids is None:
            return {
                "success": False,
                "error": msg("library.message.choose_games_to_uninstall"),
            }
        target = self._coerce_db_id(target_id)
        if target_id is not None and (not target or len(ids) != 1):
            return {
                "success": False,
                "error": msg("library.message.choose_one_game_version"),
            }
        try:
            games = plan_uninstall(
                ids,
                coerce_overrides(root_overrides),
                self._game_file_hooks(),
                target_id=target,
            )
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("library.message.could_not_plan_uninstall"),
            }
        return {"success": True, "games": games}

    def _reserve_uninstall(self, game_id: int) -> str | None:
        from core.game_files import UNINSTALL_RUNNING

        with self._status_lock:
            if game_id in self.get_running_games():
                return UNINSTALL_RUNNING
            busy = self._game_busy_reason(game_id)
            if busy:
                return busy
            self._uninstalling.add(game_id)
        return None

    def _release_uninstall(self, game_id: int) -> None:
        with self._status_lock:
            self._uninstalling.discard(game_id)

    def _backup_saves_before_uninstall(
        self, game_id: int, made: set[str]
    ) -> str | None:
        """`made` holds the backups of this uninstall; the limit spares them."""
        from core.database import get_game, get_save_backup_keep
        from core.game_saves import (
            BackupReason,
            GameSavesError,
            NothingToBackUpError,
            backup_saves,
        )

        effective = self._effective_saves_folder(game_id)
        if not effective:
            return None
        game = get_game(game_id) or {}
        try:
            with self._save_operation(game_id):
                backup = backup_saves(
                    effective,
                    self._save_backups_root(),
                    game_id,
                    get_save_backup_keep(),
                    protect=made,
                    reason=BackupReason(
                        "uninstall", database.default_target_version(game)
                    ),
                    title=str(game.get("title") or ""),
                )
        except NothingToBackUpError:
            return None
        except GameSavesError as exc:
            return str(exc) or msg("game.message.save_backup_failed")
        made.add(backup.name)
        return None

    def _backup_save_files_before_uninstall(
        self,
        game_id: int,
        folder: str,
        files: Sequence[str] | None,
        made: set[str],
    ) -> str | None:
        from core.database import get_game, get_save_backup_keep
        from core.game_saves import (
            BackupReason,
            GameSavesError,
            NothingToBackUpError,
            backup_saves,
        )

        title = str((get_game(game_id) or {}).get("title") or "")
        try:
            with self._save_operation(game_id):
                backup = backup_saves(
                    folder,
                    self._save_backups_root(),
                    game_id,
                    get_save_backup_keep(),
                    protect=made,
                    files=files,
                    # The folder can be the default or a kept version: no version.
                    reason=BackupReason("uninstall"),
                    title=title,
                )
        except NothingToBackUpError:
            return None
        except GameSavesError as exc:
            return str(exc) or msg("game.message.save_backup_failed")
        made.add(backup.name)
        return None

    def _remove_entry_after_uninstall(self, game_id: int) -> None:
        from core.database import get_game

        self._remove_game_entry(game_id, get_game(game_id))

    def uninstall_games(
        self, game_ids: object = None, options: object = None
    ) -> dict[str, object]:
        """Uninstall games after the Undo offer ended; one result per game.

        options: {backup_saves, remove_from_library, root_overrides}.
        """
        from core.game_files import UninstallHooks, coerce_overrides, run_uninstall

        ids = self._coerce_id_list(game_ids)
        if ids is None:
            return {
                "success": False,
                "error": msg("library.message.choose_games_to_uninstall"),
            }
        opts: Mapping[str, object] = (
            cast(Mapping[str, object], options) if isinstance(options, Mapping) else {}
        )
        target = self._coerce_db_id(opts.get("target_id"))
        if opts.get("target_id") is not None and (
            not target or len(ids) != 1 or opts.get("remove_from_library")
        ):
            return {
                "success": False,
                "error": msg("library.message.choose_one_game_version"),
            }
        base = self._game_file_hooks()
        # Each version can have saves of its own. The backups of one uninstall
        # must not push each other out.
        made: defaultdict[int, set[str]] = defaultdict(set)
        hooks = UninstallHooks(
            version_saves=base.version_saves,
            backup_version=lambda game_id, folder: (
                self._backup_save_files_before_uninstall(
                    game_id, folder, None, made[game_id]
                )
            ),
            running=base.running,
            busy=base.busy,
            saves_folder=base.saves_folder,
            reserve=self._reserve_uninstall,
            release=self._release_uninstall,
            backup_saves=lambda game_id: self._backup_saves_before_uninstall(
                game_id, made[game_id]
            ),
            backup_save_files=lambda game_id, folder, files: (
                self._backup_save_files_before_uninstall(
                    game_id, folder, files, made[game_id]
                )
            ),
            remove_entry=self._remove_entry_after_uninstall,
        )
        results = run_uninstall(
            ids,
            coerce_overrides(opts.get("root_overrides")),
            target_id=target,
            backup=bool(opts.get("backup_saves")),
            remove_from_library=bool(opts.get("remove_from_library")),
            hooks=hooks,
        )
        failed = [result for result in results if not result["success"]]
        removed_from_lib = bool(opts.get("remove_from_library"))
        from core.storage_usage import notify_storage_game_changed

        for result in results:
            if result["success"]:
                res_gid = self._coerce_db_id(result.get("game_id"))
                if res_gid is not None:
                    try:
                        notify_storage_game_changed(
                            self,
                            res_gid,
                            "update"
                            if target
                            else "remove"
                            if removed_from_lib
                            else "uninstall",
                            removed_versions=(target,) if target else (),
                        )
                    except Exception as exc:
                        print(
                            f"[wLib] Failed to update storage report after uninstall {res_gid}: {exc}"
                        )
        if len(failed) < len(results):
            self._schedule_steam_sync()
        response: dict[str, object] = {
            "success": not failed,
            "results": results,
            "uninstalled": len(results) - len(failed),
            "failed": len(failed),
        }
        if failed:
            response["error"] = str(failed[0]["error"])
        return response

    def plan_game_move(
        self,
        game_ids: object = None,
        dest_parent: object = "",
        root_overrides: object = None,
    ) -> dict[str, object]:
        """The uninstall checks plus the move checks and each game's size."""
        from core.game_files import coerce_overrides, plan_move

        ids = self._coerce_id_list(game_ids)
        if ids is None:
            return {
                "success": False,
                "error": msg("library.message.choose_games_to_move"),
            }
        dest = (
            self._normalize_selected_path(dest_parent)
            if isinstance(dest_parent, str)
            else ""
        )
        try:
            games = plan_move(
                ids, dest, coerce_overrides(root_overrides), self._game_file_hooks()
            )
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("library.message.could_not_plan_move"),
            }
        return {"success": True, "games": games}

    def start_game_move(
        self,
        game_ids: object = None,
        dest_parent: object = "",
        root_overrides: object = None,
    ) -> dict[str, object]:
        """Add games to the end of the move queue. Each job checks its plan again."""
        from core.game_files import MoveJob, coerce_overrides

        ids = self._coerce_id_list(game_ids)
        if not ids:
            return {
                "success": False,
                "error": msg("library.message.choose_games_to_move"),
            }
        dest = (
            self._normalize_selected_path(dest_parent)
            if isinstance(dest_parent, str)
            else ""
        )
        if not dest or not os.path.isdir(dest):
            return {
                "success": False,
                "error": msg("common.message.destination_folder_does_not_exist"),
            }
        overrides = coerce_overrides(root_overrides)
        queued = self._game_moves.enqueue(
            [
                MoveJob(
                    game_id=game_id,
                    dest_parent=dest,
                    root_override=overrides.get(game_id, ""),
                )
                for game_id in ids
            ]
        )
        return {"success": True, "queued": queued}

    def _import_copy_destination(self, dest: object) -> str:
        """The configured library folder that `dest` names, or "" for any other."""
        from core.database import get_library_folders

        wanted = self._normalize_compare_path(dest if isinstance(dest, str) else "")
        for path in get_library_folders()[0]:
            if wanted and self._normalize_compare_path(path) == wanted:
                return os.path.abspath(os.path.expanduser(path))
        return ""

    def plan_import_copy(
        self, folders: object = None, dest: object = "", root: object = ""
    ) -> dict[str, object]:
        """What the copy of up to 100 scanned game folders needs, and what blocks it.

        `root` is the scanned folder. Each copy keeps its path below it, or
        only its folder's name when `root` is empty.
        """
        from core.archive_install import library_folder_status
        from core.game_files import plan_import_copy

        if not isinstance(folders, list) or not isinstance(root, str):
            return {
                "success": False,
                "error": msg("library.message.choose_games_to_copy"),
            }
        paths = [
            os.path.abspath(os.path.expanduser(path))
            for path in cast(list[object], folders)
            if isinstance(path, str) and path.strip()
        ]
        if len(paths) != len(cast(list[object], folders)):
            return {
                "success": False,
                "error": msg("library.message.choose_games_to_copy"),
            }
        if len(paths) > _MAX_COPY_PLAN_FOLDERS:
            return {
                "success": False,
                "error": msg(
                    "library.message.too_many_folders_maximum",
                    limit=_MAX_COPY_PLAN_FOLDERS,
                ),
            }
        destination = self._import_copy_destination(dest)
        if not destination:
            return {
                "success": False,
                "error": msg("library.message.choose_one_of_library_folders"),
            }
        try:
            planned = plan_import_copy(
                paths, destination, root=os.path.expanduser(root.strip())
            )
            status = library_folder_status(destination, False)
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("library.message.could_not_check_copy"),
            }
        return {
            "success": True,
            "folders": planned,
            "free_bytes": status["free_bytes"],
        }

    def start_game_copy(
        self, items: object = None, dest: object = "", root: object = ""
    ) -> dict[str, object]:
        """Queue copies of imported games into a library folder.

        Each item is `{game_id, folder, exe_path}`, with the folder and the
        launch file of the scan. A game that starts another file (the import
        joined the row to an installed game) is left out. `root` is the scanned
        folder, as in `plan_import_copy()`. Each job checks its folder again.
        """
        from core.archive_install import library_folder_status
        from core.game_files import (
            MoveJob,
            game_starts_scanned_file,
            import_copy_target,
        )

        if not isinstance(items, list) or not items or not isinstance(root, str):
            return {
                "success": False,
                "error": msg("library.message.choose_games_to_copy"),
            }
        destination = self._import_copy_destination(dest)
        if not destination:
            return {
                "success": False,
                "error": msg("library.message.choose_one_of_library_folders"),
            }
        if not library_folder_status(destination, False)["available"]:
            return {
                "success": False,
                "error": msg("library.message.library_folder_not_available"),
            }
        scanned_folder = os.path.expanduser(root.strip())
        jobs: list[MoveJob] = []
        for raw in cast(list[object], items):
            item = cast(Mapping[str, object], raw) if isinstance(raw, Mapping) else None
            game_id = self._coerce_db_id(item.get("game_id")) if item else None
            folder = item.get("folder") if item else None
            exe_path = item.get("exe_path") if item else None
            if (
                game_id is None
                or not isinstance(folder, str)
                or not folder.strip()
                or not isinstance(exe_path, str)
                or not exe_path.strip()
            ):
                return {
                    "success": False,
                    "error": msg("library.message.choose_games_to_copy"),
                }
            if not game_starts_scanned_file(
                game_id, os.path.expanduser(folder), os.path.expanduser(exe_path)
            ):
                continue
            source = os.path.abspath(os.path.expanduser(folder))
            target = import_copy_target(source, scanned_folder, destination)
            if not target:
                return {
                    "success": False,
                    "error": msg("library.message.choose_games_to_copy"),
                }
            jobs.append(
                MoveJob(
                    game_id=game_id,
                    dest_parent=os.path.dirname(target),
                    keep_source=True,
                    source_root=source,
                )
            )
        return {"success": True, "queued": self._game_moves.enqueue(jobs)}

    def get_move_status(self) -> dict[str, object]:
        return {"success": True, **self._game_moves.status()}

    def cancel_game_move(self, cancel_all: object = False) -> dict[str, object]:
        self._game_moves.cancel(bool(cancel_all))
        return {"success": True}

    def update_game(
        self, game_id: object = None, fields: object = None
    ) -> dict[str, object]:
        import sqlite3

        from core.cover_links import web_cover_link
        from core.database import get_game, update_game
        from core.thread_details import BASELINE_COLUMN

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }

        if fields is not None and not isinstance(fields, Mapping):
            return {
                "success": False,
                "error": msg("internal.arguments.fields_must_object"),
                "error_code": "invalid_fields",
            }

        updated_fields: dict[str, object] = dict(
            cast(Mapping[str, object], fields or {})
        )
        if {
            database.FIELD_CHOICES_COLUMN,
            database.PERSONAL_FIELDS_COLUMN,
            TAG_POLICY_COLUMN,
        } & updated_fields.keys():
            return {
                "success": False,
                "error_code": "invalid_fields",
                "error": msg("game.message.use_follow_copy_or_reset"),
            }
        if "field_undo_token" in updated_fields:
            token = updated_fields["field_undo_token"]
            with self._field_order_undo_lock:
                undo = (
                    self._game_field_undo.get(token) if isinstance(token, str) else None
                )
                if (
                    undo is None
                    or undo[0].game_id != coerced_id
                    or len(updated_fields) != 1
                ):
                    return {
                        "success": False,
                        "error_code": "undo_expired",
                        "error": msg("game.message.field_change_cannot_undone"),
                    }
                _ = self._game_field_undo.pop(str(token))
            try:
                if not database.undo_field_change(*undo):
                    return {
                        "success": False,
                        "error_code": "changed_since",
                        "error": msg("game.message.field_changed_again"),
                    }
            except sqlite3.Error as exc:
                return {
                    "success": False,
                    "error": str(exc) or msg("game.message.could_not_restore_field"),
                }
            self.cover_cache.wake()
            self._schedule_steam_sync()
            return {"success": True, "changed_game_ids": [coerced_id]}

        # Only the installer records install activity.
        _ = updated_fields.pop("last_installed_at", None)
        # Only Allow (`allow_launch_commands`) and a saved command end a review.
        _ = updated_fields.pop("launch_commands_review", None)
        if any(
            key in updated_fields for key in ("pre_launch_command", "post_exit_command")
        ):
            updated_fields["launch_commands_review"] = 0
        title = updated_fields.get("title")
        if title is not None:
            # None is ignored by the database helper, like every other field.
            if not isinstance(title, str) or not title.strip():
                return {
                    "success": False,
                    "error": msg("game.message.game_title_cannot_empty"),
                    "error_code": "invalid_title",
                }
            updated_fields["title"] = title.strip()

        try:
            stored = get_game(coerced_id)
        except (sqlite3.Error, TypeError, ValueError, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("game.message.could_not_update_game"),
            }
        if stored is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }

        if updated_fields.get("user_screenshots") is not None:
            # Added files count too, but an edit that adds no link always passes.
            from core import user_screenshots as own

            try:
                new_links = validate_user_screenshots(
                    updated_fields["user_screenshots"]
                )
            except ManualDetailError as exc:
                return {"success": False, "error": str(exc), "error_code": exc.code}
            old_links = decode_user_screenshots(stored.get("user_screenshots"))
            if own.links_exceed_limit(coerced_id, len(old_links), len(new_links)):
                return {
                    "success": False,
                    "error": own.LIMIT_MESSAGE,
                    "error_code": "invalid_user_screenshots",
                }

        cover_link = updated_fields.get("cover_image_path")
        if cover_link is not None and BASELINE_COLUMN not in updated_fields:
            # A path from an older wLib may stay, and a source Undo may put it back.
            checked_link = web_cover_link(cover_link)
            stored_link = str(stored.get("cover_image_path") or "")
            if checked_link is not None:
                updated_fields["cover_image_path"] = checked_link
            elif str(cover_link).strip() == stored_link.strip():
                del updated_fields["cover_image_path"]
            else:
                return {
                    "success": False,
                    "error": msg("game.message.cover_link_not_valid"),
                    "error_code": "invalid_cover_link",
                }

        # A user's tag edit is recorded apart from the source lists.
        updated_fields.update(user_tag_edit_fields(stored, updated_fields))
        if "f95_url" in updated_fields:
            updated_fields["f95_url"] = normalize_thread_url(
                str(updated_fields["f95_url"] or "")
            )
        if "launch_mode" in updated_fields:
            updated_fields["launch_mode"] = normalize_launch_mode(
                updated_fields["launch_mode"]
            )
        if "default_launch_mode" in updated_fields:
            try:
                updated_fields["default_launch_mode"] = (
                    database.validate_target_launch_mode(
                        updated_fields["default_launch_mode"]
                    )
                )
            except ValueError as exc:
                return {
                    "success": False,
                    "error": str(exc),
                    "error_code": "invalid_launch_mode",
                }
        if "ownership" in updated_fields:
            raw_ownership = updated_fields["ownership"]
            if raw_ownership is None:
                _ = updated_fields.pop("ownership", None)
            else:
                parsed_update_ownership = database.parse_ownership(raw_ownership)
                if not parsed_update_ownership:
                    return {
                        "success": False,
                        "error": msg(
                            "internal.arguments.ownership_must_owned_wishlist_or_unknown"
                        ),
                        "error_code": "invalid_ownership",
                    }
                updated_fields["ownership"] = parsed_update_ownership
        if "display_server" in updated_fields:
            updated_fields["display_server"] = display_server.normalize_game_value(
                updated_fields["display_server"]
            )
        if updated_fields.get("save_path_override") is not None:
            # Same rules as set_game_save_folder, so this path can't bypass them.
            from core.game_saves import GameSavesError, validate_save_override

            raw_override = updated_fields["save_path_override"]
            if not isinstance(raw_override, str):
                return {
                    "success": False,
                    "error": msg("game.message.saves_folder_must_path"),
                }
            try:
                updated_fields["save_path_override"] = validate_save_override(
                    raw_override, self._save_backup_protected_folders()
                )
            except GameSavesError as exc:
                return {"success": False, "error": str(exc)}

        raw_links = updated_fields.pop("links", None)
        has_links_update = isinstance(raw_links, list)
        source_trigger_keys = {
            "f95_url",
            "lc_url",
            "lc_mode",
            "primary_source",
            "ignored_sources",
            database.SOURCE_LISTINGS_COLUMN,
        }

        before_locked = effective_locked_fields(stored)
        triggers_source_resolve = BASELINE_COLUMN not in updated_fields and (
            has_links_update
            or any(key in updated_fields for key in source_trigger_keys)
        )

        snapshot_screens = None
        if (
            "screenshots" not in before_locked
            and (
                METADATA_LOCKED_COLUMN in updated_fields
                or LOCKED_FIELDS_COLUMN in updated_fields
            )
            and is_field_locked({**stored, **updated_fields}, "screenshots")
            and self._catalog_enabled()
        ):
            # Catalog images take precedence over the last thread-page copy.
            snapshot_screens = _catalog_gallery(
                {**stored, "links": database.get_game_links(coerced_id)}
            )

        try:
            if has_links_update:
                threads, manual_links = _manual_site_links(
                    cast(list[object], raw_links),
                    str(updated_fields.get("f95_url", stored.get("f95_url")) or ""),
                    str(updated_fields.get("lc_url", stored.get("lc_url")) or ""),
                )
                updated_fields.update(threads)
                links_to_save = [
                    *_existing_site_links(cast(list[object], raw_links)),
                    *manual_links,
                ]
            else:
                links_to_save = None
            # Source Undo carries the resolver baseline. Keep subsequent locks
            # intact, but allow ordinary edits to protected fields.
            applied_fields = update_game(
                coerced_id,
                updated_fields,
                user_links=links_to_save,
                allow_launch_commands=True,
                respect_locks=BASELINE_COLUMN in updated_fields,
                snapshot_screenshots=snapshot_screens,
            )
        except _SiteLinkError as exc:
            err_resp: dict[str, object] = {
                "success": False,
                "error": str(exc),
                "error_code": exc.code,
            }
            if exc.bookmark_candidate is not None:
                err_resp["bookmark_candidate"] = exc.bookmark_candidate
            return err_resp
        except PersonalBookmarkError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        except ManualDetailError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        except MetadataLockError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        except SeriesError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_series"}
        except LaunchCommandError as exc:
            return {
                "success": False,
                "error": str(exc),
                "error_code": "invalid_launch_command",
            }
        except sqlite3.IntegrityError as exc:
            return self._with_existing_game(
                self._integrity_error_response(exc),
                database.find_game_by_f95_url(
                    str(updated_fields.get("f95_url") or ""), exclude_id=coerced_id
                )
                or database.find_game_by_lc_url(
                    str(updated_fields.get("lc_url") or ""), exclude_id=coerced_id
                ),
            )
        except (sqlite3.Error, TypeError, ValueError, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("game.message.could_not_update_game"),
            }

        if "version" in applied_fields:
            database.rename_installed_release(
                coerced_id, stored.get("version"), applied_fields["version"]
            )

        if BASELINE_COLUMN not in updated_fields and (
            METADATA_LOCKED_COLUMN in applied_fields
            or LOCKED_FIELDS_COLUMN in applied_fields
        ):
            after_locked = effective_locked_fields({**stored, **applied_fields})
            if before_locked - after_locked:
                triggers_source_resolve = True

        if triggers_source_resolve:
            self.source_resolver.enqueue([coerced_id])

        response: dict[str, object] = {
            "success": True,
            "changed_game_ids": [coerced_id],
        }
        if (
            "finished_version" in applied_fields
            and updated_fields.get("finished_version") is None
        ):
            response["finished_version"] = applied_fields["finished_version"]
        if "cover_image_path" in applied_fields:
            response["cover_link_temporary"] = temporary_artwork_url(
                applied_fields["cover_image_path"]
            )
        self.cover_cache.wake()
        self._schedule_steam_sync()
        return response

    def get_series_names(self) -> dict[str, object]:
        """Every series in the library with its game count."""
        import sqlite3

        from core.database import get_series_names

        try:
            return {"success": True, "series": get_series_names()}
        except sqlite3.Error as exc:
            return {
                "success": False,
                "error": str(exc) or msg("library.message.could_not_read_series"),
            }

    def rename_series(
        self, old_name: object = None, new_name: object = None
    ) -> dict[str, object]:
        """Rename a series (joins another series with that name), or remove
        it when `new_name` is empty. `before` holds the old values for Undo."""
        import sqlite3

        from core.database import rename_series

        if not isinstance(old_name, str) or not isinstance(new_name, str):
            return {
                "success": False,
                "error": msg("internal.library.series_names_must_text"),
                "error_code": "invalid_series",
            }
        try:
            result = rename_series(old_name, new_name)
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_series"}
        except sqlite3.Error as exc:
            return {
                "success": False,
                "error": str(exc) or msg("library.message.could_not_rename_series"),
            }
        return {"success": True, **result}

    def set_games_series(
        self, game_ids: object = None, name: object = None, positions: object = None
    ) -> dict[str, object]:
        """Put the games in one series (`""`: none); positions stay unless
        `positions` ({game id: label}, used by Undo) gives one."""
        import sqlite3

        from core.database import set_games_series

        if not isinstance(game_ids, list) or not isinstance(name, str):
            return {
                "success": False,
                "error": msg("library.message.choose_games_and_series_name"),
                "error_code": "invalid_series",
            }
        ids: list[int] = []
        for raw in cast(list[object], game_ids):
            game_id = self._coerce_db_id(raw)
            if game_id is None:
                return {
                    "success": False,
                    "error": msg("common.message.game_not_found"),
                    "error_code": "game_not_found",
                }
            ids.append(game_id)
        orders: dict[int, object] = {}
        if positions is not None:
            if not isinstance(positions, Mapping):
                return {
                    "success": False,
                    "error": msg("internal.library.positions_must_object"),
                    "error_code": "invalid_series",
                }
            for raw_id, label in cast(Mapping[object, object], positions).items():
                game_id = self._coerce_db_id(raw_id)
                if game_id is None or not isinstance(label, str):
                    return {
                        "success": False,
                        "error": msg("internal.library.positions_must_text_by_game"),
                        "error_code": "invalid_series",
                    }
                orders[game_id] = label
        try:
            result = set_games_series(ids, name, orders)
        except SeriesError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_series"}
        except sqlite3.Error as exc:
            return {
                "success": False,
                "error": str(exc) or msg("library.message.could_not_set_series"),
            }
        return {
            "success": True,
            **result,
            "changed_game_ids": list(dict.fromkeys(ids)),
        }

    def get_executable_modified_time(
        self, exe_path: str
    ) -> ExecutableModifiedTimeResponse:
        from datetime import datetime

        normalized_path = str(exe_path or "").strip()
        if not normalized_path:
            return {
                "success": False,
                "modified_at": None,
                "error": msg("game.message.executable_path_required"),
            }

        try:
            stat_result = os.stat(normalized_path)
        except OSError as e:
            return {"success": False, "modified_at": None, "error": str(e)}

        try:
            modified_at = datetime.fromtimestamp(stat_result.st_mtime).isoformat()
        except (OSError, OverflowError, ValueError) as e:
            return {"success": False, "modified_at": None, "error": str(e)}

        return {"success": True, "modified_at": modified_at}

    def lookup_thread_details(
        self, url: str, allow_network_once: object = False
    ) -> dict[str, object]:
        """Read thread metadata for a new archive install through the paced scraper."""
        from core.f95zone import extract_thread_id, split_thread_title
        from core.network_policy import (
            explicit_network_scope,
            require_explicit_network_action,
            request_allowed,
        )

        normalized = normalize_thread_url(url)
        if not extract_thread_id(normalized):
            return {
                "success": False,
                "error": msg("add.message.valid_f95zone_thread_url_required"),
            }
        if blocked := require_explicit_network_action(
            action=msg("common.network_action.f95_thread_lookup"),
            site="f95",
            allow_network_once=allow_network_once,
        ):
            return blocked
        try:
            if allow_network_once is True:
                with explicit_network_scope(sites=("f95",)):
                    metadata = self.scraper.get_thread_metadata(normalized)
            else:
                metadata = self.scraper.get_thread_metadata(normalized)
            allowed, code, message = request_allowed(
                site="f95", allow_once=allow_network_once is True
            )
            if not allowed:
                return {"success": False, "error": message, "error_code": code}
            if not metadata.get("success"):
                return {
                    "success": False,
                    "error": metadata.get("error")
                    or msg("add.message.could_not_load_thread_details"),
                }
            title, version, creator = split_thread_title(
                str(metadata.get("title") or "")
            )
            # The scraper reports a missing version as "Unknown", and a title
            # can hold the same placeholder ("Game [Unknown] [Dev]"); that is
            # not a version and must not replace the version guessed from the
            # archive name in the install dialog.
            scraped_version = metadata.get("version")
            if not self._is_actionable_remote_version(version):
                version = (
                    str(scraped_version).strip()
                    if self._is_actionable_remote_version(scraped_version)
                    else ""
                )
            return {
                "success": True,
                "title": title,
                "version": version,
                "creator": creator,
                "engine": metadata.get("engine") or "",
                "cover_image": metadata.get("cover_image") or "",
                "tags": metadata.get("tags") or [],
            }
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("add.message.could_not_load_thread_details"),
            }

    def get_ownership_review(self) -> dict[str, object]:
        """Return remaining pre-upgrade pathless candidates for the one-time review."""
        try:
            result = database.get_ownership_review_candidates()
            return {"success": True, **result}
        except Exception as exc:
            return {
                "success": False,
                "dismissed": True,
                "candidates": [],
                "error": str(exc)
                or msg("library.message.could_not_load_ownership_review"),
            }

    def apply_ownership_review(self, game_ids: object = None) -> dict[str, object]:
        """Mark only checked legacy review candidates as Owned and close the review."""
        ids = [] if game_ids is None else self._coerce_id_list(game_ids)
        if ids is None:
            return {
                "success": False,
                "error": msg("internal.library.game_ids_must_list_of_numbers"),
                "error_code": "invalid_game_ids",
            }
        try:
            result = database.apply_ownership_review(ids)
            updated_ids = result["updated_ids"]
            return {
                "success": True,
                "updated": result["updated"],
                "changed_game_ids": updated_ids,
            }
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("library.message.could_not_apply_ownership_review"),
            }

    def dismiss_ownership_review(self) -> dict[str, object]:
        """Close the one-time legacy ownership review on this device without changing games."""
        try:
            database.dismiss_ownership_review()
            return {"success": True}
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("library.ownership.could_not_dismiss_ownership_review"),
            }
