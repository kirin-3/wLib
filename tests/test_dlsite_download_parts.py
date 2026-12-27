# SPDX-License-Identifier: GPL-3.0-or-later
"""Job isolation for DLsite volumes, using real transfers without sockets."""

from __future__ import annotations

import io
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from core.archive_volumes import volume_set
from core.downloads.hosts import dlsite
from core.downloads.manager import DONE, FAILED, STOPPED, DownloadManager
from core.downloads.pacing import SpeedLimiter
from core.downloads.queue import PAUSED, READY, RUNNING, QueueJob
from core.downloads.transfer import FileInfo, resume_part_name
from core.downloads.workers import HostWorker

WORKNO = "RJ01609862"


class _Parts:
    def __init__(self) -> None:
        self.files = [
            (f"{WORKNO}.part1.exe", b"MZ" + b"A" * 298),
            (f"{WORKNO}.part2.rar", b"Rar!\x1a\x07\x01\x00" + b"B" * 292),
            (f"{WORKNO}.part3.rar", b"Rar!\x1a\x07\x01\x00" + b"C" * 112),
        ]
        self.ranges: list[tuple[int, int]] = []
        self.opened: list[int] = []
        self.pause: Callable[[], None] | None = None

    def probe(self, url: str, workno: str, index: int) -> FileInfo:
        _ = url, workno
        name, data = self.files[index]
        pause = self.pause if index == 1 else None

        class Stream(io.BytesIO):
            def read(self, size: int | None = -1, /) -> bytes:
                result = super().read(size)
                if pause is not None:
                    pause()
                return result

        def stream() -> io.BytesIO:
            self.opened.append(index)
            return Stream(data)

        def resume(offset: int) -> io.BytesIO:
            self.ranges.append((index, offset))
            return io.BytesIO(data[offset:])

        return FileInfo(
            name,
            len(data),
            stream,
            resume_factory=resume,
            resume_key=f"dlsite:{WORKNO}:{index}",
        )


def _resolve(
    progress: Callable[[str], None], cancel: threading.Event
) -> dict[str, object]:
    _ = progress, cancel
    urls = [f"https://www.dlsite.com/parts/{n}" for n in range(3)]
    return {"ok": True, "url": urls[0], "parts": urls, "workno": WORKNO}


def _wait(manager: DownloadManager, job_id: str) -> dict[str, object]:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        snapshot = manager.snapshot(job_id) or {}
        if snapshot.get("outcome") in (DONE, FAILED, STOPPED) and not manager.busy(
            job_id
        ):
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"download did not stop: {manager.snapshot(job_id)}")


@pytest.mark.parametrize("previous_job", ["", "old-job"])
def test_update_does_not_reuse_an_earlier_releases_parts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, previous_job: str
) -> None:
    parts = _Parts()
    monkeypatch.setattr(dlsite, "probe", parts.probe)
    old_parts = list(parts.files)
    prefix = f"{previous_job}-" if previous_job else ""
    for name, data in old_parts:
        (tmp_path / f"{prefix}{name}").write_bytes(data)
    # A stale partial also has the same work number, part number and size.
    info = parts.probe("", WORKNO, 1)
    if previous_job:
        info.resume_key = f"{previous_job}:{info.resume_key}"
    partial = tmp_path / resume_part_name(info)
    partial.write_bytes(old_parts[1][1][:100])
    parts.files = [
        (name, data[:8] + b"U" * (len(data) - 8)) for name, data in old_parts
    ]
    name, data = parts.files[-1]
    parts.files[-1] = (name, data[:-10])

    manager = DownloadManager(SpeedLimiter())
    manager.add("update-job", 1, "dlsite", directory=tmp_path)
    manager.run("update-job", _resolve)
    snapshot = _wait(manager, "update-job")
    assert snapshot["outcome"] == DONE, snapshot
    paths = [Path(p) for p in cast(list[str], snapshot["archive_parts"])]
    assert [p.read_bytes() for p in paths] == [data for _, data in parts.files]
    assert snapshot["archive_path"] == str(paths[0])
    volumes = volume_set(str(snapshot["archive_path"]))
    assert volumes is not None and volumes.complete
    assert volumes.parts == tuple(str(p) for p in paths)
    for name, data in old_parts:
        assert (tmp_path / f"{prefix}{name}").read_bytes() == data
    assert partial.read_bytes() == old_parts[1][1][:100]
    assert not parts.ranges
    # The install dialog receives the same first volume after queue persistence.
    job = QueueJob(
        "update-job",
        "host",
        1,
        state=READY,
        source={"host": "dlsite", "staging_root": str(tmp_path)},
    )
    assert HostWorker(manager).snapshot(job).details["archive_path"] == str(paths[0])
    saved = QueueJob.from_row(job.row())
    restored = HostWorker(DownloadManager(SpeedLimiter()))
    assert restored.restore(saved)
    assert restored.snapshot(saved).details["archive_path"] == str(paths[0])


