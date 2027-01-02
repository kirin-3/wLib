# SPDX-License-Identifier: GPL-3.0-or-later
"""Small copies of AVIF covers, which the page makes for the backend."""

import base64
import os
import threading
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from core import cover_cards, database
from core.api import Api
from core.cover_cards import CoverCardService
from tests import cover_images as images


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    database.init_db()


def add_cover(data: bytes | None = None, cache: bool = False, ext: str = "avif"):
    """A game with this cover; returns its id and the cover file."""
    folder = cover_cards.cache_covers_dir() if cache else cover_cards.covers_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid4().hex}.{ext}"
    _ = path.write_bytes(images.avif() if data is None else data)
    game_id = database.add_game(path.stem, f"/g/{path.stem}")
    if cache:
        with database.get_connection() as conn:
            _ = conn.execute(
                "UPDATE games SET cover_cache = ?, cover_cache_url = 'https://x/c', cover_image_path = 'https://x/c' WHERE id = ?",
                (path.name, game_id),
            )
            conn.commit()
    else:
        database.set_game_local_cover(game_id, path.name)
    return game_id, path


def copy_of(path: Path) -> Path:
    paths = cover_cards.card_paths(path.name)
    assert paths is not None
    return paths[0]


def webp(width: int = 640, height: int = 360) -> bytes:
    return images.picture(width, height, "webp")


@pytest.fixture
def service():
    service = CoverCardService()
    yield service
    service.stop()


# --- Which covers wait, and in which order ---------------------------------


def test_only_wide_static_avif_covers_wait_for_the_page():
    animated = images.avif().replace(b"mif1", b"avis", 1)
    _, local = add_cover()
    _, cached = add_cover(cache=True)
    _, turned = add_cover(images.avif(500, 2000, images.AVIF_ROTATED_HEADER))
    for other in (
        images.avif(640, 2000),
        images.avif(2000, 500, images.AVIF_ROTATED_HEADER),
        animated,
        b"broken",
    ):
        _ = add_cover(other)
    _ = add_cover(images.picture(1280, 720), ext="png")
    assert set(cover_cards.pending_page_sources()) == {local, cached, turned}
    cover_cards.write_atomic(copy_of(local), webp())
    assert set(cover_cards.pending_page_sources()) == {cached, turned}


def test_games_on_screen_come_first(service):
    covers = [add_cover()[1] for _ in range(5)]
    service.queue_page_copies()
    order = sorted(path.name for path in covers)
    wanted = [order[3], "x.avif", order[1]]
    seen: list[str] = []
    while job := service.next_page_copy(wanted):
        assert service._page_job is not None
        seen.append(service._page_job[1].name)
        assert service.finish_page_copy(job[0], webp())
    assert seen == [order[3], order[1], order[0], order[2], order[4]]


def test_a_new_request_ends_a_job_whose_page_went_away(service):
    _, first = add_cover()
    _, second = add_cover()
    service.queue_page_copies()
    lost = service.next_page_copy([first.name])
    job = service.next_page_copy([])
    assert lost and job and lost[0] != job[0]
    assert service.finish_page_copy(job[0], webp())
    assert copy_of(second).exists()
    # The answer of the old page is late.
    assert not service.finish_page_copy(lost[0], webp())
    assert not copy_of(first).exists()
    again = service.next_page_copy()
    assert again and service.finish_page_copy(again[0], webp())
    assert copy_of(first).exists()
    assert service.next_page_copy() is None


def test_an_open_job_is_not_queued_twice(service):
    _ = add_cover()
    service.queue_page_copies()
    job = service.next_page_copy()
    service.queue_page_copies()
    assert service._page_queue == {}
    assert job and service.finish_page_copy(job[0], webp())
    assert service.next_page_copy() is None


def test_a_failed_cover_is_not_tried_again_in_this_session(service):
    _ = add_cover()
    service.queue_page_copies()
    job = service.next_page_copy()
    assert job
    with pytest.raises(ValueError):
        _ = service.finish_page_copy(job[0], b"")
    service.queue_page_copies()
    assert service.next_page_copy() is None
    # The next start tries it again.
    fresh = CoverCardService()
    fresh.queue_page_copies()
    assert fresh.next_page_copy() is not None


def test_covers_that_went_away_are_skipped(service):
    _, gone = add_cover()
    _, done = add_cover()
    service.queue_page_copies()
    gone.unlink()
    cover_cards.write_atomic(copy_of(done), webp())
    assert service.next_page_copy() is None


