# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from core.api import Api
from core.background import Background
from core.database import (
    GENERAL_SETTINGS_KEYS,
    get_setting,
    init_db,
    update_setting,
)
from core.downloads import roots
from core.library_backup import (
    PATH_SETTINGS_KEYS,
    SECTION_SETTINGS_GENERAL,
    SECTION_SETTINGS_PATHS,
    apply_library_backup,
    build_library_backup,
    build_sync_backup,
)


def _bare_api() -> Api:
    return Api.__new__(Api)


def test_empty_setting_uses_default_root_without_creating():
    init_db()
    assert roots.configured_folder() == ""
    default = roots.DEFAULT_ROOT
    assert roots.current_root() == default
    assert not default.exists()
    assert roots.is_available(default) is True
    assert roots.known_roots() == [default]


def test_set_folder_uses_wlib_subfolder_and_creates_nothing(tmp_path):
    init_db()
    chosen = tmp_path / "games-drive"
    chosen.mkdir()
    update_setting(roots.FOLDER_SETTING, str(chosen))

    expected = Path(os.path.join(str(chosen), roots.SUBFOLDER))
    assert roots.current_root() == expected
    assert not expected.exists()
    assert roots.is_available(expected) is False
    assert roots.torrent_area(expected) == Path(os.path.join(str(expected), "torrents"))
    assert not roots.torrent_area(expected).exists()


def test_forget_unused_keeps_default_current_in_use_and_missing(tmp_path):
    init_db()
    current_base = tmp_path / "current"
    in_use_base = tmp_path / "in-use"
    unused_base = tmp_path / "unused"
    missing_base = tmp_path / "missing"
    for folder in (current_base, in_use_base, unused_base):
        (folder / roots.SUBFOLDER).mkdir(parents=True)

    current_root = roots.root_for_folder(str(current_base))
    in_use_root = roots.root_for_folder(str(in_use_base))
    unused_root = roots.root_for_folder(str(unused_base))
    missing_root = roots.root_for_folder(str(missing_base))

    update_setting(roots.FOLDER_SETTING, str(current_base))
    for item in (
        roots.DEFAULT_ROOT,
        current_root,
        in_use_root,
        unused_root,
        missing_root,
    ):
        roots.remember(item)

    forgotten = roots.forget_unused({in_use_root})
    assert [roots.root_identity(p) for p in forgotten] == [
        roots.root_identity(unused_root)
    ]

    known_ids = {roots.root_identity(p) for p in roots.known_roots()}
    assert roots.root_identity(roots.DEFAULT_ROOT) in known_ids
    assert roots.root_identity(current_root) in known_ids
    assert roots.root_identity(in_use_root) in known_ids
    assert roots.root_identity(missing_root) in known_ids
    assert roots.root_identity(unused_root) not in known_ids


def test_is_inside_known_area_checks_staging_and_torrent(tmp_path):
    init_db()
    chosen = tmp_path / "drive"
    sub = chosen / roots.SUBFOLDER
    torrents = sub / "torrents" / ("a" * 40)
    torrents.mkdir(parents=True)
    roots.remember(sub)

    archive = sub / "game.zip"
    user_file = chosen / "notes.txt"
    torrent_file = torrents / "data" / "game.zip"

    assert roots.is_inside_known_area(archive, "staging") is True
    assert roots.is_inside_known_area(archive, "torrent") is False
    assert roots.is_inside_known_area(torrent_file, "staging") is True
    assert roots.is_inside_known_area(torrent_file, "torrent") is True
    assert roots.is_inside_known_area(user_file, "staging") is False
    assert roots.is_inside_known_area(user_file, "torrent") is False
    assert roots.is_inside_known_area(sub, "staging") is False
    assert roots.is_inside_known_area(sub / "torrents", "torrent") is False


