# SPDX-License-Identifier: GPL-3.0-or-later
import os

import pytest

from core.archive_install import match_browser_downloads, read_download_folder
from core.database import init_db, update_setting
from core.downloads.queue import ATTENTION, READY, DownloadQueue, QueueJob
from core.downloads.workers import BrowserWorker

NOW = 1_000_000.0


@pytest.fixture(autouse=True)
def browser_download_folder(tmp_path):
    init_db()
    update_setting("downloads_folder", str(tmp_path))


@pytest.mark.parametrize(
    ("title", "files", "expected_key", "expected_name"),
    [
        ("Wanted", [("Wanted-1.0-pc.zip", 20)], "found_path", "Wanted-1.0-pc.zip"),
        ("Wanted", [("Wanted-0.9.zip", 172800)], "", ""),
        ("Wanted", [("Wanted-1.0.zip", 4)], "", ""),
        ("Wanted", [("Wanted-1.0.zip.crdownload", 25)], "", ""),
        ("Wanted", [("Wanted-1.0.zip", 25), ("Wanted-1.0.zip.part", 24)], "", ""),
        (
            "Wanted",
            [("Wanted-1.0.part1.rar", 25), ("Wanted-1.0.part2.rar", 20)],
            "found_path",
            "Wanted-1.0.part1.rar",
        ),
        ("Wanted", [("Wanted-1.0.part1.rar", 25)], "", ""),
        (
            "Summertime Saga",
            [("SummertimeSaga-21.0-pc.zip", 20)],
            "found_path",
            "SummertimeSaga-21.0-pc.zip",
        ),
        (
            "The Fall of Grace: Chapter Two",
            [("Fall-of-Grace-Chapter-Two-0.5.zip", 20)],
            "found_path",
            "Fall-of-Grace-Chapter-Two-0.5.zip",
        ),
        ("The Fall of Grace", [("TFoG-0.5.zip", 20)], "asked_path", "TFoG-0.5.zip"),
        (
            "Wanted",
            [("Wanted-1.0-pc.zip", 25), ("Wanted-1.0-linux.zip", 20)],
            "asked_path",
            "Wanted-1.0-linux.zip",
        ),
        ("Wanted", [("Else.zip", 20), ("Other.tar.gz", 25)], "", ""),
    ],
)
def test_match_browser_downloads(tmp_path, title, files, expected_key, expected_name):
    for index, (name, age) in enumerate(files):
        path = tmp_path / name
        path.write_bytes(b"x" * (32 - index))
        os.utime(path, (NOW - age, NOW - age))
    row = QueueJob("wanted", "browser", 1, title=title, source={"opened_at": NOW})
    reading = read_download_folder(now=NOW)
    result = match_browser_downloads(reading, [row])[row.id]
    if expected_key:
        assert result[expected_key] == str(tmp_path / expected_name)
    else:
        assert result == row.source


def test_browser_match_skips_rejected_and_owned_archives(tmp_path):
    path = tmp_path / "TFoG-0.5.zip"
    path.write_bytes(b"archive")
    os.utime(path, (NOW - 20, NOW - 20))
    reading = read_download_folder(now=NOW)
    first = QueueJob("first", "browser", 1, title="The Fall of Grace", created_at=NOW)
    second = QueueJob("second", "browser", 2, title="The Fall of Grace", created_at=NOW)
    results = match_browser_downloads(reading, [first, second])
    assert results[first.id]["asked_path"] == str(path)
    assert results[second.id] == second.source

    first.source = {"rejected": [reading.archives[0].key]}
    assert match_browser_downloads(reading, [first])[first.id] == first.source
    second.source = {"found_path": str(path)}
    first.source = {}
    assert match_browser_downloads(reading, [first, second])[first.id] == first.source


def test_clear_match_of_a_later_row_wins_over_an_earlier_ask(tmp_path):
    path = tmp_path / "Bar-1.0.zip"
    path.write_bytes(b"archive")
    os.utime(path, (NOW - 20, NOW - 20))
    reading = read_download_folder(now=NOW)
    first = QueueJob("first", "browser", 1, title="Foo", source={"opened_at": NOW})
    second = QueueJob("second", "browser", 2, title="Bar", source={"opened_at": NOW})

    results = match_browser_downloads(reading, [first, second])
    assert results[second.id]["found_path"] == str(path)
    assert results[first.id] == first.source

    # A row that already asks about the file gives it up to the clear match.
    first.source = {
        "opened_at": NOW,
        "asked_path": str(path),
        "asked_size": reading.archives[0].size,
        "asked_mtime": reading.archives[0].mtime,
    }
    results = match_browser_downloads(reading, [first, second])
    assert results[second.id]["found_path"] == str(path)
    assert "asked_path" not in results[first.id]


def _scan(queue, now):
    reading = read_download_folder(now=now)
    return queue.refresh_browser_rows(
        lambda rows: match_browser_downloads(reading, rows)
    )


def test_browser_expiry_counts_from_open_across_restart():
    clock = NOW
    queue = DownloadQueue([BrowserWorker()], clock=lambda: clock, run_thread=False)
    row = queue.add("browser", 1, "Wanted", "1.0", {})
    clock += 7 * 86400 - 1
    restored = DownloadQueue([BrowserWorker()], clock=lambda: clock, run_thread=False)
    restored.load()
    _scan(restored, clock)
    job = restored.get(row.id)
    assert job is not None and job.state == ATTENTION
    assert job.details["stage"] == "waiting_file"
    clock += 1
    _scan(restored, clock)
    assert job.error_code == "no_file"
    assert job.retry_at is None