def test_same_job_reuses_completed_and_partial_volumes_after_restart(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    parts = _Parts()
    parts.files[1] = (parts.files[1][0], parts.files[1][1] + b"B" * 2_000_000)
    monkeypatch.setattr(dlsite, "probe", parts.probe)
    manager = DownloadManager(SpeedLimiter())
    manager.add("same-job", 1, "dlsite", directory=tmp_path)

    def pause() -> None:
        assert manager.pause("same-job")

    parts.pause = pause
    manager.run("same-job", _resolve)
    paused = _wait(manager, "same-job")
    assert paused["stage"] == "paused", paused
    first = tmp_path / f"same-job-{parts.files[0][0]}"
    assert first.read_bytes() == parts.files[0][1]
    partial = tmp_path / str(paused["part_name"])
    offset = partial.stat().st_size
    assert 0 < offset < len(parts.files[1][1])

    parts.pause = None
    parts.opened.clear()
    restarted = DownloadManager(SpeedLimiter())
    restarted.add("same-job", 1, "dlsite", directory=tmp_path)
    restarted.run("same-job", _resolve)
    done = _wait(restarted, "same-job")
    assert done["outcome"] == DONE, done
    assert 0 not in parts.opened, "completed part must not be downloaded again"
    assert parts.ranges == [(1, offset)]
    assert done["archive_path"] == str(first)
    for path, (_, data) in zip(
        cast(list[str], done["archive_parts"]), parts.files, strict=True
    ):
        assert Path(path).read_bytes() == data
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("how", ["paused", "running", "restarted", "replaced"])
def test_remove_deletes_the_finished_parts_of_this_download_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, how: str
) -> None:
    parts = _Parts()
    parts.files[1] = (parts.files[1][0], parts.files[1][1] + b"B" * 2_000_000)
    monkeypatch.setattr(dlsite, "probe", parts.probe)
    reading, go_on = threading.Event(), threading.Event()

    def hold() -> None:
        reading.set()
        assert go_on.wait(5)

    parts.pause = hold
    # A finished download of the same work, and one that another job started.
    others = {"ready-RJ01.part1.exe", "job2-RJ01.part1.exe", "Game.zip"}
    for name in others:
        (tmp_path / name).write_bytes(b"MZ")

    manager = DownloadManager(SpeedLimiter())
    worker = HostWorker(manager)
    job = QueueJob(
        "job",
        "host",
        1,
        state=RUNNING,
        source={"host": "dlsite", "staging_root": str(tmp_path)},
    )
    manager.add("job", 1, "dlsite", directory=tmp_path)
    manager.run("job", _resolve)
    assert reading.wait(5)
    assert (tmp_path / f"job-{parts.files[0][0]}").is_file()
    thread = manager._jobs["job"].thread  # pyright: ignore[reportPrivateUsage]
    assert thread is not None
    if how != "running":
        assert manager.pause("job")
        go_on.set()
        thread.join(5)
        job.state = PAUSED
        _ = worker.snapshot(job)
        assert list(tmp_path.glob("resume-*.part"))
    if how == "restarted":
        worker = HostWorker(DownloadManager(SpeedLimiter()))
        assert worker.restore(job)
    worker.remove(job, keep_partial=how == "replaced")
    go_on.set()
    thread.join(5)
    assert {path.name for path in tmp_path.iterdir()} == others