def test_save_settings_validates_and_prepares_in_app_download_folder(tmp_path):
    init_db()
    api = _bare_api()
    library = tmp_path / "Library"
    library.mkdir()
    update_setting("library_folders", json.dumps([str(library)]))
    update_setting("library_folder", str(library))

    # Non-string
    res = api.save_settings({roots.FOLDER_SETTING: 123})
    assert res["success"] is False
    assert res["field"] == roots.FOLDER_SETTING

    # Relative path
    res = api.save_settings({roots.FOLDER_SETTING: "relative/downloads"})
    assert res["success"] is False
    assert "absolute" in str(res["error"]).lower()

    # Non-existent folder
    missing = tmp_path / "does-not-exist"
    res = api.save_settings({roots.FOLDER_SETTING: str(missing)})
    assert res["success"] is False
    assert not (missing / roots.SUBFOLDER).exists()

    # Regular file instead of folder
    a_file = tmp_path / "plain.txt"
    a_file.write_text("hi", encoding="utf-8")
    res = api.save_settings({roots.FOLDER_SETTING: str(a_file)})
    assert res["success"] is False

    # Equal to library folder
    res = api.save_settings({roots.FOLDER_SETTING: str(library)})
    assert res["success"] is False
    assert str(library) in str(res["error"])
    assert not (library / roots.SUBFOLDER).exists()

    # Inside a library folder
    inside_lib = library / "Sub"
    inside_lib.mkdir()
    res = api.save_settings({roots.FOLDER_SETTING: str(inside_lib)})
    assert res["success"] is False
    assert str(library) in str(res["error"])
    assert not (inside_lib / roots.SUBFOLDER).exists()

    # Another invalid field in the same payload must not create the subfolder.
    valid_dir = tmp_path / "FastDrive"
    valid_dir.mkdir()
    res = api.save_settings(
        {
            roots.FOLDER_SETTING: str(valid_dir),
            "save_backup_keep": "not-valid",
        }
    )
    assert res["success"] is False
    assert not (valid_dir / roots.SUBFOLDER).exists()

    # Valid folder: creates `<chosen>/wLib downloads`, saves setting, remembers root.
    res = api.save_settings({roots.FOLDER_SETTING: str(valid_dir)})
    assert res["success"] is True
    expected_root = valid_dir / roots.SUBFOLDER
    assert expected_root.is_dir()
    assert list(expected_root.iterdir()) == []  # probe file removed
    assert get_setting(roots.FOLDER_SETTING) == str(valid_dir)
    assert roots.root_identity(expected_root) in {
        roots.root_identity(p) for p in roots.remembered_roots()
    }

    # Empty value clears the setting back to default.
    res = api.save_settings({roots.FOLDER_SETTING: ""})
    assert res["success"] is True
    assert get_setting(roots.FOLDER_SETTING) == ""
    assert roots.current_root() == roots.DEFAULT_ROOT


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="POSIX chmod read-only check requires non-root POSIX",
)
def test_save_settings_refuses_read_only_folder_and_keeps_old_value(tmp_path):
    init_db()
    api = _bare_api()
    old_dir = tmp_path / "OldDrive"
    old_dir.mkdir()
    assert api.save_settings({roots.FOLDER_SETTING: str(old_dir)})["success"] is True

    readonly = tmp_path / "ReadOnly"
    readonly.mkdir()
    readonly.chmod(0o555)
    try:
        res = api.save_settings({roots.FOLDER_SETTING: str(readonly)})
        assert res["success"] is False
        assert get_setting(roots.FOLDER_SETTING) == str(old_dir)
        assert not (readonly / roots.SUBFOLDER).exists()
    finally:
        readonly.chmod(0o755)


def test_get_settings_reports_in_app_download_folder_and_exists(tmp_path):
    init_db()
    api = _bare_api()
    api._background = Background(api)
    api.launcher = type(
        "L", (), {"get_rpgmaker_linux_runner_status": lambda self, _p: {}}
    )()

    # Default (empty)
    s = api.get_settings()
    assert s["in_app_download_folder"] == ""
    assert s["in_app_download_folder_exists"] is True

    # Configured and available
    drive = tmp_path / "Drive"
    drive.mkdir()
    assert api.save_settings({roots.FOLDER_SETTING: str(drive)})["success"] is True
    s = api.get_settings()
    assert s["in_app_download_folder"] == str(drive)
    assert s["in_app_download_folder_exists"] is True

    # Subfolder removed (e.g. drive unmounted, mount point still exists) -> False
    (drive / roots.SUBFOLDER).rmdir()
    s = api.get_settings()
    assert s["in_app_download_folder"] == str(drive)
    assert s["in_app_download_folder_exists"] is False