@pytest.mark.parametrize("change", ["move", "replace", "newer_download"])
def test_ready_browser_row_reacts_to_vanished_file(tmp_path, change):
    clock = NOW
    queue = DownloadQueue([BrowserWorker()], clock=lambda: clock, run_thread=False)
    row = queue.add("browser", 1, "Wanted", "1.0", {})
    archive = tmp_path / "Wanted-1.0.zip"
    archive.write_bytes(b"archive")
    os.utime(archive, (NOW - 20, NOW - 20))
    _scan(queue, clock)
    assert row.state == READY
    clock += 86400

    if change == "replace":
        archive.write_bytes(b"replacement")
    else:
        archive.rename(tmp_path / "moved.zip")
    if change == "newer_download":
        newer = queue.add("browser", 1, "Wanted", "2.0", {})
        _scan(queue, clock)
        assert queue.jobs() == [newer]
        assert newer.state == ATTENTION
    else:
        _scan(queue, clock)
        assert row.state == ATTENTION
        assert row.details["stage"] == "waiting_file"
        assert row.source["opened_at"] == clock


@pytest.mark.parametrize(
    ("name", "asked"),
    [
        # The game's own build, often its update, is not a mod row's guess.
        ("Wanted-1.1-pc.zip", False),
        ("Wanted.zip", False),
        # Any other single new file is still asked about.
        ("Wanted-Uncensor.zip", True),
        ("Something-1.0.zip", True),
    ],
)
def test_mod_row_does_not_ask_about_the_game_build(tmp_path, name, asked):
    path = tmp_path / name
    path.write_bytes(b"archive")
    os.utime(path, (NOW - 20, NOW - 20))
    row = QueueJob(
        "mod",
        "browser",
        1,
        title="Wanted",
        source={"opened_at": NOW, "purpose": "mod", "label": "Mod"},
    )
    result = match_browser_downloads(read_download_folder(now=NOW), [row])[row.id]
    if asked:
        assert result["asked_path"] == str(path)
    else:
        assert result == row.source


# --- Rows of parts ------------------------------------------------------------


def _season_rows(*seasons, order=1):
    rows = [
        QueueJob(
            season,
            "browser",
            1,
            title="Projekt: Passion",
            created_at=NOW + index,
            source={"opened_at": NOW, "game_part": season},
        )
        for index, season in enumerate(seasons)
    ]
    return rows[::order]


def _new_file(folder, name, age=20):
    path = folder / name
    path.write_bytes(name.encode())
    os.utime(path, (NOW - age, NOW - age))
    return str(path)


def _match(rows):
    return match_browser_downloads(read_download_folder(now=NOW), rows)


@pytest.mark.parametrize("order", [1, -1])
def test_two_seasons_wait_and_one_arrives(tmp_path, order):
    path = _new_file(tmp_path, "ProjektPassion-S2-pc.zip")
    rows = _season_rows("Season 1", "Season 2", order=order)
    results = _match(rows)
    assert results["Season 2"]["found_path"] == path
    assert "asked_path" not in results["Season 1"]
    assert "found_path" not in results["Season 1"]


def test_one_season_never_takes_the_file_of_another(tmp_path):
    _new_file(tmp_path, "ProjektPassion-S2-pc.zip")
    (row,) = _season_rows("Season 1")
    assert _match([row])["Season 1"] == row.source


def test_one_season_alone_takes_a_file_that_names_no_part(tmp_path):
    path = _new_file(tmp_path, "ProjektPassion-pc.zip")
    assert _match(_season_rows("Season 1"))["Season 1"]["found_path"] == path


@pytest.mark.parametrize("order", [1, -1])
def test_a_file_without_a_part_asks_the_oldest_row_then_the_next(tmp_path, order):
    path = _new_file(tmp_path, "ProjektPassion-pc.zip")
    _new_file(tmp_path, "Something-else.zip", age=10)
    rows = _season_rows("Season 1", "Season 2", order=order)
    results = _match(rows)
    assert results["Season 1"]["asked_path"] == path
    assert "found_path" not in results["Season 2"]
    assert results["Season 2"].get("asked_path") != path

    key = next(
        archive.key
        for archive in read_download_folder(now=NOW).archives
        if archive.path == path
    )
    first = next(row for row in rows if row.id == "Season 1")
    first.source = {**first.source, "rejected": [key]}
    results = _match(rows)
    assert results["Season 2"]["asked_path"] == path
    assert results["Season 1"].get("asked_path") != path


def test_a_part_without_a_number_matches_by_its_name(tmp_path):
    path = _new_file(tmp_path, "ProjektPassion-KollegeDays-pc.zip")
    results = _match(_season_rows("Season 1", "Kollege Days"))
    assert results["Kollege Days"]["found_path"] == path
    assert "asked_path" not in results["Season 1"]


def test_ready_rows_of_two_parts_do_not_replace_each_other(tmp_path):
    clock = NOW
    queue = DownloadQueue([BrowserWorker()], clock=lambda: clock, run_thread=False)
    one = queue.add("browser", 1, "Wanted", "1", {"game_part": "Season 1"})
    path = _new_file(tmp_path, "Wanted-S1.zip")
    _scan(queue, clock)
    assert one.state == READY
    two = queue.add("browser", 1, "Wanted", "1", {"game_part": "Season 2"})
    os.remove(path)
    _scan(queue, clock)
    assert queue.jobs() == [one, two]
    assert one.state == ATTENTION
