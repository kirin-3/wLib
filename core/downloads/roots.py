# SPDX-License-Identifier: GPL-3.0-or-later
"""In-app download roots (default staging folder and user-chosen folders).

Both settings keys (`in_app_download_folder` and `download_roots`) are
device-local: never exported or synced, and intentionally absent from
`GENERAL_SETTINGS_KEYS` and `PATH_SETTINGS_KEYS`.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from collections.abc import Iterable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from core.host_platform import get_data_subdir
from core.messages import msg

# Device-local settings keys: never exported or synced.
FOLDER_SETTING = "in_app_download_folder"
ROOTS_SETTING = "download_roots"
SUBFOLDER = "wLib downloads"  # i18n-ignore: name of a folder
MSG_ROOT_MISSING = msg("downloads.message.download_folder_not_available")

_roots_lock = threading.Lock()

if TYPE_CHECKING:
    DEFAULT_ROOT: Path


def default_root() -> Path:
    """Default in-app download root (`<data dir>/downloads`). Creates nothing."""
    return Path(get_data_subdir("downloads"))


def __getattr__(name: str) -> object:
    if name == "DEFAULT_ROOT":
        return default_root()
    raise AttributeError(
        msg(
            "internal.roots.module_has_no_attribute",
            module=repr(__name__),
            name=repr(name),
        )
    )


def root_identity(path: Path | str) -> str:
    """Normalized real-path key for deduplicating and comparing download roots."""
    return os.path.normcase(
        os.path.realpath(os.path.abspath(os.path.expanduser(str(path))))
    )


def _is_within_identity(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:
        return False


def _read_setting(key: str) -> str:
    from core import database

    try:
        return (database.get_setting(key) or "").strip()
    except (OSError, sqlite3.Error):
        return ""


def _write_roots(paths: list[Path]) -> None:
    from core import database

    encoded = json.dumps([str(p) for p in paths])
    try:
        database.update_setting(ROOTS_SETTING, encoded)
    except (OSError, sqlite3.Error):
        pass


def configured_folder() -> str:
    """The user's configured parent folder setting, or "" for the default root."""
    return _read_setting(FOLDER_SETTING)


def root_for_folder(folder: str) -> Path:
    """The wLib-owned subfolder inside a user-chosen download folder."""
    return Path(os.path.join(folder, SUBFOLDER))


def current_root() -> Path:
    """Where new in-app downloads go. Never creates any folder."""
    folder = configured_folder()
    if not folder:
        return default_root()
    return root_for_folder(folder)


def is_default_root(root: Path | str) -> bool:
    return root_identity(root) == root_identity(default_root())


def is_available(root: Path | str) -> bool:
    """True when `root` can be read/written now. The default root is always available."""
    if is_default_root(root):
        return True
    try:
        return Path(root).is_dir()
    except OSError:
        return False


def remembered_roots() -> list[Path]:
    """Remembered non-default download roots from the device-local setting."""
    raw = _read_setting(ROOTS_SETTING)
    if not raw:
        return []
    try:
        parsed = cast(object, json.loads(raw))
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    seen: set[str] = set()
    result: list[Path] = []
    for item in cast(list[object], parsed):
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text or not os.path.isabs(text):
            continue
        ident = root_identity(text)
        if ident in seen:
            continue
        seen.add(ident)
        result.append(Path(text))
    return result


def known_roots() -> list[Path]:
    """Default root, current root, and all remembered roots (unique by real path)."""
    seen: set[str] = set()
    result: list[Path] = []
    for candidate in (default_root(), current_root(), *remembered_roots()):
        ident = root_identity(candidate)
        if ident in seen:
            continue
        seen.add(ident)
        result.append(candidate)
    return result


def is_known_root(path: Path | str) -> bool:
    """Whether `path` itself is one of the known download roots."""
    target = root_identity(path)
    return any(root_identity(root) == target for root in known_roots())


def remember(root: Path | str) -> None:
    """Add `root` to the device-local remembered roots list (idempotent)."""
    path = Path(os.path.abspath(os.path.expanduser(str(root))))
    if is_default_root(path):
        return
    with _roots_lock:
        existing = remembered_roots()
        target = root_identity(path)
        if any(root_identity(item) == target for item in existing):
            return
        existing.append(path)
        _write_roots(existing)


def remembered_list_with(root: Path | str) -> str:
    """JSON-encoded remembered roots list including `root`, for atomic settings save."""
    path = Path(os.path.abspath(os.path.expanduser(str(root))))
    existing = remembered_roots()
    if not is_default_root(path):
        target = root_identity(path)
        if not any(root_identity(item) == target for item in existing):
            existing.append(path)
    return json.dumps([str(p) for p in existing])