def test_download_root_settings_are_device_local(tmp_path):
    init_db()
    assert roots.FOLDER_SETTING not in GENERAL_SETTINGS_KEYS
    assert roots.ROOTS_SETTING not in GENERAL_SETTINGS_KEYS
    assert roots.FOLDER_SETTING not in PATH_SETTINGS_KEYS
    assert roots.ROOTS_SETTING not in PATH_SETTINGS_KEYS

    local_dir = tmp_path / "LocalDrive"
    local_dir.mkdir()
    local_root = roots.root_for_folder(str(local_dir))
    local_root.mkdir()
    update_setting(roots.FOLDER_SETTING, str(local_dir))
    roots.remember(local_root)

    backup = build_library_backup(
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}
    )
    serialized = json.dumps(backup)
    assert roots.FOLDER_SETTING not in serialized
    assert roots.ROOTS_SETTING not in serialized
    assert str(local_dir) not in serialized

    sync = build_sync_backup("2026-11-29T00:00:00Z", "dev-1")
    sync_text = json.dumps(sync)
    assert roots.FOLDER_SETTING not in sync_text
    assert roots.ROOTS_SETTING not in sync_text

    # Importing a backup that somehow contains those keys must not change local values.
    tampered = build_library_backup(
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}
    )
    tampered["settings"]["general"][roots.FOLDER_SETTING] = str(tmp_path / "Other")
    tampered["settings"]["general"][roots.ROOTS_SETTING] = json.dumps(
        [str(tmp_path / "Other" / roots.SUBFOLDER)]
    )
    tampered["settings"]["paths"][roots.FOLDER_SETTING] = str(tmp_path / "Other2")
    tampered["settings"]["paths"][roots.ROOTS_SETTING] = json.dumps(
        [str(tmp_path / "Other2" / roots.SUBFOLDER)]
    )
    apply_library_backup(
        tampered,
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]},
    )
    assert get_setting(roots.FOLDER_SETTING) == str(local_dir)
    assert roots.remembered_roots() == [local_root]


