# SPDX-License-Identifier: GPL-3.0-or-later
import os
import struct
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QImage, QImageReader

from core import cover_cards, database
from core.api import Api
from tests import cover_images as images


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    database.init_db()


def _lzw_literal(pixels: list[int]) -> bytes:
    """GIF LZW data for a 2-bit palette that clears the table every 2 codes."""
    bits = 0
    nbits = 0
    out = bytearray()

    def emit(code: int) -> None:
        nonlocal bits, nbits
        bits |= code << nbits
        nbits += 3
        while nbits >= 8:
            out.append(bits & 0xFF)
            bits >>= 8
            nbits -= 8

    emit(4)  # clear
    for i, pixel in enumerate(pixels):
        emit(pixel)
        if i % 2 == 1:
            emit(4)
    emit(5)  # end of information
    if nbits:
        out.append(bits & 0xFF)
    blocks = bytearray()
    for i in range(0, len(out), 255):
        part = out[i : i + 255]
        blocks.append(len(part))
        blocks += part
    return bytes(blocks) + b"\x00"


def make_gif(width=40, height=10, frames=3, delay_cs=5) -> bytes:
    palette = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255])
    data = bytearray(
        b"GIF89a" + struct.pack("<HHBBB", width, height, 0xF1, 0, 0) + palette
    )
    data += b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    for i in range(frames):
        data += b"\x21\xf9\x04\x00" + struct.pack("<H", delay_cs) + b"\x00\x00"
        data += b"\x2c" + struct.pack("<HHHHB", 0, 0, width, height, 0)
        data += b"\x02" + _lzw_literal([i % 4] * (width * height))
    data += b"\x3b"
    return bytes(data)


def read_webp(path: Path):
    ba = QByteArray(path.read_bytes())
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buf, b"webp")
    out = []
    for _ in range(reader.imageCount()):
        image = reader.read()
        out.append((image.width(), image.height(), reader.nextImageDelay()))
    return reader.loopCount(), out


def put_cover(tmp_path: Path, data: bytes, ext="gif", cache=False) -> Path:
    folder = tmp_path / "covers" / ("cache" if cache else "")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid4().hex}.{ext}"
    path.write_bytes(data)
    return path


def test_card_paths_validation():
    name = "a" * 32
    assert cover_cards.card_path(f"{name}.still.webp") is not None
    assert cover_cards.card_path(f"{name}.anim.webp") is not None
    for bad in (
        f"../{name}.still.webp",
        "cards/../../wlib.db",
        f"{name}.still.png",
        f"{name}.gif",
        "x.still.webp",
        None,
        5,
    ):
        assert cover_cards.card_path(bad) is None
    assert cover_cards.card_paths("../x.gif") is None
    still, anim = cover_cards.card_paths(f"{name}.gif")
    assert still.name == f"{name}.still.webp" and anim.name == f"{name}.anim.webp"


def test_wide_gif_makes_scaled_copies(tmp_path):
    source = put_cover(tmp_path, make_gif(1600, 400, frames=3, delay_cs=5))
    assert cover_cards.make_card_copies(source) == (True, True)
    still, anim = cover_cards.card_paths(source.name)
    assert [(w, h) for w, h, _ in read_webp(still)[1]] == [(640, 160)]
    loops, frames = read_webp(anim)
    assert loops == -1
    assert [(w, h) for w, h, _ in frames] == [(640, 160)] * 3
    assert [d for *_, d in frames] == [50, 50, 50]


def test_small_gif_not_upscaled(tmp_path):
    source = put_cover(tmp_path, make_gif(30, 17))
    assert cover_cards.make_card_copies(source) == (True, True)
    still, anim = cover_cards.card_paths(source.name)
    assert read_webp(still)[1][0][:2] == (30, 17)
    assert read_webp(anim)[1][0][:2] == (30, 17)


def test_static_images_make_nothing(tmp_path):
    static_gif = put_cover(tmp_path, make_gif(frames=1))
    png = put_cover(tmp_path, b"\x89PNG\r\n\x1a\n", ext="png")
    for source in (static_gif, png):
        assert cover_cards.make_card_copies(source) == (False, False)
        assert not cover_cards.card_paths(source.name)[0].exists()


def still_image(source: Path) -> QImage:
    image = QImage(str(cover_cards.card_paths(source.name)[0]))
    assert not image.isNull()
    return image


