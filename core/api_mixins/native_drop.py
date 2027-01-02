# SPDX-License-Identifier: GPL-3.0-or-later
"""Bridge methods for files dropped on the window (see `core/native_drop.py`).

The page sends only a token from a `wlib-native-drop` event and the target it
wants; it never sends a path. Each token works once. One image is staged and
written only on confirmed game creation or the user's choice in the open game,
as its cover or as a screenshot. Several images dropped on an open game are
copied to its screenshots at once.
"""

from __future__ import annotations

import os
from typing import NamedTuple

from core import database
from core import native_drop as drop
from core.api_mixins.library import LibraryMixin
from core.messages import msg


def _failure(error_code: str, error: str) -> dict[str, object]:
    return {"success": False, "error": error, "error_code": error_code}


class _DroppedImage(NamedTuple):
    game_id: int
    name: str
    data: bytes


class NativeDropMixin(LibraryMixin):
    def use_native_drop(
        self, token: object = "", target: object = "", game_id: object = None
    ) -> dict[str, object]:
        """Use a drop for one target: the path it may open, or a staged image.

        `target` is `library`, `add_game`, `import_folder`, `install_archive`
        or `cover` (an open game, with `game_id`). Several images on `cover`
        answer `kind: "screenshots"` with the new gallery. The token is spent
        even when the drop does not fit the target, so a refused drop cannot
        be replayed.
        """
        paths = drop.drops.take(token)
        if paths is None:
            return _failure("drop_expired", drop.EXPIRED_MESSAGE)
        target_name = target if isinstance(target, str) else ""
        cover_game: int | None = None
        if target_name == "cover":
            cover_game = self._coerce_db_id(game_id)
            if cover_game is None or database.get_game(cover_game) is None:
                return _failure("game_not_found", msg("common.message.game_not_found"))
        plan = drop.check_target(drop.plan_drop(paths, target_name), target_name)
        if not plan.ok:
            return _failure(plan.error_code, plan.error)
        if plan.kind != drop.KIND_IMAGE:
            return {
                "success": True,
                "kind": plan.kind,
                "path": plan.path,
                "name": os.path.basename(plan.path),
            }
        if plan.paths and cover_game is not None:
            images = [(os.path.basename(path), path) for path in plan.paths]
            result = self._change_own_screenshots(
                cover_game, lambda gid: self._add_own_screenshots(gid, images)
            )
            return {**result, "kind": "screenshots"}
        return drop.stage_cover(plan.path, cover_game)

    def choose_draft_cover(self) -> dict[str, object]:
        """Picker equivalent of staging an Add game cover."""
        try:
            selected = self._pick_cover_path()
        except Exception as exc:
            return _failure("drop_picker_failed", str(exc))
        if not selected:
            return {"success": True, "cancelled": True}
        return drop.stage_cover(selected, None)

    def stage_draft_cover(self, path: object = "") -> dict[str, object]:
        """Stage the image whose path was typed as the cover of an Add game draft."""
        source = os.path.expanduser(path.strip()) if isinstance(path, str) else ""
        if not os.path.isabs(source):
            return _failure("drop_bad_image", msg("game.message.cover_link_not_valid"))
        return drop.stage_cover(source, None)

    def discard_native_drop(self, token: object = "") -> dict[str, object]:
        """Forget a drop that the page will not use."""
        drop.drops.discard(token)
        return {"success": True}

    def apply_dropped_cover(
        self, stage_id: object = "", game_id: object = None
    ) -> dict[str, object]:
        """Write a staged image as the cover of the game it was dropped on."""
        taken = self._take_dropped_image(stage_id, game_id)
        if isinstance(taken, dict):
            return taken
        return self._save_game_cover(taken.game_id, taken.data)

    def add_dropped_screenshot(
        self, stage_id: object = "", game_id: object = None
    ) -> dict[str, object]:
        """Add a staged image to the screenshots of the game it was dropped on."""
        taken = self._take_dropped_image(stage_id, game_id)
        if isinstance(taken, dict):
            return taken
        return self._change_own_screenshots(
            taken.game_id,
            lambda gid: self._add_own_screenshots(gid, [(taken.name, taken.data)]),
        )

    def _take_dropped_image(
        self, stage_id: object, game_id: object
    ) -> _DroppedImage | dict[str, object]:
        """The unchanged bytes of a staged image, once, or the refusal."""
        cover = drop.staged_covers.take(stage_id)
        if cover is None:
            return _failure("drop_expired", drop.EXPIRED_MESSAGE)
        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None or database.get_game(coerced_id) is None:
            return _failure("game_not_found", msg("common.message.game_not_found"))
        if cover.game_id != coerced_id:
            return _failure("drop_wrong_target", drop.EDITOR_CHANGED_MESSAGE)
        data = drop.checked_cover_bytes(cover)
        if data is None:
            return _failure("drop_changed", drop.IMAGE_CHANGED_MESSAGE)
        return _DroppedImage(coerced_id, os.path.basename(cover.path), data)

    def discard_dropped_cover(self, stage_id: object = "") -> dict[str, object]:
        drop.staged_covers.discard(stage_id)
        return {"success": True}