def test_file_host_job_resumes_in_old_root_after_folder_change_and_legacy_restores(
    tmp_path, monkeypatch
):
    import io
    import shutil
    import threading
    import time

    from core.downloads import manager as manager_module
    from core.downloads.manager import DownloadManager
    from core.downloads.pacing import SpeedLimiter
    from core.downloads.queue import DownloadQueue, QueueJob
    from core.downloads.transfer import FileInfo
    from core.downloads.workers import HostContext, HostWorker

    init_db()
    api = _bare_api()
    drive_a = tmp_path / "DriveA"
    drive_b = tmp_path / "DriveB"
    drive_a.mkdir()
    drive_b.mkdir()
    assert api.save_settings({roots.FOLDER_SETTING: str(drive_a)})["success"] is True
    root_a = drive_a / roots.SUBFOLDER
    root_b = drive_b / roots.SUBFOLDER

    payload = b"PK\x03\x04" + b"x" * 200
    gate = threading.Event()
    first_chunk_done = threading.Event()
    offsets: list[int] = []

    class GatedStream(io.BytesIO):
        def __init__(self, data: bytes) -> None:
            super().__init__(data)
            self._first = True

        def read(self, size: int | None = -1) -> bytes:
            if self._first:
                self._first = False
                chunk = super().read(32)
                first_chunk_done.set()
                return chunk
            gate.wait(5)
            return super().read(size)

    def probe(_url: str, **_kwargs: object) -> FileInfo:
        def resume(offset: int) -> io.BytesIO:
            offsets.append(offset)
            return io.BytesIO(payload[offset:])

        return FileInfo(
            "game.zip",
            len(payload),
            lambda: GatedStream(payload),
            resume_factory=resume,
            resume_key="pixeldrain:game1",
        )

    monkeypatch.setattr(manager_module.pixeldrain, "probe", probe)
    mgr = DownloadManager(limiter=SpeedLimiter())
    queue = DownloadQueue([HostWorker(mgr)], run_thread=False)

    def resolve(_progress, _cancel):
        return {"ok": True, "url": "https://pixeldrain.com/u/abc12345"}

    job = queue.add(
        "host",
        1,
        "Game",
        "1.0",
        {
            "label": "Win",
            "section": "",
            "platform": "windows",
            "host": "pixeldrain",
            "part": "",
        },
        HostContext(resolve),
    )
    assert job.source["staging_root"] == str(root_a)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not first_chunk_done.is_set():
        queue.tick()
        time.sleep(0.01)
    assert first_chunk_done.is_set()

    # Pause while partially downloaded, then switch setting to DriveB.
    assert queue.pause(job.id)
    gate.set()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and mgr.busy(job.id):
        time.sleep(0.01)
    assert api.save_settings({roots.FOLDER_SETTING: str(drive_b)})["success"] is True

    # Resuming continues in DriveA (old root), not DriveB.
    assert queue.resume(job.id)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and queue.get(job.id).state != "ready":
        queue.tick()
        time.sleep(0.01)
    finished = queue.get(job.id)
    assert finished is not None and finished.state == "ready"
    assert offsets and offsets[0] >= 32
    assert (root_a / "game.zip").is_file()
    assert not (root_b / "game.zip").exists()

    # Legacy job without staging_root restores from default root.
    default = roots.DEFAULT_ROOT
    default.mkdir(parents=True, exist_ok=True)
    legacy_archive = default / "legacy.zip"
    legacy_archive.write_bytes(b"PK\x03\x04")
    legacy_job = QueueJob(
        id="legacy-job",
        kind="host",
        game_id=2,
        title="Legacy",
        version="0.9",
        state="ready",
        source={"host": "pixeldrain", "archive": "legacy.zip"},
    )
    queue._store.insert(legacy_job.row())  # pyright: ignore[reportPrivateUsage]
    reloaded_mgr = DownloadManager(limiter=SpeedLimiter())
    reloaded_queue = DownloadQueue([HostWorker(reloaded_mgr)], run_thread=False)
    reloaded_queue.load()
    reloaded_queue.refresh()
    restored = reloaded_queue.get("legacy-job")
    assert restored is not None and restored.state == "ready"
    assert restored.details.get("archive_path") == str(legacy_archive)
    _ = shutil


def test_manager_cleanup_and_delete_archive_respect_roots_and_user_files(tmp_path):
    from core.downloads.manager import DownloadManager

    init_db()
    api = _bare_api()
    drive_a = tmp_path / "DriveA"
    drive_b = tmp_path / "DriveB"
    drive_missing = tmp_path / "DriveMissing"
    drive_a.mkdir()
    drive_b.mkdir()
    drive_missing.mkdir()

    assert api.save_settings({roots.FOLDER_SETTING: str(drive_a)})["success"] is True
    assert (
        api.save_settings({roots.FOLDER_SETTING: str(drive_missing)})["success"] is True
    )
    assert api.save_settings({roots.FOLDER_SETTING: str(drive_b)})["success"] is True

    root_a = drive_a / roots.SUBFOLDER
    root_missing = drive_missing / roots.SUBFOLDER
    root_missing.rmdir()  # Simulate unmounted drive

    # User files directly in DriveA (outside wLib downloads) must never be deleted.
    user_part = drive_a / "user.part"
    user_zip = drive_a / "user-old.zip"
    user_part.write_bytes(b"user")
    user_zip.write_bytes(b"PK\x03\x04")
    os.utime(user_zip, (1, 1))

    orphan_part = root_a / "orphan.part"
    kept_part = root_a / "kept.part"
    orphan_part.write_bytes(b"old")
    kept_part.write_bytes(b"keep")

    mgr = DownloadManager()
    assert mgr.delete_archive(str(user_zip)) is False
    assert user_zip.exists()

    mgr.cleanup(keep_parts=["kept.part"])
    assert not orphan_part.exists()
    assert kept_part.exists()
    assert user_part.exists()
    assert user_zip.exists()

    # Archive inside known root can be deleted; archive outside cannot.
    staged = root_a / "staged.zip"
    staged.write_bytes(b"PK\x03\x04")
    assert mgr.delete_archive(str(staged)) is True
    assert not staged.exists()


