# SPDX-License-Identifier: GPL-3.0-or-later
"""The real torrent helper process, run against local private torrents (no peers)."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import libtorrent as lt
import pytest

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

REPO = Path(__file__).resolve().parent.parent
PASSKEY = "PASSKEY1234567890"
TRACKER = f"http://127.0.0.1:9/announce/{PASSKEY}?k=SECRETQUERY"


def make_torrent(
    folder: Path,
    payload: bytes = b"x" * 200_000,
    with_data: bool = False,
    piece_size: int = 16384,
) -> bytes:
    """A private single-file torrent in `folder`; returns the .torrent bytes."""
    source = folder / "src"
    source.mkdir(parents=True)
    (source / "game.bin").write_bytes(payload)
    storage = lt.file_storage()
    lt.add_files(storage, str(source / "game.bin"))
    creator = lt.create_torrent(storage, piece_size=piece_size)
    creator.set_priv(True)
    creator.add_tracker(TRACKER)
    lt.set_piece_hashes(creator, str(source))
    meta = lt.bencode(creator.generate())
    (folder / "meta.torrent").write_bytes(meta)
    if with_data:
        data = folder / "data"
        data.mkdir()
        (data / "game.bin").write_bytes(payload)
    return meta


class Helper:
    def __init__(self, tmp_path: Path) -> None:
        env = {**os.environ, "WLIB_DATA_DIR": str(tmp_path / "appdata")}
        self.proc = subprocess.Popen(
            [sys.executable, str(REPO / "main.py"), "--torrent-helper"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=env,
            cwd=str(REPO),
        )
        self.events: list[dict] = []

    def send(self, **command) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(command) + "\n")
        self.proc.stdin.flush()

    def read_until(self, predicate, timeout: float = 20.0) -> dict:
        assert self.proc.stdout is not None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                break
            event = json.loads(line)
            self.events.append(event)
            if predicate(event):
                return event
        raise AssertionError(f"event not seen; got {self.events[-5:]}")

    def close(self) -> int:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.close()
        code = self.proc.wait(timeout=20)
        self.proc.stdout.close()
        return code


@pytest.fixture
def helper(tmp_path):
    h = Helper(tmp_path)
    h.send(cmd="hello", download_kib=0, upload_kib=0, port_mapping=False)
    h.read_until(lambda e: e["event"] == "ready")
    yield h
    if h.proc.poll() is None:
        h.proc.kill()
        h.proc.wait()


def _status_of(h: Helper, job: str, predicate=lambda t: True) -> dict:
    event = h.read_until(
        lambda e: (
            e["event"] == "status"
            and any(t["id"] == job and predicate(t) for t in e["torrents"])
        )
    )
    return next(t for t in event["torrents"] if t["id"] == job)


def test_status_pause_resume_limits_remove(helper, tmp_path):
    folder = tmp_path / "t1"
    make_torrent(folder)
    helper.send(cmd="add", id="j1", dir=str(folder), paused=False)
    first = _status_of(helper, "j1")
    assert (
        first["size"] == 200_000 and first["finished"] is False and first["peers"] == 0
    )
    assert "announce" not in first["tracker"]
    helper.send(cmd="pause", id="j1")
    assert _status_of(helper, "j1", lambda t: t["paused"])["state"] == "paused"
    helper.send(cmd="resume", id="j1")
    assert _status_of(helper, "j1", lambda t: not t["paused"])["state"] in (
        "downloading",
        "checking",
    )
    helper.send(cmd="set_limits", download_kib=100, upload_kib=50)
    helper.send(cmd="remove", id="j1")
    helper.read_until(lambda e: e["event"] == "removed" and e["id"] == "j1")
    helper.send(cmd="shutdown")
    helper.read_until(lambda e: e["event"] == "bye")
    assert helper.proc.wait(timeout=20) == 0


def test_status_events_come_at_most_once_a_second(helper, tmp_path):
    folder = tmp_path / "t2"
    make_torrent(folder)
    helper.send(cmd="add", id="j", dir=str(folder), paused=False)
    start = time.monotonic()
    for _ in range(3):
        helper.read_until(lambda e: e["event"] == "status")
    assert time.monotonic() - start >= 1.5


def test_existing_data_finishes_and_seeds(helper, tmp_path):
    folder = tmp_path / "t3"
    make_torrent(folder, with_data=True)
    helper.send(cmd="add", id="j", dir=str(folder), paused=False)
    helper.read_until(lambda e: e["event"] == "finished" and e["id"] == "j")
    done = _status_of(helper, "j", lambda t: t["finished"])
    assert done["state"] == "seeding" and done["progress"] == 1.0
    helper.send(cmd="stop_seeding", id="j")
    helper.read_until(lambda e: e["event"] == "stopped")


def test_unsafe_paths_refused(helper, tmp_path):
    for index, path in enumerate([["..", "evil.txt"], ["sub", "..", "x"], ["a\\b"]]):
        folder = tmp_path / f"bad{index}"
        folder.mkdir()
        info = {
            "name": "pack",
            "piece length": 16384,
            "pieces": b"\0" * 20,
            "private": 1,
            "files": [{"length": 5, "path": path}],
        }
        (folder / "meta.torrent").write_bytes(
            lt.bencode({"info": info, "announce": TRACKER})
        )
        helper.send(cmd="add", id=f"b{index}", dir=str(folder), paused=False)
        event = helper.read_until(
            lambda e, index=index: e["event"] == "error" and e.get("id") == f"b{index}"
        )
        assert event["code"] == "unsafe_paths"
    assert not (tmp_path / "evil.txt").exists()


def test_absolute_name_refused(helper, tmp_path):
    folder = tmp_path / "abs"
    folder.mkdir()
    info = {"name": "/etc", "piece length": 16384, "pieces": b"\0" * 20, "length": 5}
    (folder / "meta.torrent").write_bytes(lt.bencode({"info": info}))
    helper.send(cmd="add", id="a", dir=str(folder), paused=False)
    assert helper.read_until(lambda e: e["event"] == "error")["code"] == "unsafe_paths"


def test_no_event_carries_the_announce_url(helper, tmp_path):
    folder = tmp_path / "t4"
    make_torrent(folder)
    helper.send(cmd="add", id="j", dir=str(folder), paused=False)
    for _ in range(3):
        helper.read_until(lambda e: e["event"] == "status")
    helper.send(cmd="add", id="bad", dir=str(tmp_path / "missing"), paused=False)
    helper.read_until(lambda e: e["event"] == "error")
    blob = json.dumps(helper.events)
    for needle in (PASSKEY, "SECRETQUERY", "/announce"):
        assert needle not in blob


def test_commands_before_hello_are_refused(tmp_path):
    h = Helper(tmp_path)
    try:
        h.send(cmd="pause", id="x")
        assert h.read_until(lambda e: e["event"] == "error")["message"] == "Bad command"
        assert h.close() == 0
    finally:
        if h.proc.poll() is None:
            h.proc.kill()
            h.proc.wait()


def test_redact_tracker():
    from core.downloads.torrent_helper import redact_tracker

    assert redact_tracker(TRACKER) == "http://127.0.0.1"
    assert redact_tracker("https://t.example/announce?passkey=1") == "https://t.example"
    assert redact_tracker("garbage") == ""


def test_ready_reports_the_listen_port(tmp_path):
    h = Helper(tmp_path)
    try:
        h.send(cmd="hello")
        ready = h.read_until(lambda e: e["event"] == "ready")
        assert isinstance(ready["port"], int) and ready["port"] > 0
        assert h.close() == 0
    finally:
        if h.proc.poll() is None:
            h.proc.kill()
            h.proc.wait()


def _seeder(folder: Path, meta: bytes, payload_dir: Path, upload_kib: int):
    session = lt.session(
        {
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "listen_interfaces": "127.0.0.1:0",
            "ignore_limits_on_local_network": False,
            "upload_rate_limit": upload_kib * 1024,
        },
        0,
    )
    params = lt.add_torrent_params()
    params.ti = lt.torrent_info(meta)
    params.save_path = str(payload_dir)
    handle = session.add_torrent(params)
    deadline = time.monotonic() + 20
    while not handle.status().is_seeding and time.monotonic() < deadline:
        time.sleep(0.1)
    assert handle.status().is_seeding
    return session, handle


@pytest.mark.slow
def test_resume_does_not_redownload_finished_pieces(tmp_path):
    size = 4 * 1024 * 1024
    folder = tmp_path / "dl"
    meta = make_torrent(folder, payload=os.urandom(size))
    seeder, seed_handle = _seeder(folder, meta, folder / "src", upload_kib=600)

    def start() -> Helper:
        h = Helper(tmp_path)
        h.send(cmd="hello")
        ready = h.read_until(lambda e: e["event"] == "ready")
        h.send(cmd="add", id="j", dir=str(folder), paused=False)
        port = ready["port"]

        # A dial that lands before the helper has added the torrent is
        # dropped (seen on Windows), so dial again on every status until
        # the seeder is connected.
        def connected(t: dict) -> bool:
            if t["peers"] or t["seeds"]:
                return True
            seed_handle.connect_peer(("127.0.0.1", port))
            return False

        _status_of(h, "j", connected)
        return h

    first = start()
    try:
        _status_of(first, "j", lambda t: 0.35 <= t["progress"] < 0.9)
        first.send(cmd="pause", id="j")
        first.read_until(lambda e: e["event"] == "saved")
        first.send(cmd="shutdown")
        first.read_until(lambda e: e["event"] == "bye")
        first.proc.wait(timeout=20)
    finally:
        if first.proc.poll() is None:
            first.proc.kill()
    assert (folder / "resume.dat").is_file()

    second = start()
    try:
        resumed = _status_of(second, "j", lambda t: t["progress"] >= 0.3)
        assert resumed["progress"] >= 0.3
        second.send(cmd="resume", id="j")
        second.read_until(lambda e: e["event"] == "finished", timeout=60)
        assert (folder / "data" / "game.bin").stat().st_size == size
        assert seed_handle.status().all_time_upload < size * 1.2
    finally:
        second.proc.kill()
        second.proc.wait()


def test_stdin_eof_saves_resume_data_and_exits(helper, tmp_path):
    folder = tmp_path / "eof"
    make_torrent(folder, with_data=True)
    helper.send(cmd="add", id="j", dir=str(folder), paused=False)
    helper.read_until(lambda e: e["event"] == "finished")
    (folder / "resume.dat").unlink(missing_ok=True)
    assert helper.close() == 0
    assert (folder / "resume.dat").is_file()


def test_torrent_seeding_survives_folder_change_and_restart_and_cleanup_stays_inside(
    tmp_path, monkeypatch
):
    from core.api import Api
    from core.database import init_db
    from core.downloads import roots, torrents
    from core.downloads.bencode import parse_torrent
    from core.downloads.torrents import LOW_DISK_BYTES, TorrentSupervisor

    init_db()
    api = Api.__new__(Api)
    drive_a = tmp_path / "DriveA"
    drive_b = tmp_path / "DriveB"
    drive_a.mkdir()
    drive_b.mkdir()
    assert api.save_settings({roots.FOLDER_SETTING: str(drive_a)})["success"] is True

    root_a = drive_a / roots.SUBFOLDER
    root_b = drive_b / roots.SUBFOLDER
    user_file = drive_a / "important.txt"
    user_file.write_text("keep", encoding="utf-8")

    fake = str(Path(__file__).with_name("fake_torrent_helper.py"))
    monkeypatch.setattr(torrents.torrent_settings, "seed_mode", lambda: "always")

    def build_sup(mode="complete", free_fn=None):
        env = {
            **os.environ,
            "FAKE_MODE": mode,
            "FAKE_LOG": str(tmp_path / "fake.log"),
            "FAKE_STATE": str(tmp_path / "fake.count"),
        }
        return TorrentSupervisor(
            command=lambda: ([sys.executable, fake], env),
            backoff=(0.05, 0.05, 0.05),
            free_space_fn=free_fn or (lambda _p: 100 * 1024**3),
        )

    def _bencode_torrent(name: str, size: int = 100) -> bytes:
        announce = "http://tracker.example/announce/PASSKEY0123456789"
        return (
            f"d8:announce{len(announce)}:{announce}4:infod6:lengthi{size}e"
            f"4:name{len(name)}:{name}12:piece lengthi16384e6:pieces20:".encode()
            + b"x" * 20
            + b"7:privatei1eee"
        )

    t1 = _bencode_torrent("game-a")
    t2 = _bencode_torrent("game-b")
    h1 = parse_torrent(t1).info_hash
    h2 = parse_torrent(t2).info_hash

    sup1 = build_sup()
    try:
        j1 = sup1.start(1, "Game A", "1.0", 101, lambda: t1)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            snap = sup1.status_for(j1)
            if snap and snap["stage"] == "done" and snap["seed_state"] == "seeding":
                break
            time.sleep(0.02)
        snap1 = sup1.status_for(j1)
        assert snap1 is not None and snap1["seed_state"] == "seeding"
        assert (root_a / "torrents" / h1 / "state.json").is_file()

        # Switch in-app download folder while j1 is seeding.
        assert (
            api.save_settings({roots.FOLDER_SETTING: str(drive_b)})["success"] is True
        )

        # New torrent lands in DriveB's torrent area.
        j2 = sup1.start(2, "Game B", "2.0", 102, lambda: t2)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            snap = sup1.status_for(j2)
            if snap and snap["stage"] == "done" and snap["seed_state"] == "seeding":
                break
            time.sleep(0.02)
        assert (root_b / "torrents" / h2 / "state.json").is_file()
    finally:
        sup1.shutdown()

    # Restart supervisor: both seeding torrents are restored from their own roots.
    sup2 = build_sup()
    try:
        sup2.load()
        orphan = root_a / "torrents" / ("9" * 40)
        orphan.mkdir(parents=True)
        outside_in_root = root_a / "not-a-torrent-folder"
        outside_in_root.mkdir()
        sup2.cleanup()

        assert not orphan.exists()
        assert outside_in_root.is_dir()
        assert user_file.is_file()

        restored_1 = sup2.status_for(j1)
        restored_2 = sup2.status_for(j2)
        assert restored_1 is not None and restored_1["seed_state"] == "seeding"
        assert restored_2 is not None and restored_2["seed_state"] == "seeding"
        assert restored_1["staging_root"] == str(root_a)
        assert restored_2["staging_root"] == str(root_b)
    finally:
        sup2.shutdown()

    # Task 4.2: low-disk old area pauses only its own downloading jobs.
    area_a_id = roots.root_identity(root_a / "torrents")

    def per_area_free(area: Path) -> int:
        if roots.root_identity(area) == area_a_id:
            return LOW_DISK_BYTES - 1
        return 100 * 1024**3

    sup3 = build_sup(mode="hang", free_fn=per_area_free)
    try:
        # Prepare two downloading jobs directly in different areas.
        job_a = torrents._Job(10, "Old", "1.0", 201)  # pyright: ignore[reportPrivateUsage]
        job_a.area = root_a / "torrents"
        job_a.folder = job_a.area / h1
        job_a.stage = "downloading"
        job_a.total = 1000
        job_a.bytes = 100

        job_b = torrents._Job(11, "New", "1.0", 202)  # pyright: ignore[reportPrivateUsage]
        job_b.area = root_b / "torrents"
        job_b.folder = job_b.area / h2
        job_b.stage = "downloading"
        job_b.total = 1000
        job_b.bytes = 100

        sup3._jobs[job_a.id] = job_a  # pyright: ignore[reportPrivateUsage]
        sup3._jobs[job_b.id] = job_b  # pyright: ignore[reportPrivateUsage]
        sup3._check_disk(now=100.0)  # pyright: ignore[reportPrivateUsage]

        assert job_a.paused is True and job_a.auto_paused is True
        assert job_b.paused is False and job_b.auto_paused is False
    finally:
        sup3.shutdown()


@pytest.mark.slow
def test_quitting_in_the_middle_of_a_piece_keeps_its_blocks(tmp_path):
    size = 4 * 1024 * 1024
    folder = tmp_path / "dl"
    # Two pieces, so nearly all progress is inside unfinished ones.
    meta = make_torrent(folder, payload=os.urandom(size), piece_size=2 * 1024 * 1024)
    _session, seed_handle = _seeder(folder, meta, folder / "src", upload_kib=600)

    first = Helper(tmp_path)
    try:
        first.send(cmd="hello")
        port = first.read_until(lambda e: e["event"] == "ready")["port"]
        first.send(cmd="add", id="j", dir=str(folder), paused=False)

        def far_enough(t: dict) -> bool:
            if not (t["peers"] or t["seeds"]):
                seed_handle.connect_peer(("127.0.0.1", port))
            return 0.2 <= t["progress"] < 0.9

        before = _status_of(first, "j", far_enough)
        first.send(cmd="shutdown")
        first.read_until(lambda e: e["event"] == "bye")
        first.proc.wait(timeout=20)
    finally:
        if first.proc.poll() is None:
            first.proc.kill()
            first.proc.wait()

    second = Helper(tmp_path)
    try:
        second.send(cmd="hello")
        second.read_until(lambda e: e["event"] == "ready")
        second.send(cmd="add", id="j", dir=str(folder), paused=True)
        after = _status_of(second, "j", lambda t: t["state"] == "paused")
        assert after["downloaded"] >= before["downloaded"]
    finally:
        second.proc.kill()
        second.proc.wait()
