# SPDX-License-Identifier: GPL-3.0-or-later
"""The user's own screenshot files of a game, and their order with the own links.

Files live in ``<data dir>/attachments/<game id>/screenshots/`` as
``<32 hex>.<ext>``, with an optional small copy ``<32 hex>.thumb.webp``. They
are device-local: never exported, synced or changed by a metadata refresh.

What exists is decided by the files on disk. The links keep their own synced
order in ``games.user_screenshots``. The device-local column
``games.user_screenshot_files`` holds only the places of the files between
those links, so a sync that changes the links never has to repair it and a
file can never bring back a removed link. ``merge_own_items`` joins the three.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import os
import re
import sqlite3
import threading
from collections.abc import Callable, Collection, Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, cast

from core import database
from core.game_attachments import SCREENSHOTS_FOLDER, attachments_dir
from core.game_covers import (
    COVER_NAME_RE,
    MAX_COVER_SIZE,
    child_file,
    open_image_source,
    store_image,
)
from core.manual_details import (
    MAX_USER_SCREENSHOTS,
    decode_user_screenshots,
    is_valid_web_url,
)
from core.messages import msg

_log = logging.getLogger(__name__)

USER_SCREENSHOT_FILES_COLUMN = database.USER_SCREENSHOT_FILES_COLUMN
# One limit for the own files and links of a game together.
MAX_OWN_SCREENSHOTS = MAX_USER_SCREENSHOTS
THUMB_MAX_WIDTH = 640
FILE_ITEM_PREFIX = "file:"
USER_SCREENSHOT_ADDRESS = "http://127.0.0.1:8183/user-screenshots/"

LIMIT_MESSAGE = msg("game.message.game_can_have_at_most", limit=MAX_OWN_SCREENSHOTS)
TOO_LARGE_MESSAGE = msg("game.screenshots.image_is_larger_than_20")
BAD_FOLDER_MESSAGE = msg("game.message.wlib_cannot_use_screenshots_folder")

_THUMB_NAME_RE = re.compile(r"[0-9a-f]{32}\.thumb\.webp\Z")
_GAME_ID_RE = re.compile(r"[1-9][0-9]{0,17}\Z")


class OwnScreenshotError(ValueError):
    """A refused change, with a code for the page."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


class Place(NamedTuple):
    """An added file behind ``after`` own links."""

    name: str
    after: int


class OwnItem(NamedTuple):
    """One own screenshot: a file by its name, or a link by its URL."""

    is_file: bool
    value: str

    @property
    def item_id(self) -> str:
        return f"{FILE_ITEM_PREFIX}{self.value}" if self.is_file else self.value


