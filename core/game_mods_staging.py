# SPDX-License-Identifier: GPL-3.0-or-later
"""Read a mod into `.wlib-mods/staging/<id>/` before the preview.

Kept apart from core/game_mods.py because it uses the archive-install
extractor, and core/archive_install.py uses core/game_mods.py for updates.
"""

from __future__ import annotations

import hashlib
import os
import threading
from collections.abc import Callable

from core.archive_install import (
    InstallCancelled,
    check_symlinks_inside_staging,
    copy_tree_parallel,
    ensure_free_space,
    extract_archive,
    is_within_real,
    real_path,
    tree_bytes,
)
from core.game_mods import (
    CANCELLED,
    ModError,
    discard_staged,
    new_mod_id,
    staging_dir,
)
from core.messages import msg


def hash_file(
    path: str,
    *,
    cancel: threading.Event | None = None,
    bytes_cb: Callable[[int, int], None] | None = None,
) -> tuple[int, str]:
    """The size and SHA-256 of a mod file (recipes match files by them)."""
    digest = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            if cancel is not None and cancel.is_set():
                raise ModError(CANCELLED)
            digest.update(chunk)
            done += len(chunk)
            if bytes_cb is not None:
                bytes_cb(done, total)
    return done, digest.hexdigest()


def stage_archive(
    root: str,
    archive_path: str,
    *,
    password: str = "",
    cancel: threading.Event | None = None,
    bytes_cb: Callable[[int, int], None] | None = None,
) -> str:
    """Extract a mod archive into `.wlib-mods/staging/<id>/`. Returns the id.

    Uses the archive-install extractor: no paths outside the folder, no
    links that point out, no special files, a free space check and the
    archive password. On any failure the staging folder is deleted.
    """
    staged_id = new_mod_id()
    staging = staging_dir(root, staged_id)
    os.makedirs(staging)
    try:
        extract_archive(
            archive_path,
            staging,
            library_folder=root,
            password=password,
            cancel=cancel,
            bytes_cb=bytes_cb,
        )
    except InstallCancelled as exc:
        discard_staged(root, staged_id)
        raise ModError(CANCELLED) from exc
    except BaseException:
        discard_staged(root, staged_id)
        raise
    return staged_id


def stage_folder(
    root: str,
    folder: str,
    *,
    cancel: threading.Event | None = None,
    bytes_cb: Callable[[int, int], None] | None = None,
) -> str:
    """Copy a mod folder into `.wlib-mods/staging/<id>/`. The source is not changed."""
    folder = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        raise ModError(msg("tools.message.mod_folder_not_found"))
    if is_within_real(real_path(folder), real_path(root)) or is_within_real(
        real_path(root), real_path(folder)
    ):
        raise ModError(msg("tools.message.choose_mod_folder_outside_game_folder"))
    total = tree_bytes(folder)
    ensure_free_space(root, total)
    staged_id = new_mod_id()
    staging = staging_dir(root, staged_id)
    os.makedirs(staging)
    done = [0]

    def on_bytes(count: int) -> None:
        done[0] += count
        if bytes_cb is not None:
            bytes_cb(min(done[0], total), total)

    try:
        _ = copy_tree_parallel(folder, staging, 1, cancel, on_bytes)
        if cancel is not None and cancel.is_set():
            raise InstallCancelled()
        check_symlinks_inside_staging(staging)
    except InstallCancelled as exc:
        discard_staged(root, staged_id)
        raise ModError(CANCELLED) from exc
    except BaseException:
        discard_staged(root, staged_id)
        raise
    return staged_id