def is_red(image: QImage, x: int, y: int) -> bool:
    color = image.pixelColor(x, y)
    return color.red() > 200 and color.blue() < 60 and color.alpha() > 200


@pytest.mark.parametrize("ext", ["jpg", "png", "webp", "gif"])
def test_wide_static_cover_gets_only_a_still_copy(tmp_path, ext):
    data = (
        make_gif(1280, 720, frames=1)
        if ext == "gif"
        else images.picture(1280, 720, ext)
    )
    source = put_cover(tmp_path, data, ext)
    assert cover_cards.make_card_copies(source) == (True, False)
    still, anim = cover_cards.card_paths(source.name)
    assert [(w, h) for w, h, _ in read_webp(still)[1]] == [(640, 360)]
    assert not anim.exists()
    assert source.read_bytes() == data


@pytest.mark.parametrize("ext", ["jpg", "png", "webp", "gif"])
def test_static_cover_of_card_width_gets_no_copy(tmp_path, ext):
    data = (
        make_gif(640, 900, frames=1) if ext == "gif" else images.picture(640, 900, ext)
    )
    source = put_cover(tmp_path, data, ext)
    assert cover_cards.make_card_copies(source) == (False, False)
    assert not cover_cards.card_paths(source.name)[0].exists()


def test_transparent_png_keeps_its_transparency(tmp_path):
    source = put_cover(tmp_path, images.picture(1280, 720, alpha=True), "png")
    assert cover_cards.make_card_copies(source) == (True, False)
    image = still_image(source)
    assert is_red(image, 20, 20)
    assert image.pixelColor(600, 300).alpha() == 0


def test_cmyk_jpeg_keeps_its_colors(tmp_path):
    rgb = QImage.fromData(images.picture(1280, 720))
    data = images.encode(rgb.convertToFormat(QImage.Format.Format_CMYK8888), "jpg")
    source = put_cover(tmp_path, data, "jpg")
    assert QImage(str(source)).format() == QImage.Format.Format_CMYK8888
    assert cover_cards.make_card_copies(source) == (True, False)
    image = still_image(source)
    assert is_red(image, 20, 20)
    assert image.pixelColor(600, 300).blue() > 200


# The corner that is top left in the file, in the picture as it is shown.
@pytest.mark.parametrize("kind", ["jpg", "png"])
@pytest.mark.parametrize(
    ("orientation", "corner"),
    [
        (1, (0, 0)),
        (2, (1, 0)),
        (3, (1, 1)),
        (4, (0, 1)),
        (5, (0, 0)),
        (6, (1, 0)),
        (7, (1, 1)),
        (8, (0, 1)),
    ],
)
def test_rotated_cover_stands_upright(tmp_path, kind, orientation, corner):
    turn = images.turned_jpeg if kind == "jpg" else images.turned_png
    data = turn(images.picture(1600, 800, kind), orientation)
    source = put_cover(tmp_path, data, kind)
    assert cover_cards.make_card_copies(source) == (True, False)
    image = still_image(source)
    size = (640, 1280) if orientation >= 5 else (640, 320)
    assert (image.width(), image.height()) == size
    for right in (0, 1):
        for bottom in (0, 1):
            x = image.width() - 21 if right else 20
            y = image.height() - 21 if bottom else 20
            assert is_red(image, x, y) == ((right, bottom) == corner)


def test_width_limit_counts_the_cover_as_shown(tmp_path):
    """A turned 1200x400 photo is 400 wide on the card."""
    for kind, turn in (("jpg", images.turned_jpeg), ("png", images.turned_png)):
        small = put_cover(tmp_path, turn(images.picture(1200, 400, kind), 6), kind)
        assert cover_cards.make_card_copies(small) == (False, False)
        assert not cover_cards._is_wide(small)
        wide = put_cover(tmp_path, turn(images.picture(400, 1200, kind), 6), kind)
        assert cover_cards._is_wide(wide)
        assert cover_cards.make_card_copies(wide) == (True, False)


def test_unreadable_wide_covers_make_nothing(tmp_path):
    for ext in ("jpg", "png", "webp"):
        source = put_cover(tmp_path, images.picture(1280, 720, ext)[:300], ext)
        assert cover_cards.make_card_copies(source) == (False, False)
        assert not cover_cards.card_paths(source.name)[0].exists()
    avif = put_cover(tmp_path, images.avif(), "avif")
    assert cover_cards.make_card_copies(avif) == (False, False)
    assert not list(cover_cards.cards_dir().glob("*"))


