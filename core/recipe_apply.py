# SPDX-License-Identifier: GPL-3.0-or-later
"""Apply an install recipe to a game: stage, preview, add the mods, undo on failure.

Runs on the game's mod job thread (core/api_mixins/recipes.py). Each piece
is staged with the mod staging code and its password; the recipe's `root`
replaces `detect_mod_root()`. Applying adds the pieces as mods at the end of
the list, in recipe order, and turns them on in one mod change. Any failure
removes the mods this apply added, so the game is as before (Decision 11).
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from core.game_mods import (
    ModError,
    RecipeRef,
    add_staged_mod,
    build_preview,
    change_mods,
    discard_staged,
    join_rel,
    preview_payload,
    read_state,
    remove_mod,
    staging_dir,
    to_os,
)
from core.messages import msg
from core.recipes import (
    Recipe,
    clean_relative_path,
    find_case_insensitive,
    picked_file_problem,
)

Progress = Callable[[int, int], None]


@dataclass
class StagedPiece:
    index: int
    staged_id: str
    mod_root: str
    target: str
    # The picked file's name, size and SHA-256; a picked folder has no size
    # or hash (game-mods spec, "Mods record their source file").
    source: str = ""
    source_size: int = 0
    source_sha256: str = ""


def _wrapper(staging: str) -> str:
    """The one top folder of an extracted archive, or "" (archive install's rule)."""
    try:
        entries = [entry for entry in os.listdir(staging) if not entry.startswith(".")]
    except OSError:
        return ""
    if len(entries) == 1 and os.path.isdir(os.path.join(staging, entries[0])):
        return entries[0]
    return ""


def resolve_piece_root(staging: str, root: str) -> str | None:
    """The staged folder for the piece's `root`, as a staging-relative path."""
    wrapper = _wrapper(staging)
    if not root:
        return wrapper
    for base in ("", wrapper) if wrapper else ("",):
        rel = f"{base}/{root}" if base else root
        found = find_case_insensitive(staging, rel)
        if found is not None and os.path.isdir(found) and not os.path.islink(found):
            return os.path.relpath(found, staging).replace(os.sep, "/")
    return None


def discard_pieces(root: str, staged: Sequence[StagedPiece]) -> None:
    for piece in staged:
        discard_staged(root, piece.staged_id)


def stage_recipe(
    root: str,
    recipe: Recipe,
    files: Sequence[str],
    *,
    cancel: threading.Event | None = None,
    progress: Progress | None = None,
) -> list[StagedPiece]:
    """Stage every piece from the chosen files; on failure nothing stays staged."""
    from core.game_mods_staging import hash_file, stage_archive, stage_folder

    if len(files) != len(recipe.pieces):
        raise ModError(msg("tools.message.choose_file_for_every_piece"))
    staged: list[StagedPiece] = []
    try:
        for index, (piece, path) in enumerate(zip(recipe.pieces, files, strict=True)):
            path = os.path.abspath(os.path.expanduser(path))
            source_size = 0
            source_sha256 = ""
            if os.path.isdir(path):
                staged_id = stage_folder(root, path, cancel=cancel, bytes_cb=progress)
            else:
                # One read gives the size and hash the mod records and the
                # check against the recipe's values.
                source_size, source_sha256 = hash_file(
                    path, cancel=cancel, bytes_cb=progress
                )
                problem = picked_file_problem(
                    piece, path, size=source_size, sha256=source_sha256
                )
                if problem:
                    raise ModError(
                        msg("common.named_reason", name=piece.name, reason=problem)
                    )
                staged_id = stage_archive(
                    root,
                    path,
                    password=piece.password,
                    cancel=cancel,
                    bytes_cb=progress,
                )
            mod_root = resolve_piece_root(staging_dir(root, staged_id), piece.root)
            if mod_root is None:
                discard_staged(root, staged_id)
                raise ModError(
                    msg(
                        "tools.message.folder_not_in_path",
                        name=piece.name,
                        folder=piece.root,
                        path=os.path.basename(path),
                    )
                )
            staged.append(
                StagedPiece(
                    index,
                    staged_id,
                    mod_root,
                    clean_relative_path(
                        piece.target, msg("internal.recipe_apply.the_target")
                    ),
                    source=os.path.basename(path.rstrip("/\\")),
                    source_size=source_size,
                    source_sha256=source_sha256,
                )
            )
    except BaseException:
        discard_pieces(root, staged)
        raise
    return staged


def recipe_preview(
    root: str, recipe: Recipe, staged: Sequence[StagedPiece]
) -> dict[str, object]:
    """One preview row per piece and the recipe's launch options."""
    state = read_state(root)
    rows: list[dict[str, object]] = []
    for item in staged:
        piece = recipe.pieces[item.index]
        preview = build_preview(root, item.staged_id, item.mod_root, item.target, state)
        rows.append(
            {
                "name": piece.name,
                "file_name": piece.file.name,
                **preview_payload(preview),
            }
        )
    launch: list[dict[str, object]] = []
    if recipe.launch.run_japanese_locale is not None:
        launch.append(
            {"key": "run_japanese_locale", "value": recipe.launch.run_japanese_locale}
        )
    if recipe.launch.launch_target:
        exists = os.path.isfile(to_os(root, recipe.launch.launch_target))
        launch.append(
            {
                "key": "launch_target",
                "value": recipe.launch.launch_target,
                "exists": exists,
            }
        )
    return {"pieces": rows, "launch": launch}


def apply_staged_recipe(
    root: str,
    game_id: int,
    recipe: Recipe,
    staged: Sequence[StagedPiece],
    *,
    made_for: str,
    added_at: str,
) -> list[str]:
    """Add every piece as a mod, in order, and turn them all on.

    A failure removes the mods this apply added and every leftover staging,
    so the game folder and mod list are as before. Returns the new mod IDs.
    """
    added: list[str] = []
    try:
        for item in staged:
            piece = recipe.pieces[item.index]
            mod = add_staged_mod(
                root,
                game_id,
                item.staged_id,
                mod_root=item.mod_root,
                target=item.target,
                name=piece.name,
                made_for=made_for,
                source=item.source or piece.file.name,
                added_at=added_at,
                enable=False,
                source_size=item.source_size,
                source_sha256=item.source_sha256,
                recipe=RecipeRef(recipe.id, recipe.name),
            )
            added.append(mod.id)
        state = read_state(root)
        mods = [
            replace(mod, enabled=True) if mod.id in added else replace(mod)
            for mod in state.mods
        ]
        _ = change_mods(root, game_id, mods)
    except BaseException:
        for mod_id in reversed(added):
            try:
                _ = remove_mod(root, game_id, mod_id)
            except (ModError, OSError):
                pass
        discard_pieces(root, [item for item in staged if item.staged_id not in added])
        raise
    return added


def make_recipe(
    root: str,
    mod_ids: Sequence[str],
    *,
    name: str,
    notes: str,
    title: str,
    sources: Sequence[str],
    version: str,
    require_replaced: bool,
) -> Recipe:
    """A recipe from mods of this game, one piece per mod, in list order.

    Each piece names the mod's source file, size and SHA-256 (a mod added
    before wLib recorded hashes has none) and the archive folder the mod
    used as its root. With `require_replaced`, every game file
    the mods replace is required, with its SHA-256 from `originals/` (while
    the mod is on) or the game folder.
    """
    from core.game_mods import mod_paths, originals_rel
    from core.recipes import (
        MAX_NAME,
        MAX_PIECES,
        MAX_VERSION,
        RecipeFile,
        RecipeGame,
        RecipePiece,
        RequiredFile,
        file_sha256,
        new_recipe_id,
    )

    state = read_state(root)
    wanted = set(mod_ids)
    chosen = [mod for mod in state.mods if mod.id in wanted]
    if not chosen:
        raise ModError(msg("tools.message.choose_mods_for_recipe"))
    if len(chosen) > MAX_PIECES:
        raise ModError(
            msg("tools.recipes.recipe_holds_at_most_mods", max_pieces=MAX_PIECES)
        )
    pieces: list[RecipePiece] = []
    for mod in chosen:
        source_root, target = mod.source_root, mod.target
        if not source_root and mod.files:
            top = mod.files[0].split("/", 1)[0]
            if all(rel.startswith(f"{top}/") for rel in mod.files):
                # An empty recipe root strips a wrapper. Name the folder
                # explicitly and keep it in the target to preserve placement.
                source_root = top
                target = join_rel(target, top)
        pieces.append(
            RecipePiece(
                name=mod.name,
                file=RecipeFile(
                    mod.source or f"{mod.name}.zip",
                    mod.source_size if mod.source_sha256 else None,
                    mod.source_sha256,
                ),
                root=source_root,
                target=target,
            )
        )
    requires: list[RequiredFile] = []
    if require_replaced:
        seen: set[str] = set()
        for mod in chosen:
            for _rel, game_path in mod_paths(mod):
                key = game_path.casefold()
                if key in seen:
                    continue
                seen.add(key)
                original = state.originals.get(key)
                kept = (
                    to_os(root, f"{originals_rel()}/{original}") if original else None
                )
                current = (
                    find_case_insensitive(root, game_path)
                    if state.deployed.get(key) is None
                    else None
                )
                if kept is not None and os.path.isfile(kept):
                    source = kept
                elif current is not None and os.path.isfile(current):
                    source = current
                else:
                    continue
                requires.append(RequiredFile(game_path, file_sha256(source)))
    # Game details come from the library, not the dialog: clip the title to
    # the format limit and leave out a version longer than one allows, so
    # long library data does not block the recipe.
    clean_version = version.strip()
    if len(clean_version) > MAX_VERSION:
        clean_version = ""
    return Recipe(
        id=new_recipe_id(),
        name=name.strip(),
        notes=notes.strip(),
        game=RecipeGame(
            title=title.strip()[:MAX_NAME].rstrip(),
            sources=[source.lower() for source in sources],
            versions=[clean_version] if clean_version else [],
        ),
        requires=requires[:200],
        pieces=pieces,
    )