def test_free_space_checks_use_chosen_drive_when_boot_drive_is_full(
    tmp_path, monkeypatch
):
    import io
    import shutil
    import time
    from collections import namedtuple

    from core.downloads import manager as manager_module
    from core.downloads.manager import DownloadManager
    from core.downloads.pacing import SpeedLimiter
    from core.downloads.queue import DownloadQueue
    from core.downloads.transfer import FileInfo
    from core.downloads.workers import HostContext, HostWorker

    init_db()
    api = _bare_api()
    chosen = tmp_path / "BigDrive"
    chosen.mkdir()
    assert api.save_settings({roots.FOLDER_SETTING: str(chosen)})["success"] is True
    chosen_root = chosen / roots.SUBFOLDER

    Usage = namedtuple("usage", ["total", "used", "free"])
    chosen_id = roots.root_identity(chosen_root)

    def fake_disk_usage(path):
        if roots.root_identity(path) == chosen_id:
            return Usage(200 * 1024**3, 0, 200 * 1024**3)
        return Usage(10 * 1024**3, 10 * 1024**3 - 10, 10)  # Boot drive full (10 B)

    monkeypatch.setattr(shutil, "disk_usage", fake_disk_usage)

    data = b"PK\x03\x04" + b"b" * 1024
    monkeypatch.setattr(
        manager_module.pixeldrain,
        "probe",
        lambda _url, **_: FileInfo("big.zip", len(data), lambda: io.BytesIO(data)),
    )

    mgr = DownloadManager(limiter=SpeedLimiter())
    queue = DownloadQueue([HostWorker(mgr)], run_thread=False)
    job = queue.add(
        "host",
        1,
        "Big Game",
        "1.0",
        {
            "label": "Win",
            "section": "",
            "platform": "windows",
            "host": "pixeldrain",
            "part": "",
        },
        HostContext(
            lambda _p, _c: {"ok": True, "url": "https://pixeldrain.com/u/big12345"}
        ),
    )

    # Queue forecast uses the chosen drive's 200 GiB free space.
    forecast = queue.status()["queue"]["forecast"]
    assert forecast["free"] == 200 * 1024**3
    assert forecast["fits"] is True

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and queue.get(job.id).state != "ready":
        queue.tick()
        time.sleep(0.01)
    assert queue.get(job.id).state == "ready"
    assert (chosen_root / "big.zip").is_file()