def forget_unused(in_use: Iterable[Path | str]) -> list[Path]:
    """Forget remembered roots that hold no jobs, keeping default, current and missing roots."""
    default_id = root_identity(default_root())
    current_id = root_identity(current_root())
    used_ids = {root_identity(p) for p in in_use}
    forgotten: list[Path] = []
    with _roots_lock:
        kept: list[Path] = []
        for root in remembered_roots():
            ident = root_identity(root)
            if (
                ident == default_id
                or ident == current_id
                or ident in used_ids
                or not is_available(root)
            ):
                kept.append(root)
            else:
                forgotten.append(root)
        if forgotten:
            _write_roots(kept)
    return forgotten


def forget(root: Path | str) -> bool:
    """Remove `root` from the remembered roots list. Returns True if removed."""
    target = root_identity(root)
    with _roots_lock:
        existing = remembered_roots()
        kept = [item for item in existing if root_identity(item) != target]
        if len(kept) == len(existing):
            return False
        _write_roots(kept)
        return True


def torrent_area(root: Path | str) -> Path:
    """The `torrents/` subfolder inside a download root. Never creates any folder."""
    return Path(os.path.join(str(root), "torrents"))


def is_inside_known_area(
    path: Path | str, kind: Literal["staging", "torrent"] = "staging"
) -> bool:
    """Whether `path` lies strictly inside any known root's staging or torrent area."""
    if not str(path or "").strip():
        return False
    try:
        real = root_identity(path)
    except OSError:
        return False
    for root in known_roots():
        base = torrent_area(root) if kind == "torrent" else root
        try:
            base_real = root_identity(base)
        except OSError:
            continue
        if real != base_real and _is_within_identity(real, base_real):
            return True
    return False


def job_root(source: Mapping[str, object]) -> Path:
    """The download root recorded on a queue job, or the default root for legacy jobs."""
    raw = source.get("staging_root")
    if isinstance(raw, str) and raw.strip():
        return Path(raw.strip())
    return default_root()


def available_storage_roots(data_dir: str) -> list[str]:
    """Every available download root for Storage usage/cleanup, starting with `<data_dir>/downloads`.

    Missing custom roots are skipped; `<data_dir>/downloads` is always included
    so callers using a test-supplied `data_dir` scan it even when `WLIB_DATA_DIR`
    points elsewhere.
    """
    candidates: list[str] = [os.path.join(data_dir, "downloads")]
    for root in known_roots():
        if is_default_root(root):
            continue
        if is_available(root):
            candidates.append(str(root))
    seen: set[str] = set()
    result: list[str] = []
    for path in candidates:
        ident = root_identity(path)
        if ident in seen:
            continue
        seen.add(ident)
        result.append(path)
    return result


def validate_folder_for_save(
    raw: object, library_folders: Iterable[str]
) -> tuple[str, Path | None, str]:
    """Validate a new `in_app_download_folder` value without touching disk.

    Returns `(clean_folder, target_root_or_none, error_message)`.
    An empty value returns `("", None, "")`.
    """
    if raw is None:
        return "", None, ""
    if not isinstance(raw, str):
        return "", None, msg("internal.roots.in_app_download_folder_must_string")
    text = raw.strip()
    if not text:
        return "", None, ""
    if not os.path.isabs(text):
        return "", None, msg("downloads.message.in_app_download_folder_must_absolute")
    if not os.path.isdir(text):
        return "", None, msg("downloads.message.in_app_download_folder_must_existing")
    chosen_id = root_identity(text)
    for lib in library_folders:
        lib_clean = str(lib or "").strip()
        if not lib_clean:
            continue
        lib_id = root_identity(lib_clean)
        if chosen_id == lib_id or _is_within_identity(chosen_id, lib_id):
            return (
                "",
                None,
                msg(
                    "downloads.message.in_app_download_folder_cannot_inside",
                    folder=lib_clean,
                ),
            )
    return text, root_for_folder(text), ""


def prepare_folder_for_save(root: Path) -> str:
    """Create `<chosen>/wLib downloads` and check write access with a probe file.

    Returns an error message on failure, or "" on success.
    """
    existed = root.is_dir()
    try:
        root.mkdir(exist_ok=True)
    except OSError as exc:
        return msg(
            "downloads.message.cannot_create_download_folder",
            reason=exc.strerror or exc,
        )
    if not root.is_dir():
        return msg(
            "downloads.message.cannot_create_because_file_with_name",
            name=SUBFOLDER,
        )
    probe = root / f".wlib-write-test-{uuid.uuid4().hex}"
    try:
        fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            _ = os.write(fd, b"wlib")
        finally:
            os.close(fd)
        probe.unlink(missing_ok=True)
    except OSError as exc:
        with suppress(OSError):
            probe.unlink(missing_ok=True)
        if not existed:
            with suppress(OSError):
                root.rmdir()
        return msg(
            "downloads.message.cannot_write_to_download_folder",
            reason=exc.strerror or exc,
        )
    return ""
