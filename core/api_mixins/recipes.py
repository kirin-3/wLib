# SPDX-License-Identifier: GPL-3.0-or-later
"""Install recipes: list, import, export, delete, make, check and apply.

Checks and applies run on the game's mod job thread (core/api_mixins/mods.py),
so they share its busy rules and status: `get_recipe_apply_status()` answers
like `get_game_mod_status()`. See core/recipes.py and core/recipe_apply.py.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from typing import cast

from core.api_mixins.mods import ModsMixin, _options  # pyright: ignore[reportPrivateUsage]
from core.i18n import file_type
from core.messages import msg, msg_join


def _recipe_payload(recipe: object) -> dict[str, object]:
    from core.recipes import Recipe, recipe_to_json

    data = recipe_to_json(cast(Recipe, recipe))
    # Passwords stay in the file; the list shows whether a piece has one.
    for piece in cast(list[dict[str, object]], data["pieces"]):
        piece["has_password"] = bool(piece.pop("password", ""))
    return data


class RecipesMixin(ModsMixin):
    def list_recipes(self) -> dict[str, object]:
        """Stored install recipes, by name."""
        from core.recipes import list_recipes

        return {
            "success": True,
            "recipes": [_recipe_payload(r) for r in list_recipes()],
        }

    def browse_recipe_file(self, start_path: object = "") -> str:
        """A native file dialog for a `.wlib-recipe.json` file."""
        import sys

        file_types = (
            # pywebview refuses "*.wlib-recipe.json" because of the hyphen.
            file_type("common.file_type.wlib_recipes", "*.json"),
            file_type("common.file_type.all_files", "*.*"),
        )
        start = start_path if isinstance(start_path, str) else ""
        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=start, file_types=file_types
            )
        return self._browse_qt_dialog("file", directory=start, file_types=file_types)

    def import_recipe_file(
        self, path: object = "", replace: object = False
    ) -> dict[str, object]:
        """Check a `.wlib-recipe.json` file and store a copy.

        The same recipe ID answers error_code "recipe_exists" until the call
        is repeated with `replace`.
        """
        from core.recipes import RecipeError, RecipeExists, import_recipe_file

        if not isinstance(path, str) or not path.strip():
            return {"success": False, "error": msg("tools.message.choose_recipe_file")}
        try:
            recipe = import_recipe_file(
                os.path.expanduser(path.strip()), replace=replace is True
            )
        except RecipeExists as exc:
            return {
                "success": False,
                "error_code": "recipe_exists",
                "error": str(exc),
                "existing_name": exc.existing.name,
                "name": exc.recipe.name,
            }
        except RecipeError as exc:
            return {"success": False, "error_code": "invalid_recipe", "error": str(exc)}
        return {"success": True, "recipe": _recipe_payload(recipe)}

    def export_recipe_file(
        self, recipe_id: object = "", folder: object = ""
    ) -> dict[str, object]:
        """Write the recipe as `<name>.wlib-recipe.json` into a folder."""
        from core.recipes import export_file_name, get_recipe, recipe_to_json

        recipe = get_recipe(recipe_id) if isinstance(recipe_id, str) else None
        if recipe is None:
            return {
                "success": False,
                "error_code": "recipe_not_found",
                "error": msg("tools.message.recipe_not_found"),
            }
        if not isinstance(folder, str) or not folder.strip():
            return {"success": False, "error": msg("common.message.choose_folder")}
        target_dir = os.path.abspath(os.path.expanduser(folder.strip()))
        if not os.path.isdir(target_dir):
            return {"success": False, "error": msg("tools.message.folder_not_found")}
        name = export_file_name(recipe)
        stem = name.removesuffix(".wlib-recipe.json")
        path = os.path.join(target_dir, name)
        counter = 2
        while os.path.exists(path):
            path = os.path.join(target_dir, f"{stem} ({counter}).wlib-recipe.json")
            counter += 1
        import json

        try:
            with open(path, "x", encoding="utf-8") as handle:
                json.dump(recipe_to_json(recipe), handle, ensure_ascii=False, indent=2)
                _ = handle.write("\n")
        except OSError as exc:
            return {
                "success": False,
                "error": msg(
                    "tools.message.could_not_write_recipe", reason=exc.strerror or exc
                ),
            }
        return {"success": True, "path": path}

    def delete_recipe(self, recipe_id: object = "") -> dict[str, object]:
        """Delete the recipe file; the mods it added stay."""
        from core.recipes import delete_recipe

        if not isinstance(recipe_id, str) or not delete_recipe(recipe_id):
            return {
                "success": False,
                "error_code": "recipe_not_found",
                "error": msg("tools.message.recipe_not_found"),
            }
        return {"success": True}

    def make_recipe_from_mods(
        self, game_id: object = None, options: object = None, target_id: object = None
    ) -> dict[str, object]:
        """Make and store a recipe from mods of this game.

        options: {"mod_ids": [...], "name", "notes", "require_replaced": bool}.
        """
        from core.game_mods import ModError
        from core.recipe_apply import make_recipe
        from core.recipes import RecipeError, parse_recipe, recipe_to_json, save_recipe
        from core.sources.identity import game_identities

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        _coerced, root, row = found
        payload = _options(options)
        mod_ids = payload.get("mod_ids")
        name = payload.get("name")
        if not isinstance(mod_ids, list) or not all(
            isinstance(i, str) for i in cast(list[object], mod_ids)
        ):
            return {
                "success": False,
                "error": msg("tools.message.choose_mods_for_recipe"),
            }
        if not isinstance(name, str) or not name.strip():
            return {
                "success": False,
                "error": msg("tools.message.enter_name_for_recipe"),
            }
        notes = payload.get("notes")
        try:
            recipe = make_recipe(
                root,
                cast(list[str], mod_ids),
                name=name,
                notes=notes if isinstance(notes, str) else "",
                title=str(row.get("title") or ""),
                sources=[ref.key for ref in game_identities(row)],
                version=str(row.get("version") or ""),
                require_replaced=payload.get("require_replaced") is True,
            )
            # Check it with the reader's rules: list_recipes() silently leaves
            # out a stored file that parse_recipe() refuses.
            recipe = parse_recipe(recipe_to_json(recipe))
            _ = save_recipe(recipe)
        except (ModError, RecipeError, OSError) as exc:
            return {"success": False, "error": str(exc)}
        return {
            "success": True,
            "recipe": _recipe_payload(recipe),
            "unhashed": [
                piece["name"]
                for piece in cast(
                    list[dict[str, object]], recipe_to_json(recipe)["pieces"]
                )
                if "sha256" not in cast(dict[str, object], piece["file"])
            ],
        }

    def _recipe_search_dirs(self) -> list[str]:
        from core.database import get_setting
        from core.downloads import roots

        folders = [str(get_setting("downloads_folder") or "").strip()]
        folders += [str(path) for path in roots.known_roots()]
        return [folder for folder in folders if folder]

    def check_recipe(
        self, game_id: object = None, recipe_id: object = "", target_id: object = None
    ) -> dict[str, object]:
        """Check a recipe against the game; the result comes with the mod job status."""
        from core.recipes import check_recipe_files, get_recipe
        from core.sources.identity import game_identities

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        recipe = get_recipe(recipe_id) if isinstance(recipe_id, str) else None
        if recipe is None:
            return {
                "success": False,
                "error_code": "recipe_not_found",
                "error": msg("tools.message.recipe_not_found"),
            }
        identities = [ref.key for ref in game_identities(row)]
        version = str(row.get("version") or "")
        search_dirs = self._recipe_search_dirs()

        def work(
            _cancel: threading.Event, _progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            result = check_recipe_files(
                recipe,
                game_root=root,
                identities=identities,
                version=version,
                search_dirs=search_dirs,
            )
            return {"success": True, "recipe_id": recipe.id, **result}

        return self._start_mod_job(
            coerced_id, "recipe_check", work, needs_closed_game=False
        )

    def apply_recipe(
        self,
        game_id: object = None,
        recipe_id: object = "",
        choices: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        """Preview, apply or cancel a recipe on the game's mod job thread.

        choices: {"step": "preview", "files": [path per piece], "accept_warnings": bool}
        stages every piece and answers the preview; {"step": "apply",
        "launch": {"run_japanese_locale": bool, "launch_target": bool}} adds
        the staged pieces as mods, turned on; {"step": "cancel"} drops them.
        """
        from core.recipes import get_recipe

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        payload = _options(choices)
        step = payload.get("step")
        if step == "cancel":
            self._drop_recipe_staging(coerced_id, root)
            return {"success": True}
        recipe = get_recipe(recipe_id) if isinstance(recipe_id, str) else None
        if recipe is None:
            return {
                "success": False,
                "error_code": "recipe_not_found",
                "error": msg("tools.message.recipe_not_found"),
            }
        if step == "preview":
            return self._preview_recipe(coerced_id, root, row, recipe, payload)
        if step == "apply":
            return self._apply_recipe_now(
                coerced_id, root, row, recipe, payload, self._coerce_db_id(target_id)
            )
        return {"success": False, "error": msg("internal.recipes.unknown_recipe_step")}

    def get_recipe_apply_status(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """The game's mod job (recipe check, preview or apply) and its last result."""
        return self.get_game_mod_status(game_id, target_id=target_id)

    def _drop_recipe_staging(self, game_id: int, root: str = "") -> None:
        from core.recipe_apply import discard_pieces

        with self._status_lock:
            entry = self._recipe_staged.get(game_id)
            if root and entry and entry[1] != root:
                return
            entry = self._recipe_staged.pop(game_id, None)
        if entry is not None:
            discard_pieces(entry[1], entry[2])

    def _preview_recipe(
        self,
        game_id: int,
        root: str,
        row: Mapping[str, object],
        recipe: object,
        payload: Mapping[str, object],
    ) -> dict[str, object]:
        from core.recipe_apply import recipe_preview, stage_recipe
        from core.recipes import Recipe, check_recipe_files
        from core.sources.identity import game_identities

        typed = cast(Recipe, recipe)
        files = payload.get("files")
        if not isinstance(files, list) or not all(
            isinstance(f, str) and f for f in cast(list[object], files)
        ):
            return {
                "success": False,
                "error": msg("tools.message.choose_file_for_every_piece"),
            }
        chosen = cast(list[str], files)
        accept = payload.get("accept_warnings") is True
        identities = [ref.key for ref in game_identities(row)]
        version = str(row.get("version") or "")
        self._drop_recipe_staging(game_id)

        def work(
            cancel: threading.Event, progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            checked = check_recipe_files(
                typed,
                game_root=root,
                identities=identities,
                version=version,
                search_dirs=[],
            )
            if checked["blocked"]:
                return {
                    "success": False,
                    "error_code": "recipe_blocked",
                    "error": msg(
                        "tools.message.files_recipe_needs_missing_or_different"
                    ),
                    "requires": checked["requires"],
                }
            if checked["warnings"] and not accept:
                return {
                    "success": False,
                    "error_code": "recipe_warnings",
                    "error": msg_join(cast(list[str], checked["warnings"])),
                }
            staged = stage_recipe(root, typed, chosen, cancel=cancel, progress=progress)
            with self._status_lock:
                self._recipe_staged[game_id] = (typed.id, root, staged)
            return {
                "success": True,
                "recipe_id": typed.id,
                **recipe_preview(root, typed, staged),
            }

        return self._start_mod_job(game_id, "recipe_stage", work)

    def _apply_recipe_now(
        self,
        game_id: int,
        root: str,
        row: Mapping[str, object],
        recipe: object,
        payload: Mapping[str, object],
        version_id: int | None,
    ) -> dict[str, object]:
        """`version_id` is the installed version the recipe is for; None is the default."""
        from core import database
        from core.recipe_apply import apply_staged_recipe
        from core.recipes import Recipe

        typed = cast(Recipe, recipe)
        with self._status_lock:
            entry = self._recipe_staged.get(game_id)
        if entry is None or entry[0] != typed.id or entry[1] != root:
            return {
                "success": False,
                "error": msg("tools.message.recipe_preview_not_valid_any_more"),
            }
        staged = entry[2]
        launch = payload.get("launch")
        ticked = _options(launch)
        made_for = str(row.get("version") or "").strip()

        def work(
            _cancel: threading.Event, _progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            with self._status_lock:
                _ = self._recipe_staged.pop(game_id, None)
            added = apply_staged_recipe(
                root,
                game_id,
                typed,
                staged,
                made_for=made_for,
                added_at=database.local_now_iso(),
            )
            fields: dict[str, object] = {}
            if (
                ticked.get("run_japanese_locale") is True
                and typed.launch.run_japanese_locale is not None
            ):
                fields["run_japanese_locale"] = (
                    1 if typed.launch.run_japanese_locale else 0
                )
            if ticked.get("launch_target") is True and typed.launch.launch_target:
                target = os.path.join(root, *typed.launch.launch_target.split("/"))
                if os.path.isfile(target):
                    fields["exe_path"] = target
            saved = sorted(fields)
            if version_id is not None and "exe_path" in fields:
                # The game goes on starting its default version.
                _ = database.update_game_launch_target(
                    version_id, {"exe_path": fields.pop("exe_path")}
                )
            if fields:
                _ = database.update_game(game_id, fields)
            if saved:
                self._notify_card_copies_ready()
            return {"success": True, "mod_ids": added, "launch_saved": saved}

        return self._start_mod_job(game_id, "recipe_apply", work)