@dataclass
class AddResult:
    added: list[str] = field(default_factory=list)
    # {"name", "reason", "code"}; the code "limit" marks images that did not fit.
    refused: list[dict[str, str]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Pure list logic


def decode_places(raw: object) -> list[Place]:
    """The saved places; a broken value or entry is left out, never an error."""
    if raw is None or raw == "" or raw == "[]":
        return []
    items: object = raw
    if isinstance(raw, str):
        try:
            items = cast(object, json.loads(raw))
        except ValueError:
            return []
    if not isinstance(items, list):
        return []
    places: list[Place] = []
    seen: set[str] = set()
    for item in cast(list[object], items):
        if not isinstance(item, dict):
            continue
        entry = cast(dict[object, object], item)
        name, after = entry.get("name"), entry.get("after")
        if (
            not isinstance(name, str)
            or name in seen
            or not COVER_NAME_RE.fullmatch(name)
        ):
            continue
        seen.add(name)
        places.append(
            Place(name, after if type(after) is int and after > 0 else 0)  # not bool
        )
    return places


def encode_places(places: Iterable[Place]) -> str:
    return json.dumps([{"name": place.name, "after": place.after} for place in places])


def merge_own_items(
    links: Sequence[str], places: Sequence[Place], files: Sequence[str]
) -> list[OwnItem]:
    """The one own list from the links, the saved places and the files on disk.

    ``files`` is oldest first. A place without a file is skipped, a file
    without a place goes to the end, and a place behind more links than there
    are goes behind the last one."""
    present = set(files)
    behind: dict[int, list[str]] = {}
    placed: set[str] = set()
    for place in places:
        if place.name in present and place.name not in placed:
            placed.add(place.name)
            behind.setdefault(min(place.after, len(links)), []).append(place.name)
    items = [OwnItem(True, name) for name in behind.get(0, ())]
    for index, link in enumerate(links, start=1):
        items.append(OwnItem(False, link))
        items.extend(OwnItem(True, name) for name in behind.get(index, ()))
    items.extend(OwnItem(True, name) for name in files if name not in placed)
    return items


def split_own_items(items: Iterable[OwnItem]) -> tuple[list[str], list[Place]]:
    """The links and the file places that ``merge_own_items`` turns into ``items``."""
    links: list[str] = []
    places: list[Place] = []
    for item in items:
        if item.is_file:
            places.append(Place(item.value, len(links)))
        else:
            links.append(item.value)
    return links, places


def reorder_visible(
    items: Sequence[OwnItem], hidden: Collection[str], order: Sequence[str]
) -> list[OwnItem] | None:
    """``items`` with the visible ones in ``order``; hidden ones keep their slots.

    None when ``order`` does not name every visible item exactly once."""
    visible = {item.item_id: item for item in items if item.item_id not in hidden}
    if len(order) != len(visible) or set(order) != visible.keys():
        return None
    following = iter(order)
    return [
        item if item.item_id in hidden else visible[next(following)] for item in items
    ]


# ---------------------------------------------------------------------------
# Files

# Adds, moves and removals run one at a time, so two pastes cannot pass the
# limit together.
_lock = threading.RLock()


def screenshots_folder(game_id: int) -> Path:
    return Path(attachments_dir(game_id), SCREENSHOTS_FOLDER)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _own_folder(game_id: int) -> Path | None:
    """The resolved folder when it exists and is not itself a link, else None."""
    folder = screenshots_folder(game_id)
    if _is_link(folder) or not folder.is_dir():
        return None
    return folder.resolve()


def list_files(game_id: int) -> list[str]:
    """The names of the added files on disk, oldest first."""
    folder = _own_folder(game_id)
    if folder is None:
        return []
    found: list[tuple[int, str]] = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in names:
        if not COVER_NAME_RE.fullmatch(name):
            continue
        entry = child_file(folder, name)
        if entry is not None:
            found.append((entry[1].st_mtime_ns, name))
    return [name for _, name in sorted(found)]


def file_path(game_id: int, name: object) -> Path | None:
    """An added file or its small copy that stays in the game's own folder."""
    if not isinstance(name, str) or not (
        COVER_NAME_RE.fullmatch(name) or _THUMB_NAME_RE.fullmatch(name)
    ):
        return None
    folder = _own_folder(game_id)
    entry = child_file(folder, name) if folder is not None else None
    return None if entry is None else entry[0]


def served_file(address: str) -> Path | None:
    """The file of a ``<game id>/<name>`` address, both parts checked strictly."""
    game_id, separator, name = address.partition("/")
    if not separator or not _GAME_ID_RE.fullmatch(game_id):
        return None
    return file_path(int(game_id), name)


def _thumb_name(name: str) -> str:
    return f"{name.partition('.')[0]}.thumb.webp"


def file_addresses(game_id: int, name: str) -> dict[str, str]:
    """The addresses the strip (``thumb``) and the lightbox (``full``) load."""
    base = f"{USER_SCREENSHOT_ADDRESS}{game_id}/"
    thumb = _thumb_name(name)
    return {
        "thumb": base + (thumb if file_path(game_id, thumb) is not None else name),
        "full": base + name,
    }


def make_thumb(source: Path) -> bool:
    """Make the small still copy of an added image; False when it needs none or
    Qt cannot read it (the strip then loads the image itself)."""
    from core.cover_cards import encode_webp, write_atomic

    try:
        from PyQt6.QtCore import QSize
        from PyQt6.QtGui import QImageIOHandler, QImageReader

        reader = QImageReader(str(source))
        # Turn a photo upright, as the browser does for the full image.
        reader.setAutoTransform(True)
        size = reader.size()
        turned = bool(
            reader.transformation()
            & QImageIOHandler.Transformation.TransformationRotate90
        )
        width = size.height() if turned else size.width()
        if not size.isValid() or width <= THUMB_MAX_WIDTH:
            return False
        height = size.width() if turned else size.height()
        scaled_height = max(1, round(height * THUMB_MAX_WIDTH / width))
        # The size before the turn, so a large image is not kept at full size.
        reader.setScaledSize(
            QSize(scaled_height, THUMB_MAX_WIDTH)
            if turned
            else QSize(THUMB_MAX_WIDTH, scaled_height)
        )
        image = reader.read()
        if image.isNull():
            return False
        write_atomic(source.with_name(_thumb_name(source.name)), encode_webp(image))
        return True
    except Exception as exc:
        _log.info("No small copy of an added screenshot: %s", exc)
        return False


def _delete_files(game_id: int, name: str) -> None:
    """Delete an added file (or the link that stands in its place) and its copy."""
    folder = _own_folder(game_id)
    if folder is None or not COVER_NAME_RE.fullmatch(name):
        return
    (folder / name).unlink(missing_ok=True)
    try:
        (folder / _thumb_name(name)).unlink(missing_ok=True)
    except OSError as exc:
        _log.info("Could not delete the small copy of a screenshot: %s", exc)


# ---------------------------------------------------------------------------
# The own list of a game


def own_items(game_id: int, links_raw: object, places_raw: object) -> list[OwnItem]:
    return merge_own_items(
        decode_user_screenshots(links_raw),
        decode_places(places_raw),
        list_files(game_id),
    )


def _change_items(
    game_id: int, change: Callable[[list[OwnItem]], list[OwnItem]]
) -> None:
    """Rewrite the own list in one transaction, so an edit of the links made
    meanwhile (the Info field, a sync) is never written back."""

    def rewrite(links_raw: str, places_raw: str) -> tuple[str, str]:
        links = decode_user_screenshots(links_raw)
        items = merge_own_items(links, decode_places(places_raw), list_files(game_id))
        new_links, places = split_own_items(change(items))
        return (
            links_raw
            if new_links == links
            else json.dumps(new_links, ensure_ascii=False),
            encode_places(places),
        )

    if not database.change_own_screenshots(game_id, rewrite):
        raise OwnScreenshotError("game_not_found", msg("common.message.game_not_found"))


def _count_own(game_id: int) -> int:
    stored = database.get_own_screenshots(game_id)
    if stored is None:
        raise OwnScreenshotError("game_not_found", msg("common.message.game_not_found"))
    return len(decode_user_screenshots(stored[0])) + len(list_files(game_id))


def add_images(game_id: int, sources: Iterable[tuple[str, str | bytes]]) -> AddResult:
    """Copy images (a shown name, and a path or the bytes) to the end of the list.

    Each image stands alone: a refused one is named with the reason and the
    others are still added."""
    result = AddResult()
    with _lock:
        total = _count_own(game_id)
        folder = screenshots_folder(game_id)
        for label, source in sources:
            if total >= MAX_OWN_SCREENSHOTS:
                result.refused.append(
                    {"name": label, "reason": LIMIT_MESSAGE, "code": "limit"}
                )
                continue
            try:
                name = _add_image(game_id, folder, source)
            except OwnScreenshotError:
                raise
            except (OSError, ValueError, sqlite3.Error) as exc:
                reason = (
                    (exc.strerror or str(exc)) if isinstance(exc, OSError) else str(exc)
                )
                result.refused.append(
                    {
                        "name": label,
                        "reason": reason or msg("game.message.image_could_not_saved"),
                        "code": "failed",
                    }
                )
                continue
            total += 1
            result.added.append(f"{FILE_ITEM_PREFIX}{name}")
    return result


def _add_image(game_id: int, folder: Path, source: str | bytes) -> str:
    if _is_link(folder):
        raise ValueError(BAD_FOLDER_MESSAGE)
    with (
        io.BytesIO(source)
        if isinstance(source, bytes)
        else closing(open_image_source(source))
    ) as stream:
        name = store_image(stream, folder)
    try:
        # The new file has no place yet, so it goes to the end of the list.
        _change_items(
            game_id,
            lambda items: [
                *(item for item in items if item != OwnItem(True, name)),
                OwnItem(True, name),
            ],
        )
    except Exception:
        _delete_files(game_id, name)
        raise
    _ = make_thumb(folder / name)
    return name


def decode_pasted_image(data: object) -> bytes:
    """The bytes of a base64 image from the page, size checked before decoding."""
    if not isinstance(data, str) or not data:
        raise ValueError(msg("game.message.there_no_image_to_add"))
    if len(data) > (MAX_COVER_SIZE + 2) // 3 * 4:
        raise ValueError(TOO_LARGE_MESSAGE)
    try:
        decoded = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(msg("game.message.pasted_image_could_not_read")) from exc
    if len(decoded) > MAX_COVER_SIZE:
        raise ValueError(TOO_LARGE_MESSAGE)
    return decoded


def arrange(game_id: int, order: Sequence[str], hidden: Collection[str]) -> None:
    """Put the visible own items in ``order``; ``hidden`` ones keep their slots."""

    def change(items: list[OwnItem]) -> list[OwnItem]:
        arranged = reorder_visible(items, hidden, order)
        if arranged is None:
            raise OwnScreenshotError(
                "screenshots_changed",
                msg("game.message.screenshots_changed_in_meantime"),
            )
        return arranged

    with _lock:
        _change_items(game_id, change)


def remove(game_id: int, item_id: str) -> int:
    """Remove one own file or link; returns the place it had in the own list."""
    position = -1

    def change(items: list[OwnItem]) -> list[OwnItem]:
        nonlocal position
        for index, item in enumerate(items):
            if item.item_id == item_id:
                position = index
                return [*items[:index], *items[index + 1 :]]
        raise OwnScreenshotError(
            "screenshot_not_found", msg("game.message.screenshot_no_longer_there")
        )

    with _lock:
        if item_id.startswith(FILE_ITEM_PREFIX):
            name = item_id.removeprefix(FILE_ITEM_PREFIX)
            if name not in list_files(game_id):
                raise OwnScreenshotError(
                    "screenshot_not_found",
                    msg("game.message.screenshot_no_longer_there"),
                )
            stored = database.get_own_screenshots(game_id)
            if stored is None:
                raise OwnScreenshotError(
                    "game_not_found", msg("common.message.game_not_found")
                )
            # The file goes first: a failed delete then changes nothing.
            position = [item.item_id for item in own_items(game_id, *stored)].index(
                item_id
            )
            _delete_files(game_id, name)
            _change_items(game_id, lambda items: items)
        else:
            _change_items(game_id, change)
    return position


def restore_link(game_id: int, url: str, position: int) -> None:
    """Undo of a removed link: put this one link back at its old place.

    The total limit does not apply, because the link was there before."""
    if not is_valid_web_url(url):
        raise OwnScreenshotError(
            "invalid_user_screenshots",
            msg("game.details.screenshot_links_must_be_http"),
        )

    def change(items: list[OwnItem]) -> list[OwnItem]:
        links = [item.value for item in items if not item.is_file]
        if url in links:
            return items
        if len(links) >= MAX_USER_SCREENSHOTS:
            raise OwnScreenshotError(
                "invalid_user_screenshots",
                msg(
                    "game.details.enter_at_most_screenshot_links",
                    max=MAX_USER_SCREENSHOTS,
                ),
            )
        index = min(max(position, 0), len(items))
        return [*items[:index], OwnItem(False, url), *items[index:]]

    with _lock:
        _change_items(game_id, change)


def links_exceed_limit(game_id: int, old_links: int, new_links: int) -> bool:
    """Whether an edit adds links beyond the limit of files and links together.

    An edit that does not add links always passes, so a game that a sync
    brought above the limit stays editable."""
    return new_links > old_links and (
        new_links + len(list_files(game_id)) > MAX_OWN_SCREENSHOTS
    )
