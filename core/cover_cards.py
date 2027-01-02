# SPDX-License-Identifier: GPL-3.0-or-later
"""Small copies of covers, for dense views.

Animated covers get a still and an animated copy. Static covers that are wider
than a copy get only a still one. Copies live in ``covers/cards/`` as
``<source-stem>.still.webp`` and ``<source-stem>.anim.webp``. They are
device-local and derived: existence on disk is the only state, and the still
copy is written last so its presence means the copies are ready."""

from __future__ import annotations

import logging
import mmap
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, NamedTuple
from collections.abc import Callable, Iterator, Sequence

from core import database
from core.game_covers import cache_covers_dir, child_file, child_in_folder, covers_dir
from core.image_validation import MAX_COVER_SIZE, avif_size, png_orientation
from core.messages import msg
from core.webp_anim import MAX_LOOP_COUNT, mux_animated_webp

if TYPE_CHECKING:
    from PyQt6.QtGui import QImage, QImageReader

CARD_MAX_WIDTH = 640
MAX_FRAMES = 300
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
# The largest copy that wLib takes from its page.
MAX_PAGE_COPY_BYTES = 2 * 1024 * 1024
WEBP_QUALITY = 80
DEFAULT_DELAY_MS = 100
NOTIFY_INTERVAL_SECONDS = 5.0
# How often a paused page copy looks whether the game has ended.
GAME_CHECK_SECONDS = 5.0
STALE_TEMP_SECONDS = 3600
CARD_NAME_RE = re.compile(r"[0-9a-f]{32}\.(still|anim)\.webp\Z")
_SOURCE_RE = re.compile(r"[0-9a-f]{32}\.(jpg|png|webp|gif|avif)\Z")
# The formats that Qt reads on every system, and the one that only the page reads.
_QT_EXTENSIONS = frozenset({".jpg", ".png", ".gif", ".webp"})
_PAGE_EXTENSIONS = frozenset({".avif"})
_ANIMATED_EXTENSIONS = frozenset({".gif", ".webp", ".avif"})


def cards_dir() -> Path:
    return covers_dir() / "cards"


class CoverFolders(NamedTuple):
    """The resolved covers, cover cache and card-copy folders."""

    covers: Path
    cache: Path
    cards: Path


def resolve_cover_folders() -> CoverFolders:
    """Resolve the three cover folders once, for a pass over many games."""
    return CoverFolders(
        covers_dir().resolve(), cache_covers_dir().resolve(), cards_dir().resolve()
    )


def card_path(name: object, *, folder: Path | None = None) -> Path | None:
    """A card copy file path; ``folder`` is the resolved cards folder, if known."""
    if not isinstance(name, str) or not CARD_NAME_RE.fullmatch(name):
        return None
    return child_in_folder(folder or cards_dir().resolve(), name)


def card_file(name: object, *, folder: Path | None = None) -> Path | None:
    """A card copy path when the copy exists as a regular file."""
    if not isinstance(name, str) or not CARD_NAME_RE.fullmatch(name):
        return None
    found = child_file(folder or cards_dir().resolve(), name)
    return None if found is None else found[0]


def card_paths(
    source_name: object, *, folder: Path | None = None
) -> tuple[Path, Path] | None:
    """(still, animated) copy paths for a cover file name, or None if invalid."""
    if not isinstance(source_name, str) or not _SOURCE_RE.fullmatch(source_name):
        return None
    stem = source_name.split(".", 1)[0]
    folder = folder or cards_dir().resolve()
    still = card_path(f"{stem}.still.webp", folder=folder)
    anim = card_path(f"{stem}.anim.webp", folder=folder)
    if still is None or anim is None:
        return None
    return still, anim


def copy_size(width: int, height: int) -> tuple[int, int]:
    """The size of the copies of a cover: never wider than a card, never larger."""
    target = min(CARD_MAX_WIDTH, width)
    return target, max(1, round(height * target / width))


_animated_cache: dict[tuple[str, int, int], bool] = {}
_animated_lock = threading.Lock()