def test_torrent_missing_root_holds_job_and_restores_when_back(tmp_path):
    from core.downloads import failures, torrents
    from core.downloads.queue import ATTENTION, PAUSED, DownloadQueue, QueueJob
    from core.downloads.workers import TorrentWorker

    init_db()
    api = _bare_api()
    drive = tmp_path / "Removable"
    drive.mkdir()
    assert api.save_settings({roots.FOLDER_SETTING: str(drive)})["success"] is True
    root = drive / roots.SUBFOLDER
    info_hash = "a" * 40
    folder = root / "torrents" / info_hash
    folder.mkdir(parents=True)
    data_file = folder / "data" / "game.bin"
    data_file.parent.mkdir()
    data_file.write_bytes(b"payload")
    (folder / "state.json").write_text(
        json.dumps(
            {
                "job_id": "t-job-1",
                "game_id": 5,
                "rpdl_id": 77,
                "title": "Removable Game",
                "version": "1.0",
                "info_hash": info_hash,
                "size": 1000,
                "phase": "paused",
                "paused": True,
                "downloaded": 400,
                "updated": 9e12,
            }
        ),
        encoding="utf-8",
    )

    # Save queue job with staging_root pointing at Removable.
    sup_offline = torrents.TorrentSupervisor(
        command=lambda: (["true"], {}), free_space_fn=lambda _p: 10**12
    )
    q1 = DownloadQueue([TorrentWorker(lambda: sup_offline)], run_thread=False)
    saved_job = QueueJob(
        id="t-job-1",
        kind="torrent",
        game_id=5,
        title="Removable Game",
        version="1.0",
        state=PAUSED,
        source={"rpdl_id": 77, "info_hash": info_hash, "staging_root": str(root)},
    )
    q1._store.insert(saved_job.row())  # pyright: ignore[reportPrivateUsage]

    # Simulate drive unplugged (rename folder away).
    stashed = tmp_path / "UnpluggedBackup"
    root.rename(stashed)
    try:
        sup_offline.load()
        sup_offline.cleanup()
        q1.load()

        held = q1.get("t-job-1")
        assert held is not None
        assert held.state == ATTENTION
        assert held.error_code == failures.DOWNLOAD_ROOT_MISSING
        assert held.error_text == roots.MSG_ROOT_MISSING
        # Files and remembered root are untouched.
        assert (stashed / "torrents" / info_hash / "data" / "game.bin").is_file()
        assert roots.root_identity(root) in {
            roots.root_identity(p) for p in roots.known_roots()
        }
    finally:
        sup_offline.shutdown()

    # Drive comes back and wLib restarts: job restores normally as PAUSED.
    stashed.rename(root)
    sup_online = torrents.TorrentSupervisor(
        command=lambda: (["true"], {}), free_space_fn=lambda _p: 10**12
    )
    try:
        sup_online.load()
        q2 = DownloadQueue([TorrentWorker(lambda: sup_online)], run_thread=False)
        q2.load()
        restored = q2.get("t-job-1")
        assert restored is not None
        assert restored.state == PAUSED
        assert restored.error_code == ""
    finally:
        sup_online.shutdown()


def test_install_from_torrent_folder_in_custom_root(tmp_path):
    from core import archive_install as ai
    from core.downloads.manager import DownloadManager
    from core.update_downloads import UpdateDownloads

    init_db()
    api = _bare_api()
    library = tmp_path / "Library"
    library.mkdir()
    update_setting("library_folders", json.dumps([str(library)]))
    update_setting("library_folder", str(library))

    drive = tmp_path / "TorrentDrive"
    drive.mkdir()
    assert api.save_settings({roots.FOLDER_SETTING: str(drive)})["success"] is True

    game_dir = drive / roots.SUBFOLDER / "torrents" / ("b" * 40) / "data" / "MyGame"
    game_dir.mkdir(parents=True)
    exe = game_dir / "MyGame.exe"
    exe.write_bytes(b"MZ" + b"\x00" * 32)

    assert ai.in_torrent_area(str(game_dir)) is True
    api._update_downloads = UpdateDownloads(DownloadManager())
    api._status_lock = __import__("threading").Lock()
    api._archive_install_status = {"running": False}
    preview = api.inspect_archive(str(game_dir))
    assert preview["success"] is True
    assert preview["torrent_source"] is True
    assert preview["downloaded_by_wlib"] is True
    api.release_download_archive(str(game_dir))

    installed = ai.install_archive(
        str(game_dir),
        library_folder=str(library),
        pattern="{creator}/{title}/{version}",
        title="MyGame",
        version="1.0",
        creator="Dev",
        source_kind="folder",
    )
    assert installed["game_id"]
    assert Path(str(installed["exe_path"])).is_file()