def test_cover_replaced_while_its_copy_is_made(tmp_path, monkeypatch):
    source = put_cover(tmp_path, images.picture(1280, 720), "png")
    write = cover_cards.write_atomic

    def replaced(path, data):
        write(path, data)
        source.unlink()

    monkeypatch.setattr(cover_cards, "write_atomic", replaced)
    assert cover_cards.make_card_copies(source) == (False, False)
    assert not list(cover_cards.cards_dir().glob("*"))


def test_over_limit_gif_keeps_only_still(tmp_path, monkeypatch):
    monkeypatch.setattr(cover_cards, "MAX_FRAMES", 2)
    source = put_cover(tmp_path, make_gif(frames=3))
    assert cover_cards.make_card_copies(source) == (True, False)
    still, anim = cover_cards.card_paths(source.name)
    assert still.exists() and not anim.exists()


def test_output_size_limit_keeps_only_still(tmp_path, monkeypatch):
    source = put_cover(tmp_path, make_gif(frames=3))
    monkeypatch.setattr(cover_cards, "MAX_OUTPUT_BYTES", 10)
    assert cover_cards.make_card_copies(source) == (True, False)


def test_corrupt_gif_makes_nothing(tmp_path):
    source = put_cover(tmp_path, b"GIF89a" + b"\x00" * 20)
    assert cover_cards.make_card_copies(source) == (False, False)
    assert (
        not list((tmp_path / "covers" / "cards").glob("*"))
        if (tmp_path / "covers" / "cards").exists()
        else True
    )


def test_sweep_deletes_only_orphans(tmp_path):
    source = put_cover(tmp_path, make_gif())
    cover_cards.make_card_copies(source)
    orphan = "b" * 32
    cards = cover_cards.cards_dir()
    (cards / f"{orphan}.still.webp").write_bytes(b"x")
    (cards / f"{orphan}.anim.webp").write_bytes(b"x")
    (cards / ".card-stale").write_bytes(b"x")
    os.utime(cards / ".card-stale", (0, 0))
    (cards / ".card-inflight").write_bytes(b"x")
    outside = tmp_path / "covers" / f"{orphan}.still.webp"
    outside.write_bytes(b"x")
    (tmp_path / "wlib-keep.txt").write_bytes(b"x")
    cover_cards.sweep_orphans()
    assert sorted(p.name for p in cards.iterdir()) == sorted(
        [f"{source.stem}.still.webp", f"{source.stem}.anim.webp", ".card-inflight"]
    )
    assert outside.exists() and (tmp_path / "wlib-keep.txt").exists()


def test_sweep_keeps_cached_source_copies(tmp_path, put_copied_cover):
    source = put_copied_cover(cache=True)
    cover_cards.sweep_orphans()
    assert cover_cards.card_paths(source.name)[0].exists()
    source.unlink()
    cover_cards.sweep_orphans()
    assert not cover_cards.card_paths(source.name)[0].exists()


def test_pending_sources_lists_referenced_without_copies(tmp_path):
    game_id = (
        database.add_game("G", "/g/game.sh") if hasattr(database, "add_game") else None
    )
    assert game_id is not None
    local = put_cover(tmp_path, make_gif())
    cached = put_cover(tmp_path, make_gif(), cache=True)
    png = put_cover(tmp_path, b"\x89PNG\r\n\x1a\n", ext="png")
    database.set_game_local_cover(game_id, local.name)
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE games SET cover_cache = ? WHERE id = ?", (cached.name, game_id)
        )
        conn.commit()
    assert {p.name for p in cover_cards.pending_sources()} == {local.name, cached.name}
    cover_cards.make_card_copies(local)
    assert {p.name for p in cover_cards.pending_sources()} == {cached.name}
    assert png.name not in {p.name for p in cover_cards.pending_sources()}


def test_pending_static_covers_are_chosen_by_their_header(tmp_path, monkeypatch):
    wanted = {
        put_cover(tmp_path, images.picture(1280, 720, ext), ext).name
        for ext in ("jpg", "png", "webp")
    }
    wanted.add(put_cover(tmp_path, make_gif(1280, 20, frames=1)).name)
    small = {
        put_cover(tmp_path, images.picture(600, 900, ext), ext).name
        for ext in ("jpg", "png", "webp")
    }
    small.add(put_cover(tmp_path, images.avif(), "avif").name)
    for name in wanted | small:
        database.set_game_local_cover(database.add_game(name, f"/g/{name}"), name)
    reads: list[int] = []
    monkeypatch.setattr(QImageReader, "read", lambda *_args: reads.append(1))
    assert {p.name for p in cover_cards.pending_sources()} == wanted
    assert reads == []