def test_a_cover_over_the_size_limit_is_not_sent(service, monkeypatch):
    _ = add_cover()
    monkeypatch.setattr(cover_cards, "MAX_COVER_SIZE", 20)
    service.queue_page_copies()
    assert service.next_page_copy() is None


def test_the_page_hears_about_waiting_covers_after_qt_is_done(monkeypatch):
    events: list[str] = []
    done = threading.Event()
    _ = add_cover(images.picture(1280, 720), ext="png")
    _ = add_cover()
    service = CoverCardService(on_page_jobs=done.set)

    def make(path: Path):
        events.append(path.suffix)
        # One copy at a time: no job for the page while Qt works.
        assert service.next_page_copy() is None
        return cover_cards.make_card_copies(path)

    service._make = make
    service.start()
    try:
        assert done.wait(10)
        assert events == [".png"]
        assert service.next_page_copy() is not None
    finally:
        service.stop()


def test_a_running_game_pauses_the_page(monkeypatch):
    """Also a game that the page does not know: from the tray or from Steam."""
    monkeypatch.setattr(cover_cards, "GAME_CHECK_SECONDS", 0.05)
    running = [True]
    told = threading.Event()
    service = CoverCardService(on_page_jobs=told.set, game_runs=lambda: running[0])
    _ = add_cover()
    _ = add_cover()
    service.queue_page_copies()
    try:
        told.clear()
        assert service.next_page_copy() is None
        assert service.next_page_copy() is None
        assert not told.wait(0.3)
        running[0] = False
        assert told.wait(5)
        job = service.next_page_copy()
        assert job
        # A game that starts during a copy: its answer still counts.
        running[0] = True
        assert service.finish_page_copy(job[0], webp())
        told.clear()
        assert service.next_page_copy() is None
        running[0] = False
        assert told.wait(5)
        assert service.next_page_copy() is not None
    finally:
        service.stop()


def test_no_event_without_waiting_covers():
    events: list[int] = []
    service = CoverCardService(on_page_jobs=lambda: events.append(1))
    service.queue_page_copies()
    assert events == []


def test_finished_copies_are_told_at_most_every_few_seconds(monkeypatch):
    told: list[int] = []
    event = threading.Event()
    monkeypatch.setattr(cover_cards, "NOTIFY_INTERVAL_SECONDS", 0.3)
    service = CoverCardService(
        on_copies_ready=lambda: (told.append(1), event.set()),
    )
    for _ in range(4):
        _ = add_cover()
    service.queue_page_copies()
    try:
        job = service.next_page_copy()
        assert job and service.finish_page_copy(job[0], webp())
        assert event.wait(5)  # the first at once
        event.clear()
        while job := service.next_page_copy():
            assert service.finish_page_copy(job[0], webp())
        assert event.wait(5)  # the others together
        assert len(told) == 2
    finally:
        service.stop()


# --- The bridge ------------------------------------------------------------


@pytest.fixture
def api():
    api = Api()
    yield api
    api.cover_cards.stop()


def open_job(api: Api, *ids: object):
    api.cover_cards.queue_page_copies()
    answer = api.get_cover_copy_job(list(ids))
    assert answer["success"] is True
    job = answer["job"]
    assert isinstance(job, dict)
    return job