def test_new_download_fails_when_current_root_is_missing_and_creates_nothing(tmp_path):
    from core.downloads.manager import DownloadManager
    from core.downloads.pacing import SpeedLimiter
    from core.downloads.queue import DownloadQueue, QueueError
    from core.downloads.workers import HostContext, HostWorker

    init_db()
    api = _bare_api()
    mount_point = tmp_path / "EmptyMount"
    mount_point.mkdir()
    assert (
        api.save_settings({roots.FOLDER_SETTING: str(mount_point)})["success"] is True
    )
    # Remove subfolder so mount point is empty (drive unmounted).
    (mount_point / roots.SUBFOLDER).rmdir()
    assert list(mount_point.iterdir()) == []
    assert not roots.DEFAULT_ROOT.exists()

    queue = DownloadQueue(
        [HostWorker(DownloadManager(limiter=SpeedLimiter()))], run_thread=False
    )
    with pytest.raises(QueueError, match=roots.MSG_ROOT_MISSING):
        queue.add(
            "host",
            1,
            "Blocked",
            "1.0",
            {
                "label": "Win",
                "section": "",
                "platform": "windows",
                "host": "pixeldrain",
                "part": "",
            },
            HostContext(
                lambda _p, _c: {"ok": True, "url": "https://pixeldrain.com/u/abc12345"}
            ),
        )

    assert list(mount_point.iterdir()) == []
    assert not roots.DEFAULT_ROOT.exists()


def test_get_download_roots_status_and_forget_download_root(tmp_path):
    from core.downloads import failures, torrents
    from core.downloads.manager import DownloadManager
    from core.downloads.pacing import SpeedLimiter
    from core.downloads.queue import PAUSED, DownloadQueue, QueueJob
    from core.downloads.workers import HostWorker

    init_db()
    assert failures.classify(roots.MSG_ROOT_MISSING) == failures.DOWNLOAD_ROOT_MISSING
    assert not failures.retryable(failures.DOWNLOAD_ROOT_MISSING)

    api = _bare_api()
    drive_old = tmp_path / "OldDrive"
    drive_cur = tmp_path / "CurDrive"
    drive_old.mkdir()
    drive_cur.mkdir()
    assert api.save_settings({roots.FOLDER_SETTING: str(drive_old)})["success"] is True
    assert api.save_settings({roots.FOLDER_SETTING: str(drive_cur)})["success"] is True

    root_old = drive_old / roots.SUBFOLDER
    root_cur = drive_cur / roots.SUBFOLDER

    # Put a queued job and a file on root_old, plus a job on root_cur.
    old_part = root_old / "resume-keep.part"
    old_part.write_bytes(b"partial")
    mgr = DownloadManager(limiter=SpeedLimiter())
    queue = DownloadQueue([HostWorker(mgr)], run_thread=False)
    import time

    now = time.time()
    queue._store.insert(  # pyright: ignore[reportPrivateUsage]
        QueueJob(
            id="old-job",
            kind="host",
            game_id=1,
            title="Old",
            version="1.0",
            state=PAUSED,
            source={
                "host": "pixeldrain",
                "part_file": "resume-keep.part",
                "staging_root": str(root_old),
            },
            updated_at=now,
        ).row()
    )
    queue._store.insert(  # pyright: ignore[reportPrivateUsage]
        QueueJob(
            id="cur-job",
            kind="host",
            game_id=2,
            title="Cur",
            version="1.0",
            state=PAUSED,
            source={"host": "pixeldrain", "staging_root": str(root_cur)},
            updated_at=now,
        ).row()
    )
    api._download_queue = queue

    # Unplug OldDrive (stash its subfolder so we can verify no file is deleted and remount later).
    stashed = tmp_path / "StashedOld"
    root_old.rename(stashed)
    queue.load()

    status = api.get_download_roots_status()
    assert status["success"] is True
    by_path = {roots.root_identity(entry["path"]): entry for entry in status["roots"]}
    assert by_path[roots.root_identity(roots.DEFAULT_ROOT)]["forgettable"] is False
    assert by_path[roots.root_identity(root_cur)]["current"] is True
    assert by_path[roots.root_identity(root_cur)]["forgettable"] is False
    old_entry = by_path[roots.root_identity(root_old)]
    assert old_entry["available"] is False
    assert old_entry["current"] is False
    assert old_entry["queued_jobs"] == 1
    assert old_entry["forgettable"] is True

    # Refusals: default root, current root, unknown path, available root.
    assert api.forget_download_root(str(roots.DEFAULT_ROOT))["success"] is False
    assert api.forget_download_root(str(root_cur))["success"] is False
    assert api.forget_download_root(str(tmp_path / "Unknown"))["success"] is False

    # Temporarily make root_old available -> refused.
    stashed.rename(root_old)
    assert api.forget_download_root(str(root_old))["success"] is False
    root_old.rename(stashed)

    # Forget missing root_old: succeeds, removes only old-job, touches no files.
    forgot = api.forget_download_root(str(root_old))
    assert forgot == {"success": True, "removed_jobs": 1}
    assert queue.get("old-job") is None
    assert queue.get("cur-job") is not None
    assert roots.root_identity(root_old) not in {
        roots.root_identity(p) for p in roots.known_roots()
    }

    # Drive comes back after being forgotten: known_roots, scans, cleanup ignore it.
    stashed.rename(root_old)
    assert old_part.is_file()
    orphan_torrent = root_old / "torrents" / ("c" * 40)
    orphan_torrent.mkdir(parents=True)
    mgr.cleanup()
    sup = torrents.TorrentSupervisor(command=lambda: (["true"], {}))
    sup.load()
    sup.cleanup()
    assert old_part.is_file()
    assert orphan_torrent.is_dir()
    assert roots.root_identity(root_old) not in {
        roots.root_identity(p) for p in roots.known_roots()
    }