def test_the_speed_of_a_resumed_download_leaves_out_its_pause(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(dlsite, "probe", _Parts().probe)
    manager = DownloadManager(SpeedLimiter())
    manager.add("job", 1, "dlsite", directory=tmp_path)
    samples = manager._jobs["job"].samples  # pyright: ignore[reportPrivateUsage]
    resumed = time.monotonic()
    samples.append((resumed - 600, 100))
    manager.run("job", _resolve)
    assert _wait(manager, "job")["outcome"] == DONE
    assert samples[0][0] >= resumed


@pytest.mark.parametrize(
    ("partial_size", "free_bytes", "needed"),
    [(270, 40, None), (270, 39, 40), (300, 10, None), (301, 40, 310), (0, 40, 310)],
)
def test_parts_disk_check_counts_only_remaining_resumable_bytes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    partial_size: int,
    free_bytes: int,
    needed: int | None,
) -> None:
    parts = _Parts()
    monkeypatch.setattr(dlsite, "probe", parts.probe)
    # The first volume is published; both other volumes can have partial bytes.
    (tmp_path / f"same-job-{parts.files[0][0]}").write_bytes(parts.files[0][1])
    for index, offset in ((1, partial_size), (2, 110)):
        if not offset:
            continue
        info = parts.probe("", WORKNO, index)
        info.resume_key = f"same-job:{info.resume_key}"
        data = parts.files[index][1]
        (tmp_path / resume_part_name(info)).write_bytes(
            data[:offset] + b"X" * max(0, offset - len(data))
        )
    usage = shutil.disk_usage(tmp_path)._replace(free=free_bytes)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage)

    manager = DownloadManager(SpeedLimiter())
    manager.add("same-job", 1, "dlsite", directory=tmp_path)
    manager.run("same-job", _resolve)
    snapshot = _wait(manager, "same-job")
    if needed is not None:
        assert snapshot["outcome"] == FAILED, snapshot
        assert snapshot["error"] == f"Not enough disk space: {needed} bytes needed"
        assert not parts.opened and not parts.ranges
        return

    assert snapshot["outcome"] == DONE, snapshot
    assert not parts.opened
    assert parts.ranges == [(1, partial_size), (2, 110)]
    for path, (_, data) in zip(
        cast(list[str], snapshot["archive_parts"]), parts.files, strict=True
    ):
        assert Path(path).read_bytes() == data


def _run_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, files: list[tuple[str, bytes]]
) -> tuple[_Parts, dict[str, object]]:
    parts = _Parts()
    parts.files = files
    monkeypatch.setattr(dlsite, "probe", parts.probe)

    def resolve(
        progress: Callable[[str], None], cancel: threading.Event
    ) -> dict[str, object]:
        _ = progress, cancel
        urls = [f"https://www.dlsite.com/parts/{n}" for n in range(len(files))]
        return {"ok": True, "url": urls[0], "parts": urls, "workno": WORKNO}

    manager = DownloadManager(SpeedLimiter())
    manager.add("job", 1, "dlsite", directory=tmp_path)
    manager.run("job", resolve)
    return parts, _wait(manager, "job")


def test_a_work_that_is_one_program(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _parts, done = _run_files(monkeypatch, tmp_path, [("RJ01.exe", b"MZ" + b"a" * 90)])
    assert done["outcome"] == DONE, done
    assert done["archive_path"] == str(tmp_path / "job-RJ01.exe")


def test_a_work_of_one_file_of_another_type(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    parts, failed = _run_files(monkeypatch, tmp_path, [("RJ01.pdf", b"%PDF")])
    assert failed["error"] == "File type not supported: wLib cannot install .pdf files"
    assert not parts.opened


@pytest.mark.parametrize("other", ["Manual.pdf", "Bonus.zip"])
def test_a_work_with_a_program_among_separate_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, other: str
) -> None:
    parts, failed = _run_files(
        monkeypatch, tmp_path, [("RJ01.exe", b"MZ" + b"a" * 90), (other, b"x" * 50)]
    )
    assert failed["outcome"] == FAILED
    assert "cannot install this work from separate files" in str(failed["error"])
    assert not parts.opened and list(tmp_path.iterdir()) == []