def test_service_processes_once_and_skips_failures(tmp_path):
    a, b = tmp_path / ("a" * 32 + ".gif"), tmp_path / ("b" * 32 + ".gif")
    calls: list[str] = []

    def make(path):
        calls.append(path.name)
        return (path is a, False)

    notices: list[int] = []
    service = cover_cards.CoverCardService(
        on_copies_ready=lambda: notices.append(1),
        pending=lambda: [a, b],
        make=make,
    )
    service.process_pending()
    service.process_pending()
    assert calls == [a.name, b.name]
    assert notices


def test_service_disabled_without_webp_writer(monkeypatch):
    monkeypatch.setattr(cover_cards, "webp_writer_available", lambda: False)
    service = cover_cards.CoverCardService()
    service.start()
    assert service.disabled and service._thread is None
    service.wake()
    assert not service._wake.is_set()


def test_notices_are_debounced(tmp_path):
    now = [0.0]
    sources = [tmp_path / f"{i:032x}.gif" for i in range(40)]
    notices: list[int] = []

    def make(_path):
        now[0] += 0.5
        return True, True

    service = cover_cards.CoverCardService(
        on_copies_ready=lambda: notices.append(1),
        pending=lambda: sources,
        make=make,
        clock=lambda: now[0],
    )
    service.process_pending()
    # 40 copies over 20 s: at most one per 5 s plus the final drain notice.
    assert 2 <= len(notices) <= 6


# --- API integration -------------------------------------------------------


def _api():
    api = Api()
    api.library_sync.server_available = True
    return api


def _game(tmp_path, local=None, cached=None, url="https://x/c.gif"):
    game_id = database.add_game("G", "/g/game.sh")
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE games SET cover_image_path = ? WHERE id = ?", (url, game_id)
        )
        if cached:
            conn.execute(
                "UPDATE games SET cover_cache = ?, cover_cache_url = ? WHERE id = ?",
                (cached.name, url, game_id),
            )
        conn.commit()
    if local:
        database.set_game_local_cover(game_id, local.name)
    return game_id


def test_get_games_reports_card_urls_for_shown_source(tmp_path):
    local = put_cover(tmp_path, make_gif())
    cached = put_cover(tmp_path, make_gif(), cache=True)
    _game(tmp_path, local=local, cached=cached)
    api = _api()
    game = api.get_games()[0]
    assert "cover_card_still_url" not in game  # copies not made yet
    cover_cards.make_card_copies(cached)
    game = api.get_games()[0]
    assert "cover_card_still_url" not in game  # local cover wins, no copy for it
    cover_cards.make_card_copies(local)
    game = api.get_games()[0]
    base = "http://127.0.0.1:8183/covers/cards/"
    assert game["cover_card_still_url"] == f"{base}{local.stem}.still.webp"
    assert game["cover_card_anim_url"] == f"{base}{local.stem}.anim.webp"


def test_anim_url_absent_when_only_still_exists(tmp_path, monkeypatch):
    cached = put_cover(tmp_path, make_gif(frames=3), cache=True)
    monkeypatch.setattr(cover_cards, "MAX_FRAMES", 2)
    cover_cards.make_card_copies(cached)
    _game(tmp_path, cached=cached)
    game = _api().get_games()[0]
    assert "cover_card_still_url" in game and "cover_card_anim_url" not in game


def test_stale_cache_name_gets_no_card_urls(tmp_path):
    cached = put_cover(tmp_path, make_gif(), cache=True)
    cover_cards.make_card_copies(cached)
    _game(tmp_path, cached=cached, url="https://x/c.gif")
    with database.get_connection() as conn:
        conn.execute("UPDATE games SET cover_image_path = 'https://x/other.gif'")
        conn.commit()
    game = _api().get_games()[0]
    assert "cover_card_still_url" not in game


@pytest.fixture(params=["animated", "static"])
def put_copied_cover(request, tmp_path):
    """A cover that gets a copy, with the copy already made."""

    def put(cache: bool = False) -> Path:
        animated = request.param == "animated"
        data = make_gif() if animated else images.picture(1280, 720, "jpg")
        source = put_cover(tmp_path, data, "gif" if animated else "jpg", cache)
        assert cover_cards.make_card_copies(source) == (True, animated)
        return source

    return put


