# SPDX-License-Identifier: GPL-3.0-or-later
"""PyWebView bridge methods for game artwork (customize-game-artwork-and-tags).

- The gallery choice of one game: automatic, one source, or several sources
  joined in order. Undo puts the previous choice back while nothing changed it.
- The cover picker: each source's cover and the store artwork that can be a
  cover, with source, role, size and content class. A choice is saved with
  `set_game_field_choice("cover_image_path", ...)`; a local cover file stays
  in front until the user removes it. Local data only: nothing is requested
  until an image is shown, and store images load through
  127.0.0.1:8183/artwork/.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from typing import cast

from core import database, lewdcorner
from core.api_mixins.library import LibraryMixin
from core.artwork import (
    CONTENT_ALL_AGES,
    COVER_ART_ROLES,
    content_filter,
    reference_content,
    store_host_provider,
)
from core.catalog_format import GALLERY_HOSTS, gallery_url_allowed
from core.gallery_choice import (
    GalleryChoiceError,
    encode_gallery_choice,
    parse_gallery_choice,
)
from core.messages import msg
from core.metadata_locks import effective_locked_fields
from core.metadata_preferences import field_choices
from core.source_choices import FORUM_PROVIDERS
from core.sources.game_sources import sources_for_games_detailed
from core.sources.registry import get_provider

_UNDO_LIMIT = 20

ROLE_LABELS: dict[str, str] = {
    "cover": msg("game.cover.role.cover"),
    "header": msg("game.cover.role.header"),
    "main_capsule": msg("game.cover.role.main_capsule"),
    "small_capsule": msg("game.cover.role.small_capsule"),
    "hero_capsule": msg("game.cover.role.hero_capsule"),
    "library_capsule": msg("game.cover.role.library_capsule"),
    "library_capsule_2x": msg("game.cover.role.library_capsule_large"),
    "library_hero": msg("game.cover.role.library_hero"),
}


class ArtworkMixin(LibraryMixin):
    # ------------------------------------------------------------------
    # Gallery choice
    # ------------------------------------------------------------------

    def set_game_gallery_choice(
        self, game_id: object, choice: object
    ) -> dict[str, object]:
        """Save which sources make a game's gallery; returns the new gallery.

        A locked gallery keeps its saved images: the choice applies after
        unlock. Returns an Undo token.
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        try:
            parsed = parse_gallery_choice(choice)
        except GalleryChoiceError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        written = database.change_gallery_choice(gid, encode_gallery_choice(parsed))
        if written is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        before, after = written
        token = ""
        if after != before:
            token = secrets.token_urlsafe(18)
            with self._field_order_undo_lock:
                self._gallery_choice_undo[token] = (gid, before, after)
                while len(self._gallery_choice_undo) > _UNDO_LIMIT:
                    _ = self._gallery_choice_undo.popitem(last=False)
        result = self.get_game_screenshots(gid)
        result.update(
            changed=after != before,
            undo_token=token,
            changed_game_ids=[gid] if after != before else [],
        )
        return result

    def undo_game_gallery_choice(self, token: object) -> dict[str, object]:
        """Put back the gallery choice a change replaced, if nothing changed it since."""
        if not isinstance(token, str) or not token:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_undo_token"),
            }
        with self._field_order_undo_lock:
            entry = self._gallery_choice_undo.pop(token, None)
        if entry is None:
            return {
                "success": False,
                "error": msg("common.message.change_can_no_longer_undone"),
                "error_code": "undo_expired",
            }
        gid, before, after = entry
        written = database.change_gallery_choice(gid, before or "{}", expected=after)
        if written is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        if written[0] != after:
            return {
                "success": False,
                "error": msg("game.message.gallery_choice_changed_again_since"),
                "error_code": "changed_since",
            }
        result = self.get_game_screenshots(gid)
        result.update(changed=True, changed_game_ids=[gid])
        return result

    # ------------------------------------------------------------------
    # Cover picker
    # ------------------------------------------------------------------

    def _display_url(self, url: str, content: str) -> str:
        """The address the picker loads for one candidate image."""
        from core.game_covers import LC_IMAGE_ADDRESS

        store = store_host_provider(url)
        if store:
            return self.artwork_keys.address(url, store, content)
        if lewdcorner.hosts_url(url):
            if not lewdcorner.fetchable_image_url(url):
                return ""
            return f"{LC_IMAGE_ADDRESS}{self.lc_image_keys.add(url)}"
        return url

    def get_game_cover_candidates(self, game_id: object) -> dict[str, object]:
        """Every cover the game can follow, with its source, role, size and
        content class (read-only, local data only).

        Candidates this device's content switches hide are left out and
        counted. The local cover file, when there is one, is reported apart:
        it stays in front of any remote choice until removed.
        """
        from core.game_lookup import catalog_listing_observations, store_gallery
        from core.source_choices import sites_off
        from core.sources.service import effective_source_state

        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = database.get_game(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        game["links"] = database.get_game_links(gid)
        detail = sources_for_games_detailed([game]).get(gid)
        active = detail.sources if detail is not None else []
        values, _evidence = effective_source_state(game, active)
        off = set(sites_off())
        filters = content_filter()
        choice = field_choices(game).get("cover_image_path", "")
        current = str(game.get("cover_image_path") or "").strip()
        candidates: list[dict[str, object]] = []
        hidden = 0
        seen: set[str] = set()

        def add(
            site: str,
            external_id: str,
            role: str,
            url: str,
            content: str,
            size: tuple[object, object] = (None, None),
        ) -> None:
            nonlocal hidden
            if not url or url in seen or site in off:
                return
            if site in GALLERY_HOSTS and not gallery_url_allowed(site, url):
                return
            seen.add(url)
            if not filters.allows(content):
                hidden += 1
                return
            if site in FORUM_PROVIDERS:
                value = site
            elif role == "cover":
                value = f"{site}:{external_id}"
            else:
                value = f"{site}:{external_id}@{role}"
            display_url = self._display_url(url, content)
            if not display_url:
                return
            provider = get_provider(site)
            entry: dict[str, object] = {
                "choice": value,
                "site": site,
                "external_id": external_id,
                "display_name": provider.display_name if provider else site,
                "role": role,
                "role_label": ROLE_LABELS.get(role, role),
                "content": content,
                "url": display_url,
                "current": url == current,
                "chosen": value == choice,
            }
            width, height = size
            if (
                isinstance(width, int)
                and isinstance(height, int)
                and width > 0 < height
            ):
                entry["width"], entry["height"] = width, height
            candidates.append(entry)

        observed = catalog_listing_observations(
            [("vndb", ref.external_id) for ref in active if ref.site == "vndb"]
        )
        vndb_covers: dict[str, Mapping[str, object]] = {}
        for (site, external_id), facts in observed.items():
            cover = facts.get("cover")
            if site == "vndb" and isinstance(cover, Mapping):
                vndb_covers[external_id] = cast(Mapping[str, object], cover)
        for ref in active:
            site_values = cast(Mapping[str, object], values.get(ref.site, {}))
            cover = site_values.get("cover_image_path")
            url = cover.strip() if isinstance(cover, str) else ""
            content = ""
            size: tuple[object, object] = (None, None)
            if ref.site == "vndb":
                # The catalog's image flags; a cover it does not class is unclassified.
                facts = vndb_covers.get(ref.external_id, {})
                content = reference_content("vndb", facts)
                size = (facts.get("width"), facts.get("height"))
            elif ref.site == "steam":
                content = CONTENT_ALL_AGES
            add(ref.site, ref.external_id, "cover", url, content, size)
            if ref.site == "steam":
                art = store_gallery("steam", [ref.external_id], COVER_ART_ROLES)
                for items in art.values():
                    for item in items:
                        add(
                            "steam",
                            ref.external_id,
                            str(item.get("role") or ""),
                            item["url"],
                            CONTENT_ALL_AGES,
                        )
        local_name = str(game.get("cover_local") or "")
        self._add_local_cover_url(game)
        local_url = str(game.get("cover_local_url") or "")
        return {
            "success": True,
            "candidates": candidates,
            "hidden_count": hidden,
            "choice": choice,
            "current": current,
            "locked": "cover_image_path" in effective_locked_fields(game),
            # Device-local: never part of a backup or sync.
            "local_cover": bool(local_url),
            "local_cover_url": local_url,
            # The game names a local file that is gone: the remote cover shows.
            "local_cover_missing": bool(local_name) and not local_url,
        }


__all__ = ["ArtworkMixin"]