def test_startup_forget_unused_drops_empty_old_root_and_keeps_missing(tmp_path):
    from core.downloads import torrents
    from core.downloads.manager import DownloadManager
    from core.downloads.queue import DownloadQueue
    from core.downloads.workers import HostWorker

    init_db()
    api = _bare_api()
    old_empty = tmp_path / "OldEmpty"
    old_missing = tmp_path / "OldMissing"
    current = tmp_path / "Current"
    for d in (old_empty, old_missing, current):
        d.mkdir()
        assert api.save_settings({roots.FOLDER_SETTING: str(d)})["success"] is True

    root_empty = old_empty / roots.SUBFOLDER
    root_missing = old_missing / roots.SUBFOLDER
    root_missing.rmdir()

    sup = torrents.TorrentSupervisor(command=lambda: (["true"], {}))
    sup.load()
    q = DownloadQueue([HostWorker(DownloadManager())], run_thread=False)
    q.load()
    _ = roots.forget_unused(q.in_use_roots() | sup.in_use_roots())

    known_ids = {roots.root_identity(p) for p in roots.known_roots()}
    assert roots.root_identity(root_empty) not in known_ids
    assert roots.root_identity(root_missing) in known_ids
    assert roots.root_identity(current / roots.SUBFOLDER) in known_ids


def test_torrent_remove_with_keep_partial_still_cancels_and_forget_touches_nothing():
    """A retry that replaces a torrent with the same source passes keep_partial=True."""
    from core.downloads.queue import QueueJob
    from core.downloads.workers import TorrentWorker

    class FakeSupervisor:
        def __init__(self) -> None:
            self.removed: list[str] = []

        def status_for(self, job_id: str) -> dict[str, object] | None:
            return {"job_id": job_id, "stage": "failed"}

        def remove(self, job_id: str) -> bool:
            self.removed.append(job_id)
            return True

    sup = FakeSupervisor()
    worker = TorrentWorker(lambda: sup)  # pyright: ignore[reportArgumentType]
    job = QueueJob(
        id="t1", kind="torrent", game_id=1, title="T", version="1", state="attention"
    )
    worker.remove(job, keep_partial=True)
    assert sup.removed == ["t1"]
    worker.forget(job)
    assert sup.removed == ["t1"]