def test_replacing_local_cover_removes_old_copies(tmp_path, put_copied_cover):
    old = put_copied_cover()
    game_id = _game(tmp_path, local=old)
    new = tmp_path / "new.png"
    new.write_bytes(b"\x89PNG\r\n\x1a\nx" + b"\x00\x00\x00\x00IEND\xaeB`\x82")
    api = _api()
    assert api.set_game_cover_file(game_id, str(new))["success"]
    assert not cover_cards.card_paths(old.name)[0].exists()
    assert not cover_cards.card_paths(old.name)[1].exists()


def test_delete_game_and_clear_cover_remove_copies(tmp_path, put_copied_cover):
    a = put_copied_cover()
    game_a = _game(tmp_path, local=a)
    api = _api()
    assert api.clear_game_cover(game_a)["success"]
    assert not cover_cards.card_paths(a.name)[0].exists()
    b = put_copied_cover()
    game_b = database.add_game("B", "/g/b.sh")
    database.set_game_local_cover(game_b, b.name)
    assert api.delete_game(game_b)["success"]
    assert not cover_cards.card_paths(b.name)[0].exists()


def test_purge_removes_cached_copies_and_keeps_local(tmp_path, put_copied_cover):
    local = put_copied_cover()
    cached = put_copied_cover(cache=True)
    _game(tmp_path, local=local, cached=cached)
    api = _api()
    assert api.purge_cover_cache()["success"]
    assert cover_cards.card_paths(local.name)[0].exists()
    assert not cover_cards.card_paths(cached.name)[0].exists()


@pytest.mark.parametrize("ext", ["gif", "jpg"])
def test_copies_stay_out_of_export_and_dirty_tracking(tmp_path, ext):
    import json

    from core.library_backup import build_library_backup, build_sync_backup

    data = make_gif() if ext == "gif" else images.picture(1280, 720, ext)
    local = put_cover(tmp_path, data, ext)
    _game(tmp_path, local=local)
    before_sync = json.dumps(
        build_sync_backup("t", "d")["games"], sort_keys=True, default=str
    )
    before_export = json.dumps(build_library_backup(), sort_keys=True, default=str)
    cover_cards.make_card_copies(local)
    cover_cards.sweep_orphans()
    after_sync = json.dumps(
        build_sync_backup("t", "d")["games"], sort_keys=True, default=str
    )
    after_export = json.dumps(build_library_backup(), sort_keys=True, default=str)
    assert "cards" not in after_export and "still.webp" not in after_export
    assert before_sync == after_sync
    assert json.loads(before_export).get("games") == json.loads(after_export).get(
        "games"
    )


def test_is_animated_reads_gif_webp_and_avif_headers(tmp_path):
    assert cover_cards.is_animated(put_cover(tmp_path, make_gif(frames=3)))
    assert not cover_cards.is_animated(put_cover(tmp_path, make_gif(frames=1)))
    vp8x = b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00"
    assert cover_cards.is_animated(
        put_cover(tmp_path, vp8x + b"\x02" + b"\x00" * 9, "webp")
    )
    assert not cover_cards.is_animated(
        put_cover(tmp_path, vp8x + b"\x00" + b"\x00" * 9, "webp")
    )
    assert not cover_cards.is_animated(
        put_cover(tmp_path, b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 20, "webp")
    )

    def ftyp(brands):
        return (
            struct.pack(">I", 16 + 4 * len(brands))
            + b"ftypavif\x00\x00\x00\x00"
            + b"".join(brands)
        )

    assert cover_cards.is_animated(
        put_cover(tmp_path, ftyp([b"avif", b"avis"]), "avif")
    )
    assert not cover_cards.is_animated(
        put_cover(tmp_path, ftyp([b"avif", b"mif1"]), "avif")
    )
    assert not cover_cards.is_animated(put_cover(tmp_path, b"\x89PNG", "png"))
    assert not cover_cards.is_animated(tmp_path / "missing.gif")


def test_get_games_flags_an_animated_cover(tmp_path):
    local = put_cover(tmp_path, make_gif())
    _game(tmp_path, local=local)
    api = _api()
    assert api.get_games()[0].get("cover_animated") is True
    cover_cards.make_card_copies(local)
    game = api.get_games()[0]
    assert "cover_card_still_url" in game and game.get("cover_animated") is True
    static = put_cover(tmp_path, make_gif(frames=1))
    _game(tmp_path, local=static)
    assert [g.get("cover_animated", False) for g in api.get_games()] == [True, False]