def _gif_animated(handle: BinaryIO) -> bool:
    """Whether a GIF has a second frame; walks the block structure in memory."""
    try:
        mm = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        return False
    with mm, memoryview(mm) as data:
        end = len(data)
        if end < 13 or data[0] != 0x47 or data[1] != 0x49 or data[2] != 0x46:
            return False
        pos = 13
        if data[10] & 0x80:
            pos += 3 << ((data[10] & 0x07) + 1)
        frames = 0
        while pos < end:
            kind = data[pos]
            pos += 1
            if kind == 0x2C:  # image descriptor
                frames += 1
                if frames > 1:
                    return True
                if pos + 9 > end:
                    return False
                packed = data[pos + 8]
                pos += 9
                if packed & 0x80:
                    pos += 3 << ((packed & 0x07) + 1)
                pos += 1  # LZW minimum code size
                while pos < end:
                    size = data[pos]
                    pos += 1
                    if size == 0:
                        break
                    pos += size
                else:
                    return False
            elif kind == 0x21:  # extension
                pos += 1
                while pos < end:
                    size = data[pos]
                    pos += 1
                    if size == 0:
                        break
                    pos += size
                else:
                    return False
            else:
                return False
        return False


def _is_animated_uncached(path: Path) -> bool:
    suffix = path.suffix.lower()
    if suffix not in _ANIMATED_EXTENSIONS:
        return False
    with path.open("rb") as handle:
        if suffix == ".gif":
            return _gif_animated(handle)
        head = handle.read(64)
    if suffix == ".webp":
        # The extended header (VP8X) carries an animation flag.
        return (
            head[:4] == b"RIFF"
            and head[8:16] == b"WEBPVP8X"
            and len(head) > 20
            and bool(head[20] & 0x02)
        )
    if suffix == ".avif":
        # An image sequence lists the `avis` brand in its `ftyp` box.
        if head[4:8] != b"ftyp":
            return False
        size = int.from_bytes(head[:4], "big")
        return b"avis" in head[8 : min(size, len(head))]
    return False


def is_animated(path: Path, info: os.stat_result | None = None) -> bool:
    """Whether a cover file is animated (GIF, WebP or AVIF); False when unreadable.

    ``info`` is the file's stat when the caller already has it."""
    if info is None:
        try:
            info = path.stat()
        except OSError:
            return False
    key = (str(path), info.st_mtime_ns, info.st_size)
    with _animated_lock:
        known = _animated_cache.get(key)
    if known is not None:
        return known
    try:
        result = _is_animated_uncached(path)
    except OSError:
        return False
    with _animated_lock:
        if len(_animated_cache) > 4096:
            _animated_cache.clear()
        _animated_cache[key] = result
    return result


def webp_writer_available() -> bool:
    try:
        from PyQt6.QtGui import QImageWriter

        return b"webp" in {
            fmt.data().lower() for fmt in QImageWriter.supportedImageFormats()
        }
    except Exception:
        return False


def encode_webp(image: QImage) -> bytes:
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
    from PyQt6.QtGui import QImageWriter

    data = QByteArray()
    buf = QBuffer(data)
    _ = buf.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QImageWriter(buf, b"webp")
    writer.setQuality(WEBP_QUALITY)
    if not writer.write(image):
        raise ValueError(
            writer.errorString() or msg("internal.cover_cards.webp_encode_failed")
        )
    buf.close()
    return data.data()


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".card-", delete=False
        ) as out:
            temp = out.name
            _ = out.write(data)
        os.replace(temp, path)
        temp = None
    finally:
        if temp is not None:
            Path(temp).unlink(missing_ok=True)


def _frame_delay(reader: QImageReader) -> int:
    delay = reader.nextImageDelay()
    return DEFAULT_DELAY_MS if delay <= 10 else delay


def _orientation(source: Path) -> int:
    """The EXIF orientation that Qt does not apply by itself (PNG)."""
    if source.suffix.lower() != ".png":
        return 1
    with source.open("rb") as handle:
        return png_orientation(handle)