def encoded(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_valid_copy_is_stored_and_shown(api):
    api.library_sync.server_available = True
    _ = add_cover()
    game_id, cover = add_cover(cache=True)
    job = open_job(api, "x", None, game_id)
    assert job["type"] == "image/avif"
    assert base64.b64decode(job["data"]) == cover.read_bytes()
    data = webp()
    assert api.save_cover_copy(job["token"], encoded(data)) == {"success": True}
    assert copy_of(cover).read_bytes() == data
    game = next(game for game in api.get_games() if game["id"] == game_id)
    assert str(game["cover_card_still_url"]).endswith(copy_of(cover).name)
    assert "cover_animated" not in game
    # A token counts once.
    again = api.save_cover_copy(job["token"], encoded(webp(640, 361)))
    assert again["success"] is False
    assert copy_of(cover).read_bytes() == data


def test_no_job_without_covers(api):
    for value in (None, [], "1", {"a": 1}, [True, -1, 2**80, "1"]):
        assert api.get_cover_copy_job(value) == {"success": True, "job": None}


def test_unknown_token_writes_nothing(api):
    _, cover = add_cover()
    _ = open_job(api)
    for token in ("", "x", None, 5, ["a"]):
        assert api.save_cover_copy(token, encoded(webp()))["success"] is False
    assert not copy_of(cover).exists()


def animated_webp() -> bytes:
    from core.webp_anim import mux_animated_webp

    return mux_animated_webp([webp(), webp()], [50, 50], 640, 360, 0)


@pytest.mark.parametrize(
    "make",
    [
        lambda: "",
        lambda: "not base64 !",
        lambda: "ä",
        lambda: encoded(b"x" * 50),
        lambda: encoded(images.picture(640, 360, "png")),
        lambda: encoded(webp()[:200]),
        lambda: encoded(animated_webp()),
        lambda: encoded(webp(641, 361)),
        lambda: encoded(webp(1280, 720)),
        lambda: encoded(webp(320, 180)),
        lambda: encoded(webp(640, 362)),
        lambda: encoded(webp(360, 640)),
        lambda: encoded(webp() + b"\0" * cover_cards.MAX_PAGE_COPY_BYTES),
        lambda: "A" * (cover_cards.MAX_PAGE_COPY_BYTES * 4),
    ],
    ids=[
        "empty",
        "bad base64",
        "no ascii",
        "no image",
        "png",
        "cut off",
        "animated",
        "one too wide",
        "too wide",
        "too small",
        "too high",
        "on its side",
        "too many bytes",
        "too much text",
    ],
)
def test_wrong_answers_are_refused(api, make):
    game_id, cover = add_cover()
    job = open_job(api, game_id)
    answer = api.save_cover_copy(job["token"], make())
    assert answer["success"] is False and answer["error"]
    assert not copy_of(cover).exists()
    # Not tried again, and the cover itself still shows.
    api.cover_cards.queue_page_copies()
    assert api.get_cover_copy_job([game_id])["job"] is None
    api.library_sync.server_available = True
    game = api.get_games()[0]
    assert "cover_local_url" in game and "cover_card_still_url" not in game


def test_wrong_type_of_data_is_refused(api):
    _, cover = add_cover()
    job = open_job(api)
    for data in (None, 5, [1], {"a": 1}):
        assert api.save_cover_copy(job["token"], data)["success"] is False
    assert not copy_of(cover).exists()


def test_rounding_may_differ_by_a_pixel(api):
    for height in (359, 361):
        _, cover = add_cover()
        job = open_job(api)
        assert api.save_cover_copy(job["token"], encoded(webp(640, height)))["success"]
        assert copy_of(cover).exists()


def test_rotated_cover_expects_an_upright_copy(api):
    _, cover = add_cover(images.avif(1280, 720, images.AVIF_ROTATED_HEADER))
    job = open_job(api)
    assert api.save_cover_copy(job["token"], encoded(webp(640, 1138)))["success"]
    assert copy_of(cover).exists()


def test_copy_of_a_replaced_cover_is_dropped(api):
    game_id, cover = add_cover()
    job = open_job(api, game_id)
    png = cover.with_name("new.png")
    _ = png.write_bytes(images.picture(100, 100))
    assert api.set_game_cover_file(game_id, str(png))["success"]
    assert not cover.exists()
    _ = api.save_cover_copy(job["token"], encoded(webp()))
    assert not copy_of(cover).exists()


def test_a_full_disk_is_an_answer_not_an_exception(api, monkeypatch):
    _ = add_cover()
    job = open_job(api)

    def full(_path, _data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cover_cards, "write_atomic", full)
    answer = api.save_cover_copy(job["token"], encoded(webp()))
    assert answer["success"] is False


def test_the_bridge_gives_no_job_while_a_game_runs(api, monkeypatch):
    _ = add_cover()
    api.cover_cards.queue_page_copies()
    monkeypatch.setattr(api.launcher, "get_running_games", lambda: [1])
    assert api.get_cover_copy_job([]) == {"success": True, "job": None}
    monkeypatch.setattr(api.launcher, "get_running_games", lambda: [])
    assert api.get_cover_copy_job([])["job"]


def test_event_reaches_the_page(api, posted_events):
    _ = add_cover()
    api.window = object()
    api.cover_cards.queue_page_copies()
    assert posted_events == [("wlib-cover-copies", None)]


def test_shown_cover_names_prefers_the_local_cover():
    first, cached = add_cover(cache=True)
    second, local = add_cover()
    bare = database.add_game("bare", "/g/bare")
    assert database.shown_cover_names([second, bare, 999, first]) == [
        local.name,
        cached.name,
    ]
    database.set_game_local_cover(first, "b" * 32 + ".png")
    assert database.shown_cover_names([first]) == ["b" * 32 + ".png"]
    assert database.shown_cover_names([]) == []