def test_card_paths_with_links_and_passed_folder(tmp_path):
    folder = cover_cards.cards_dir()
    folder.mkdir(parents=True)
    stem = "a" * 32
    (folder / f"{stem}.still.webp").symlink_to(database.DB_PATH)
    assert cover_cards.card_path(f"{stem}.still.webp") is None
    assert cover_cards.card_paths(f"{stem}.gif") is None
    real = folder / ("b" * 32 + ".still.webp")
    real.write_bytes(b"x")
    (folder / ("c" * 32 + ".still.webp")).symlink_to(real)
    resolved = cover_cards.resolve_cover_folders()
    assert resolved.cards == folder.resolve()
    for name in ("b" * 32 + ".gif", "c" * 32 + ".gif"):
        assert cover_cards.card_paths(
            name, folder=resolved.cards
        ) == cover_cards.card_paths(name)
        assert cover_cards.card_paths(name) is not None


def test_get_games_refuses_links_out_and_keeps_links_in(tmp_path):
    escaped = put_cover(tmp_path, make_gif())
    escaped.unlink()
    escaped.symlink_to(database.DB_PATH)
    _game(tmp_path, local=escaped)
    target = put_cover(tmp_path, make_gif(), cache=True)
    linked = target.with_name(uuid4().hex + ".gif")
    linked.symlink_to(target)
    _game(tmp_path, cached=linked)
    first, second = _api().get_games()
    assert "cover_local_url" not in first and "cover_animated" not in first
    assert (
        second["cover_cache_url"] == f"http://127.0.0.1:8183/covers/cache/{linked.name}"
    )
    assert second.get("cover_animated") is True


def test_get_games_resolves_each_folder_once(tmp_path, monkeypatch):
    for _ in range(5):
        local = put_cover(tmp_path, make_gif())
        cached = put_cover(tmp_path, make_gif(), cache=True)
        _game(tmp_path, local=local, cached=cached)
        cover_cards.make_card_copies(local)
    api = _api()
    calls = 0
    original = Path.resolve

    def counting(self, strict=False):
        nonlocal calls
        calls += 1
        return original(self, strict)

    monkeypatch.setattr(Path, "resolve", counting)
    games = api.get_games()
    assert len(games) == 5 and all("cover_card_anim_url" in game for game in games)
    assert calls == 3


def test_card_file_needs_an_existing_copy_inside(tmp_path):
    folder = cover_cards.cards_dir()
    folder.mkdir(parents=True)
    real = folder / ("a" * 32 + ".still.webp")
    real.write_bytes(b"x")
    (folder / ("b" * 32 + ".still.webp")).symlink_to(database.DB_PATH)
    assert cover_cards.card_file(real.name) == folder.resolve() / real.name
    assert cover_cards.card_file("b" * 32 + ".still.webp") is None
    assert cover_cards.card_file("c" * 32 + ".still.webp") is None
    assert cover_cards.card_file("../" + real.name) is None


def test_is_animated_uses_a_given_stat(tmp_path):
    path = put_cover(tmp_path, make_gif(frames=3))
    assert cover_cards.is_animated(path, path.stat()) is True
    assert cover_cards.is_animated(path, os.stat(path)) == cover_cards.is_animated(path)


def _make_gif_fixture(
    *,
    frames: int = 1,
    gct: bool = True,
    lct: bool = False,
    comment: bool = False,
    app_ext: bool = False,
) -> bytes:
    palette = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255])
    packed = 0xF1 if gct else 0x70
    data = bytearray(b"GIF89a" + struct.pack("<HHBBB", 4, 4, packed, 0, 0))
    if gct:
        data += palette
    if app_ext:
        data += b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    if comment:
        data += b"\x21\xfe\x05hello\x00"
    for _ in range(frames):
        img_packed = 0x81 if lct else 0x00
        data += b"\x2c" + struct.pack("<HHHHB", 0, 0, 4, 4, img_packed)
        if lct:
            data += palette
        data += b"\x02\x02\x44\x01\x00"
    data += b"\x3b"
    return bytes(data)


def _make_ftyp(brands: list[bytes]) -> bytes:
    return (
        struct.pack(">I", 16 + 4 * len(brands))
        + b"ftypavif\x00\x00\x00\x00"
        + b"".join(brands)
    )