def _shown_size(reader: QImageReader, orientation: int) -> tuple[int, int] | None:
    """The size of a static cover as it is shown, from its header only."""
    from PyQt6.QtGui import QImageIOHandler

    size = reader.size()
    if size.width() <= 0 or size.height() <= 0:
        return None
    quarter = QImageIOHandler.Transformation.TransformationRotate90
    if orientation >= 5 or reader.transformation() & quarter:
        return size.height(), size.width()
    return size.width(), size.height()


def _oriented(image: QImage, orientation: int) -> QImage:
    """Turn an image the way its EXIF orientation asks for."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QTransform

    if orientation in (2, 5, 7):
        image = image.flipped(Qt.Orientation.Horizontal)
    elif orientation == 4:
        image = image.flipped(Qt.Orientation.Vertical)
    angle = {3: 180, 5: 270, 6: 90, 7: 90, 8: 270}.get(orientation, 0)
    return image.transformed(QTransform().rotate(angle)) if angle else image


def _static_copy(reader: QImageReader, source: Path) -> bytes | None:
    """The still copy of a static cover; None when the cover is small enough."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColorSpace, QImage

    # A photo can carry a rotation. The page applies it to the original.
    reader.setAutoTransform(True)
    orientation = _orientation(source)
    size = _shown_size(reader, orientation)
    if size is not None and size[0] <= CARD_MAX_WIDTH:
        return None
    image = _oriented(reader.read(), orientation)
    if image.isNull():
        raise ValueError(reader.errorString())
    if image.width() <= CARD_MAX_WIDTH:
        return None
    if image.format() == QImage.Format.Format_CMYK8888:
        # WebP has no CMYK, so the colors move to sRGB here.
        rgb = QImage.Format.Format_RGB32
        image = (
            image.convertedToColorSpace(
                QColorSpace(QColorSpace.NamedColorSpace.SRgb), rgb
            )
            if image.colorSpace().isValid()
            else image.convertToFormat(rgb)
        )
    width, height = copy_size(image.width(), image.height())
    return encode_webp(
        image.scaled(
            width,
            height,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    )


_size_cache: dict[str, tuple[int, int] | None] = {}


def _cover_size(source: Path) -> tuple[int, int] | None:
    """The size of a static cover as it is shown, from its header only.

    The answer is kept: a cover file never changes, a new cover has a new name."""
    if source.name in _size_cache:
        return _size_cache[source.name]
    try:
        if source.suffix.lower() == ".avif":
            with source.open("rb") as handle:
                size = avif_size(handle)
        else:
            from PyQt6.QtGui import QImageReader

            size = _shown_size(QImageReader(str(source)), _orientation(source))
    except OSError:
        return None
    if len(_size_cache) > 8192:
        _size_cache.clear()
    _size_cache[source.name] = size
    return size


def _is_wide(source: Path) -> bool:
    """Whether a static cover is wider than a copy."""
    size = _cover_size(source)
    return size is not None and size[0] > CARD_MAX_WIDTH


def _check_page_copy(data: bytes, cover: tuple[int, int] | None) -> None:
    """ValueError unless ``data`` is a still WebP of the size that a copy has."""
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
    from PyQt6.QtGui import QImageReader

    valid = (
        cover is not None
        and len(data) <= MAX_PAGE_COPY_BYTES
        and data[:4] == b"RIFF"
        and data[8:12] == b"WEBP"
        and not (data[12:16] == b"VP8X" and data[20:21] and data[20] & 0x02)
    )
    if valid and cover is not None:
        content = QByteArray(data)
        buffer = QBuffer(content)
        _ = buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer, b"webp")
        width, height = copy_size(*cover)
        size = reader.size()
        valid = (
            reader.imageCount() == 1
            and size.width() == width
            and abs(size.height() - height) <= 1
            and not reader.read().isNull()
        )
        buffer.close()
    if not valid:
        raise ValueError(msg("internal.cover_cards.invalid_copy"))


def _store_still(source: Path, still_path: Path, data: bytes) -> bool:
    """Write a still copy; False when its cover was replaced or deleted meanwhile."""
    write_atomic(still_path, data)
    if source.exists():
        return True
    still_path.unlink(missing_ok=True)
    return False