_GIF_MULTI_GCT_APP = _make_gif_fixture(frames=2, gct=True, app_ext=True)
_GIF_MULTI_LCT = _make_gif_fixture(frames=2, gct=False, lct=True)
_WEBP_VP8X_PREFIX = b"RIFF\x00\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00"

# Expected answers recorded against the pre-change cover_cards.is_animated.
IS_ANIMATED_BASELINE_CASES: list[tuple[str, str, bytes, bool]] = [
    ("gif_single_gct", "gif", _make_gif_fixture(frames=1, gct=True), False),
    ("gif_multi_gct", "gif", _make_gif_fixture(frames=2, gct=True), True),
    (
        "gif_single_no_gct",
        "gif",
        _make_gif_fixture(frames=1, gct=False, lct=True),
        False,
    ),
    ("gif_multi_no_gct", "gif", _GIF_MULTI_LCT, True),
    (
        "gif_single_comment_and_app",
        "gif",
        _make_gif_fixture(frames=1, gct=True, comment=True, app_ext=True),
        False,
    ),
    (
        "gif_multi_comment_and_app",
        "gif",
        _make_gif_fixture(frames=2, gct=True, comment=True, app_ext=True),
        True,
    ),
    ("gif_empty", "gif", b"", False),
    ("gif_trunc_header", "gif", _GIF_MULTI_GCT_APP[:5], False),
    ("gif_trunc_in_gct", "gif", _GIF_MULTI_GCT_APP[:15], False),
    ("gif_trunc_after_gct", "gif", _GIF_MULTI_GCT_APP[:25], False),
    ("gif_trunc_in_ext", "gif", _GIF_MULTI_GCT_APP[:30], False),
    ("gif_trunc_in_img_desc", "gif", _GIF_MULTI_GCT_APP[:48], False),
    ("gif_trunc_in_lct", "gif", _GIF_MULTI_LCT[:26], False),
    ("gif_trunc_in_subblock", "gif", _GIF_MULTI_GCT_APP[:56], False),
    ("gif_trunc_after_frame1", "gif", _GIF_MULTI_GCT_APP[:59], False),
    ("gif_trunc_at_frame2_marker", "gif", _GIF_MULTI_GCT_APP[:60], True),
    ("gif_bad_magic", "gif", b"NOTAGIF" + b"\x00" * 30, False),
    ("webp_still_vp8x", "webp", _WEBP_VP8X_PREFIX + b"\x00" + b"\x00" * 9, False),
    ("webp_still_vp8", "webp", b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 20, False),
    ("webp_anim_vp8x", "webp", _WEBP_VP8X_PREFIX + b"\x02" + b"\x00" * 9, True),
    ("avif_still", "avif", _make_ftyp([b"avif", b"mif1"]), False),
    ("avif_anim", "avif", _make_ftyp([b"avif", b"avis"]), True),
    ("jpg", "jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 20, False),
    ("png", "png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, False),
]


def test_is_animated_skips_opening_jpg_and_png(tmp_path, monkeypatch):
    jpg = put_cover(tmp_path, b"\xff\xd8\xff\xe0" + b"\x00" * 16, ext="jpg")
    png = put_cover(tmp_path, b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, ext="png")
    opened: list[Path] = []
    original_open = Path.open

    def tracking_open(self, *args, **kwargs):
        opened.append(self)
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracking_open)
    assert cover_cards.is_animated(jpg) is False
    assert cover_cards.is_animated(png) is False
    assert opened == []


@pytest.mark.parametrize(
    ("name", "ext", "payload", "expected"),
    IS_ANIMATED_BASELINE_CASES,
    ids=[case[0] for case in IS_ANIMATED_BASELINE_CASES],
)
def test_is_animated_matches_baseline_fixtures(tmp_path, name, ext, payload, expected):
    path = tmp_path / f"{name}.{ext}"
    path.write_bytes(payload)
    assert cover_cards.is_animated(path) is expected


def test_gif_animated_handles_mmap_oserror(tmp_path, monkeypatch):
    path = put_cover(tmp_path, make_gif(frames=2))

    def fail_mmap(*_args, **_kwargs):
        raise OSError("mmap failed")

    monkeypatch.setattr(cover_cards.mmap, "mmap", fail_mmap)
    assert cover_cards.is_animated(path) is False