def make_card_copies(source_path: str | Path) -> tuple[bool, bool]:
    """Make the card copies of one cover; returns (still_made, animated_made).

    Small static covers, unreadable files and formats that Qt cannot read make
    nothing and never raise."""
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
    from PyQt6.QtGui import QImageReader

    source = Path(source_path)
    paths = card_paths(source.name)
    if paths is None or source.suffix.lower() not in _QT_EXTENSIONS:
        return False, False
    still_path, anim_path = paths
    try:
        # From memory: Windows refuses to delete a cover that Qt holds open.
        content = QBuffer()
        content.setData(QByteArray(source.read_bytes()))
        _ = content.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(content)
        reader.setAutoTransform(False)
        if not reader.canRead():
            return False, False
        count = reader.imageCount()
        if count <= 1:
            copy = _static_copy(reader, source)
            return copy is not None and _store_still(source, still_path, copy), False
        first = reader.read()
        if first.isNull():
            return False, False
        target_w, target_h = copy_size(first.width(), first.height())
        size = QSize(target_w, target_h)

        def shrink(image: QImage) -> QImage:
            if image.size() == size:
                return image
            return image.scaled(
                size,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

        still = encode_webp(shrink(first))
        animated: bytes | None = None
        if count <= MAX_FRAMES:
            delays = [_frame_delay(reader)]
            frames = [still]
            total = len(still)
            try:
                for _ in range(count - 1):
                    image = reader.read()
                    if image.isNull():
                        raise ValueError(
                            msg("internal.cover_cards.frame_could_not_read")
                        )
                    delays.append(_frame_delay(reader))
                    frames.append(encode_webp(shrink(image)))
                    total += len(frames[-1])
                    if total > MAX_OUTPUT_BYTES:
                        raise ValueError(
                            msg("internal.cover_cards.animation_too_large")
                        )
                repeats = reader.loopCount()
                # Qt counts repeats after the first play. WebP counts total plays.
                loop_count = 0 if repeats < 0 else min(repeats + 1, MAX_LOOP_COUNT)
                animated = mux_animated_webp(
                    frames, delays, target_w, target_h, loop_count
                )
                if len(animated) > MAX_OUTPUT_BYTES:
                    animated = None
            except Exception as exc:
                logging.getLogger(__name__).info(
                    "No animated card copy for %s: %s", source.name, exc
                )
                animated = None
        if animated is not None:
            write_atomic(anim_path, animated)
        else:
            anim_path.unlink(missing_ok=True)
        if not _store_still(source, still_path, still):
            anim_path.unlink(missing_ok=True)
            return False, False
        return True, animated is not None
    except Exception as exc:
        logging.getLogger(__name__).info("No card copies for %s: %s", source.name, exc)
        return False, False


def _existing_stems() -> set[str]:
    stems: set[str] = set()
    for folder in (covers_dir(), cache_covers_dir()):
        try:
            for entry in folder.iterdir():
                if _SOURCE_RE.fullmatch(entry.name) and entry.is_file():
                    stems.add(entry.name.split(".", 1)[0])
        except OSError:
            pass
    return stems


def _is_stale(path: Path) -> bool:
    """Temp files of a running write are fresh; only old ones are leftovers."""
    try:
        return time.time() - path.stat().st_mtime > STALE_TEMP_SECONDS
    except OSError:
        return False


def sweep_orphans() -> int:
    """Delete card copies whose source cover file is gone; returns files deleted."""
    folder = cards_dir()
    if not folder.is_dir():
        return 0
    stems = _existing_stems()
    removed = 0
    for entry in folder.iterdir():
        orphan = bool(
            CARD_NAME_RE.fullmatch(entry.name)
            and entry.name.split(".", 1)[0] not in stems
        ) or (entry.name.startswith(".card-") and _is_stale(entry))
        if orphan and (entry.is_file() or entry.is_symlink()):
            try:
                entry.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def _without_copy(extensions: frozenset[str]) -> Iterator[Path]:
    """Referenced local and cached covers of these types without a still copy."""
    candidates = [
        (covers_dir(), database.referenced_cover_local_names()),
        (cache_covers_dir(), database.referenced_cover_cache_names()),
    ]
    for folder, names in candidates:
        for name in sorted(names):
            paths = card_paths(name)
            source = folder / name
            if (
                paths is None
                or paths[0].exists()
                or source.suffix.lower() not in extensions
            ):
                continue
            if source.is_file():
                yield source


def pending_sources() -> list[Path]:
    """Covers that Qt should copy: animated ones, and static ones that are wide."""
    return [
        source
        for source in _without_copy(_QT_EXTENSIONS)
        if is_animated(source) or _is_wide(source)
    ]


def pending_page_sources() -> list[Path]:
    """Wide static covers that only the page can copy (AVIF)."""
    return [
        source
        for source in _without_copy(_PAGE_EXTENSIONS)
        if not is_animated(source) and _is_wide(source)
    ]


class CoverCardService:
    def __init__(
        self,
        on_copies_ready: Callable[[], None] | None = None,
        pending: Callable[[], list[Path]] = pending_sources,
        make: Callable[[Path], tuple[bool, bool]] = make_card_copies,
        clock: Callable[[], float] = time.monotonic,
        on_page_jobs: Callable[[], None] | None = None,
        pending_page: Callable[[], list[Path]] = pending_page_sources,
        game_runs: Callable[[], bool] = lambda: False,
    ) -> None:
        self.on_copies_ready: Callable[[], None] | None = on_copies_ready
        self.on_page_jobs: Callable[[], None] | None = on_page_jobs
        self.disabled: bool = False
        self._pending: Callable[[], list[Path]] = pending
        self._make: Callable[[Path], tuple[bool, bool]] = make
        self._clock: Callable[[], float] = clock
        self._done: set[str] = set()
        self._stop: threading.Event = threading.Event()
        self._wake: threading.Event = threading.Event()
        self._thread: threading.Thread | None = None
        self._dirty: bool = False
        self._last_notify: float | None = None
        # Covers that the page copies, in order. One job is open at a time: its
        # token and cover. The page can go away and never answer, so the next
        # request puts that cover back.
        self._pending_page: Callable[[], list[Path]] = pending_page
        self._page_lock: threading.Lock = threading.Lock()
        self._page_queue: dict[str, Path] = {}
        self._page_job: tuple[str, Path] | None = None
        self._page_failed: set[str] = set()
        self._passing: bool = False
        self._game_runs: Callable[[], bool] = game_runs
        self._game_waiter: threading.Thread | None = None
        self._notify_timer: threading.Timer | None = None

    def start(self) -> None:
        if self._thread is not None or self._stop.is_set():
            return
        if not webp_writer_available():
            self.disabled = True
            logging.getLogger(__name__).info(
                "Card copies disabled: Qt has no WebP writer"
            )
            return
        self._thread = threading.Thread(
            target=self._run, name="cover-cards", daemon=True
        )
        self._thread.start()
        self.wake()

    def wake(self) -> None:
        if not self.disabled:
            self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        with self._page_lock:
            timer, self._notify_timer = self._notify_timer, None
        if timer is not None:
            timer.cancel()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def sweep(self) -> None:
        try:
            _ = sweep_orphans()
        except Exception:
            logging.getLogger(__name__).exception("Card copy sweep failed")

    def _notify(self, force: bool = False) -> None:
        if not self._dirty:
            return
        now = self._clock()
        if (
            not force
            and self._last_notify is not None
            and now - self._last_notify < NOTIFY_INTERVAL_SECONDS
        ):
            return
        self._dirty = False
        self._last_notify = now
        if self.on_copies_ready is not None:
            try:
                self.on_copies_ready()
            except Exception:
                logging.getLogger(__name__).exception("Card copy notice failed")

    def process_pending(self) -> None:
        """Make copies for every pending source, one at a time."""
        for source in self._pending():
            if self._stop.is_set() or self.disabled:
                break
            if source.name in self._done:
                continue
            self._done.add(source.name)
            still, _anim = self._make(source)
            if still:
                self._dirty = True
                self._notify()
        self._notify(force=True)

    def queue_page_copies(self) -> None:
        """Collect the covers that the page has to copy, and tell it about them."""
        sources = self._pending_page()
        with self._page_lock:
            open_name = self._page_job[1].name if self._page_job else ""
            self._page_queue = {
                source.name: source
                for source in sources
                if source.name not in self._page_failed and source.name != open_name
            }
            waiting = bool(self._page_queue)
        if waiting and self.on_page_jobs is not None:
            self.on_page_jobs()

    def next_page_copy(self, first: Sequence[str] = ()) -> tuple[str, bytes] | None:
        """Open a job for the page: its token and the cover file.

        ``first`` names the covers on screen. None while this service makes copies
        itself or a game runs: the event comes again after that. The page pauses
        for a game too, but learns late about one that the tray or Steam started."""
        game_runs = self._game_runs()
        with self._page_lock:
            if self._page_job is not None:
                # At the end: a cover that ends the page must not block the others.
                left = self._page_job[1]
                self._page_job = None
                self._page_queue[left.name] = left
            if self._passing or self.disabled or self._stop.is_set():
                return None
            if game_runs:
                if self._page_queue and self._game_waiter is None:
                    self._game_waiter = threading.Thread(
                        target=self._wait_for_game_end,
                        name="cover-cards-game",
                        daemon=True,
                    )
                    self._game_waiter.start()
                return None
            order = [name for name in first if name in self._page_queue]
            for name in [*order, *self._page_queue]:
                source = self._page_queue.pop(name, None)
                paths = None if source is None else card_paths(name)
                if source is None or paths is None or paths[0].exists():
                    continue
                try:
                    with source.open("rb") as handle:
                        data = handle.read(MAX_COVER_SIZE + 1)
                except OSError:
                    continue
                if len(data) > MAX_COVER_SIZE:
                    self._page_failed.add(name)
                    continue
                token = secrets.token_urlsafe(24)
                self._page_job = token, source
                return token, data
        return None

    def _wait_for_game_end(self) -> None:
        while not self._stop.wait(GAME_CHECK_SECONDS):
            if self._game_runs():
                continue
            with self._page_lock:
                self._game_waiter = None
            if self.on_page_jobs is not None:
                self.on_page_jobs()
            return

    def finish_page_copy(self, token: str, data: bytes) -> bool:
        """Take the page's answer to the open job; False when there is no such job.

        Raises ValueError for a copy that cannot be used (empty: the page could
        not read the cover) and OSError when it cannot be written."""
        with self._page_lock:
            if self._page_job is None or self._page_job[0] != token:
                return False
            source = self._page_job[1]
            self._page_job = None
            self._page_failed.add(source.name)  # until the copy is stored
        paths = card_paths(source.name)
        if paths is None or not source.exists():
            return True
        _check_page_copy(data, _cover_size(source))
        if _store_still(source, paths[0], data):
            self._page_failed.discard(source.name)
            self._dirty = True
            self._notify_soon()
        return True

    def _notify_soon(self) -> None:
        """Tell about a page copy now, or when the time since the last notice is up."""

        def run() -> None:
            with self._page_lock:
                self._notify_timer = None
            self._notify(force=True)

        with self._page_lock:
            if self._notify_timer is not None or self._stop.is_set():
                return
            wait = 0.0
            if self._last_notify is not None:
                passed = self._clock() - self._last_notify
                wait = max(0.0, NOTIFY_INTERVAL_SECONDS - passed)
            timer = threading.Timer(wait, run)
            timer.daemon = True
            self._notify_timer = timer
            timer.start()

    def _run(self) -> None:
        log = logging.getLogger(__name__)
        self.sweep()
        while not self._stop.is_set():
            _ = self._wake.wait()
            self._wake.clear()
            if self._stop.is_set() or self.disabled:
                continue
            self._passing = True
            try:
                self.sweep()
                self.process_pending()
            except Exception:
                log.exception("Card copy pass failed")
            self._passing = False
            try:
                self.queue_page_copies()
            except Exception:
                log.exception("Could not collect covers for the page")
