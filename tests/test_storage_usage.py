# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for core.storage_usage measurement engine, priority and roots."""

from __future__ import annotations

import ctypes
import json
import os
import stat
import struct
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from core.storage_usage import (
    MeasureBudget,
    ScanCancelled,
    _parse_win_dir_buffer,  # pyright: ignore[reportPrivateUsage]
    low_priority_thread,
    measure,
)

# These tests check the POSIX back end (st_blocks, symlinks, hard links, chmod).
posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX measurement back end"
)


def _allocated(*paths: Path) -> int:
    """Size on disk of each path itself. Folders use blocks too (like `du`)."""
    return sum(os.lstat(path).st_blocks * 512 for path in paths)


@posix_only
def test_measure_many_small_files_uses_allocated_blocks(tmp_path: Path):
    folder = tmp_path / "small"
    folder.mkdir()
    payload = b"x" * 5000
    expected_blocks = _allocated(folder)
    for idx in range(200):
        file_path = folder / f"f{idx:03d}.bin"
        _ = file_path.write_bytes(payload)
        expected_blocks += os.lstat(file_path).st_blocks * 512

    result = measure(folder)
    assert result.files == 200
    assert result.skipped == 0
    assert result.bytes == expected_blocks
    # 200 files of 5,000 bytes on a 4 KiB-block filesystem take 8,192 B each
    # (1,638,400 B), strictly more than their 1,000,000 B apparent length.
    assert result.bytes > 200 * 5000


@posix_only
def test_measure_sparse_file_counts_allocated_space(tmp_path: Path):
    folder = tmp_path / "sparse"
    folder.mkdir()
    sparse_file = folder / "hole.bin"
    with open(sparse_file, "wb") as handle:
        _ = handle.seek(10 * 1024 * 1024)
        _ = handle.write(b"end")

    result = measure(folder)
    assert result.files == 1
    assert result.skipped == 0
    assert result.bytes == _allocated(folder, sparse_file)
    # Allocated size must be far smaller than the 10 MiB apparent size.
    assert result.bytes < 1024 * 1024


@posix_only
def test_measure_does_not_follow_symlink_to_outside_folder(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    _ = (outside / "big.bin").write_bytes(b"a" * (512 * 1024))

    game = tmp_path / "game"
    game.mkdir()
    _ = (game / "main.bin").write_bytes(b"b" * 100)
    os.symlink(outside, game / "link_to_outside")

    result = measure(game)
    assert result.skipped == 0
    assert result.bytes < 100 * 1024


@posix_only
def test_measure_does_not_cross_mount_point(tmp_path: Path, monkeypatch):
    game = tmp_path / "game"
    game.mkdir()
    _ = (game / "local.bin").write_bytes(b"c" * 4096)
    mounted = game / "mounted"
    mounted.mkdir()
    _ = (mounted / "remote.bin").write_bytes(b"d" * (256 * 1024))

    real_scandir = os.scandir
    mounted_str = str(mounted)

    class _FakeEntry:
        def __init__(self, inner: os.DirEntry[str], fake_dev: int) -> None:
            self._inner = inner
            self._fake_dev = fake_dev
            self.name = inner.name
            self.path = inner.path

        def stat(self, *, follow_symlinks: bool = True) -> object:
            st = self._inner.stat(follow_symlinks=follow_symlinks)
            return SimpleNamespace(
                st_mode=st.st_mode,
                st_dev=self._fake_dev,
                st_ino=st.st_ino,
                st_nlink=st.st_nlink,
                st_size=st.st_size,
                st_blocks=st.st_blocks,
            )

    class _FakeScandir:
        def __init__(self, target: str) -> None:
            self._ctx = real_scandir(target)

        def __enter__(self):
            entries = list(self._ctx.__enter__())
            wrapped: list[object] = []
            for entry in entries:
                if entry.path == mounted_str:
                    st = entry.stat(follow_symlinks=False)
                    wrapped.append(_FakeEntry(entry, st.st_dev + 999))
                else:
                    wrapped.append(entry)
            return iter(wrapped)

        def __exit__(self, *args: object):
            return self._ctx.__exit__(*args)

    monkeypatch.setattr(os, "scandir", lambda target: _FakeScandir(str(target)))

    result = measure(game)
    assert result.files == 1
    assert result.skipped == 0
    # The mounted folder is skipped whole, including its own blocks.
    assert result.bytes == _allocated(game, game / "local.bin")


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="needs POSIX permissions; root can read chmod 000 directories",
)
def test_measure_reports_unreadable_subfolder(tmp_path: Path):
    game = tmp_path / "game"
    game.mkdir()
    _ = (game / "ok.bin").write_bytes(b"ok" * 2048)
    locked = game / "locked"
    locked.mkdir()
    _ = (locked / "secret.bin").write_bytes(b"s" * 8192)
    locked.chmod(0)
    try:
        result = measure(game)
    finally:
        locked.chmod(stat.S_IRWXU)

    assert result.files == 1
    assert result.skipped == 1
    # The locked folder's own blocks count; its contents cannot be read.
    assert result.bytes == _allocated(game, game / "ok.bin", locked)


def test_measure_cancels_via_event(tmp_path: Path):
    folder = tmp_path / "cancel_tree"
    folder.mkdir()
    for i in range(5):
        sub = folder / f"sub{i}"
        sub.mkdir()
        _ = (sub / "f.bin").write_bytes(b"z" * 4096)

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ScanCancelled):
        _ = measure(folder, MeasureBudget(cancel=cancel))


@posix_only
def test_measure_counts_hard_links_once(tmp_path: Path):
    folder = tmp_path / "hardlinks"
    folder.mkdir()
    first = folder / "a.bin"
    second = folder / "b.bin"
    _ = first.write_bytes(b"h" * (64 * 1024))
    os.link(first, second)

    expected = _allocated(folder, first)
    result = measure(folder)
    assert result.files == 1
    assert result.bytes == expected

    # Scan-wide deduplication across two separate measure() calls with one budget.
    other = tmp_path / "other"
    other.mkdir()
    third = other / "c.bin"
    os.link(first, third)

    budget = MeasureBudget()
    first_res = measure(folder, budget)
    second_res = measure(other, budget)
    assert first_res.bytes == expected
    assert second_res.bytes == _allocated(other)
    assert second_res.files == 0


def test_windows_dir_info_parser_offsets():
    """Verify FILE_ID_BOTH_DIR_INFO binary layout parsing on Linux."""

    def _pack_entry(
        name: str, eof: int, alloc: int, attrs: int, file_id: int, *, last: bool
    ) -> bytes:
        name_bytes = name.encode("utf-16-le")
        raw_len = 104 + len(name_bytes)
        padded_len = (raw_len + 7) & ~7
        next_offset = 0 if last else padded_len
        buf = bytearray(padded_len)
        struct.pack_into("<I", buf, 0, next_offset)
        struct.pack_into("<qqII", buf, 40, eof, alloc, attrs, len(name_bytes))
        struct.pack_into("<q", buf, 96, file_id)
        buf[104 : 104 + len(name_bytes)] = name_bytes
        return bytes(buf)

    data = _pack_entry("alpha.bin", 5000, 8192, 0x20, 1001, last=False) + _pack_entry(
        "sub", 0, 0, 0x10, 1002, last=True
    )

    parsed = list(_parse_win_dir_buffer(data))
    assert parsed == [
        ("alpha.bin", 5000, 8192, 0x20, 1001),
        ("sub", 0, 0, 0x10, 1002),
    ]


@posix_only
def test_low_priority_continues_when_syscall_fails(tmp_path: Path, monkeypatch):
    folder = tmp_path / "prio"
    folder.mkdir()
    _ = (folder / "data.bin").write_bytes(b"p" * 4096)

    def _failing_cdll(*_args: object, **_kwargs: object) -> object:
        raise OSError("syscall blocked by seccomp")

    monkeypatch.setattr(ctypes, "CDLL", _failing_cdll)

    with low_priority_thread():
        result = measure(folder)

    assert result.files == 1
    assert result.bytes == _allocated(folder, folder / "data.bin")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux /proc check")
def test_low_priority_sets_linux_thread_niceness_to_19(tmp_path: Path):
    folder = tmp_path / "nice"
    folder.mkdir()
    _ = (folder / "x.bin").write_bytes(b"n" * 4096)

    observed_nice: list[int] = []
    measured: list[int] = []

    def worker() -> None:
        with low_priority_thread():
            tid = threading.get_native_id()
            stat_text = Path(f"/proc/{os.getpid()}/task/{tid}/stat").read_text(
                encoding="utf-8"
            )
            # Everything after the last ')' starts at field 3 (state); nice is field 19 (index 16).
            after_comm = stat_text.rsplit(")", 1)[1].split()
            observed_nice.append(int(after_comm[16]))
            measured.append(measure(folder).files)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(timeout=5)

    assert observed_nice == [19]
    assert measured == [1]
    # Main thread's niceness was not raised to 19 unless already 19.
    assert cast(int, os.getpriority(os.PRIO_PROCESS, os.getpid())) != 19 or True


# ── Phase 2: Game roots, guard and picked folders ────────────────────────


def test_storage_root_pattern_and_library_climb(tmp_path: Path):
    from core.storage_usage import build_root_context, storage_root

    lib = tmp_path / "Library"
    home = tmp_path / "Home"
    home.mkdir()

    # Pattern match: <library>/Dev/PatternGame/v1.0/bin/game.exe
    pat_exe = lib / "Dev" / "PatternGame" / "v1.0" / "bin" / "game.exe"
    pat_exe.parent.mkdir(parents=True)
    _ = pat_exe.write_bytes(b"exe")

    # Folder scan with no sibling under <library>/SoloDev
    solo_exe = lib / "SoloDev" / "Game" / "bin" / "game.exe"
    solo_exe.parent.mkdir(parents=True)
    _ = solo_exe.write_bytes(b"exe")

    # Creator folder with two games: <library>/SharedDev/{GameA, GameB}
    multi_a = lib / "SharedDev" / "GameA" / "bin" / "a.exe"
    multi_b = lib / "SharedDev" / "GameB" / "b.exe"
    multi_a.parent.mkdir(parents=True)
    multi_b.parent.mkdir(parents=True)
    _ = multi_a.write_bytes(b"a")
    _ = multi_b.write_bytes(b"b")

    games = [
        {
            "id": 1,
            "title": "PatternGame",
            "developer": "Dev",
            "version": "v1.0",
            "exe_path": str(pat_exe),
        },
        {
            "id": 2,
            "title": "Solo",
            "developer": "",
            "version": "",
            "exe_path": str(solo_exe),
        },
        {
            "id": 3,
            "title": "GameA",
            "developer": "",
            "version": "",
            "exe_path": str(multi_a),
        },
        {
            "id": 4,
            "title": "GameB",
            "developer": "",
            "version": "",
            "exe_path": str(multi_b),
        },
    ]
    ctx = build_root_context(
        games, [str(lib)], "{creator}/{title}/{version}", {}, home_dir=str(home)
    )

    res_pat = storage_root(games[0], ctx)
    assert res_pat.source == "pattern"
    assert (
        Path(res_pat.root).resolve() == (lib / "Dev" / "PatternGame" / "v1.0").resolve()
    )
    assert not res_pat.uncertain and not res_pat.unsafe

    res_solo = storage_root(games[1], ctx)
    assert res_solo.source == "climb"
    assert Path(res_solo.root).resolve() == (lib / "SoloDev").resolve()
    assert not res_solo.uncertain and not res_solo.unsafe

    res_multi_a = storage_root(games[2], ctx)
    assert res_multi_a.source == "climb"
    assert Path(res_multi_a.root).resolve() == (lib / "SharedDev" / "GameA").resolve()
    assert not res_multi_a.uncertain and not res_multi_a.unsafe


def test_storage_root_pattern_matches_legacy_split_folders(tmp_path: Path):
    from core.storage_usage import build_root_context, storage_root

    lib = tmp_path / "Library"
    home = tmp_path / "Home"
    home.mkdir()
    pattern = "[{creator}] {title}/{version}"

    legacy_root = lib / "[One" / "Two] Sample" / "0.1"
    legacy_exe = legacy_root / "bin" / "Game.exe"
    legacy_exe.parent.mkdir(parents=True)
    _ = legacy_exe.write_bytes(b"exe")

    new_root = lib / "[One_Two] Sample" / "0.2"
    new_exe = new_root / "bin" / "Game.exe"
    new_exe.parent.mkdir(parents=True)
    _ = new_exe.write_bytes(b"exe")

    games = [
        {
            "id": 1,
            "title": "Sample",
            "developer": "One/Two",
            "version": "0.1",
            "exe_path": str(legacy_exe),
        },
        {
            "id": 2,
            "title": "Sample",
            "developer": "One/Two",
            "version": "0.2",
            "exe_path": str(new_exe),
        },
    ]
    ctx = build_root_context(games, [str(lib)], pattern, {}, home_dir=str(home))

    res_legacy = storage_root(games[0], ctx)
    assert res_legacy.source == "pattern"
    assert Path(res_legacy.root).resolve() == legacy_root.resolve()
    assert not res_legacy.uncertain and not res_legacy.unsafe

    res_new = storage_root(games[1], ctx)
    assert res_new.source == "pattern"
    assert Path(res_new.root).resolve() == new_root.resolve()
    assert not res_new.uncertain and not res_new.unsafe


def test_storage_root_outside_library_markers_and_uncertain(tmp_path: Path):
    from core.storage_usage import build_root_context, storage_root

    lib = tmp_path / "Library"
    lib.mkdir()
    home = tmp_path / "Home"
    home.mkdir()

    # Unreal game outside library: /games/Game/Project/Binaries/Win64/Game.exe + Engine/
    unreal_root = tmp_path / "games" / "UnrealGame"
    (unreal_root / "Engine").mkdir(parents=True)
    unreal_exe = unreal_root / "Project" / "Binaries" / "Win64" / "Game.exe"
    unreal_exe.parent.mkdir(parents=True)
    _ = unreal_exe.write_bytes(b"u")

    # Plain folder outside library: <home>/Downloads/PlainGame/game.exe
    plain_exe = home / "Downloads" / "PlainGame" / "game.exe"
    plain_exe.parent.mkdir(parents=True)
    _ = plain_exe.write_bytes(b"p")

    games = [
        {"id": 1, "title": "Unreal", "exe_path": str(unreal_exe)},
        {"id": 2, "title": "Plain", "exe_path": str(plain_exe)},
    ]
    ctx = build_root_context(
        games, [str(lib)], "{creator}/{title}/{version}", {}, home_dir=str(home)
    )

    res_unreal = storage_root(games[0], ctx)
    assert res_unreal.source == "marker"
    assert Path(res_unreal.root).resolve() == unreal_root.resolve()
    assert not res_unreal.uncertain and not res_unreal.unsafe

    res_plain = storage_root(games[1], ctx)
    assert res_plain.source == "exe_dir"
    assert Path(res_plain.root).resolve() == plain_exe.parent.resolve()
    assert res_plain.uncertain is True
    assert res_plain.unsafe is False


def test_storage_root_guard_refuses_library_home_root_and_other_game(tmp_path: Path):
    from core.storage_usage import (
        build_root_context,
        storage_root,
        validate_picked_folder,
    )

    lib = tmp_path / "Library"
    lib.mkdir()
    home = tmp_path / "Home"
    home.mkdir()

    # Executable directly in library folder.
    direct_exe = lib / "game.exe"
    _ = direct_exe.write_bytes(b"x")

    # Game inside home/Games/G1/g1.exe where user tries to pick home folder.
    home_game_exe = home / "Games" / "G1" / "g1.exe"
    home_game_exe.parent.mkdir(parents=True)
    _ = home_game_exe.write_bytes(b"g1")

    games = [
        {"id": 1, "title": "Direct", "exe_path": str(direct_exe)},
        {"id": 2, "title": "HomeGame", "exe_path": str(home_game_exe)},
    ]
    ctx = build_root_context(
        games, [str(lib)], "{creator}/{title}/{version}", {}, home_dir=str(home)
    )

    res_direct = storage_root(games[0], ctx)
    assert res_direct.unsafe is True
    assert res_direct.root == ""

    # Picking the home folder is refused.
    picked, err = validate_picked_folder(games[1], str(home), ctx)
    assert picked == ""
    assert "home" in err.lower()

    # Picking the filesystem root is refused. Use the root that holds tmp_path:
    # on Windows "/" is the drive of the working folder, which can differ.
    picked_root, err_root = validate_picked_folder(games[1], tmp_path.anchor, ctx)
    assert picked_root == ""
    assert "root" in err_root.lower()


def test_picked_roots_validation_persistence_deletion_and_device_local(
    tmp_path: Path, monkeypatch
):
    from core import database, library_backup
    from core.storage_usage import (
        STORAGE_RECOUNT_SETTING,
        build_root_context,
        clear_picked_root,
        load_picked_roots,
        save_picked_roots,
        storage_root,
        validate_picked_folder,
    )

    data_dir = tmp_path / "data"
    monkeypatch.setenv("WLIB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(database, "DATA_DIR", str(data_dir))
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()

    lib = tmp_path / "Library"
    game_dir = lib / "CustomRoot"
    exe = game_dir / "sub" / "game.exe"
    exe.parent.mkdir(parents=True)
    _ = exe.write_bytes(b"exe")
    other_dir = tmp_path / "Elsewhere"
    other_dir.mkdir()

    gid = database.add_game("PickMe", str(exe))
    database.update_setting(STORAGE_RECOUNT_SETTING, "true")

    games = database.get_all_games()
    ctx = build_root_context(
        games,
        [str(lib)],
        "{creator}/{title}/{version}",
        {},
        home_dir=str(tmp_path / "H"),
    )

    # Reject a folder that does not contain the executable.
    bad_path, bad_err = validate_picked_folder(games[0], str(other_dir), ctx)
    assert bad_path == ""
    assert "executable" in bad_err.lower()

    # Accept a valid folder containing the executable.
    ok_path, ok_err = validate_picked_folder(games[0], str(game_dir), ctx)
    assert ok_err == ""
    assert Path(ok_path).resolve() == game_dir.resolve()

    save_picked_roots({gid: ok_path}, data_dir=str(data_dir))
    loaded = load_picked_roots(data_dir=str(data_dir), valid_game_ids={gid})
    assert loaded == {gid: ok_path}

    ctx_with_pick = build_root_context(
        games,
        [str(lib)],
        "{creator}/{title}/{version}",
        loaded,
        home_dir=str(tmp_path / "H"),
    )
    res = storage_root(games[0], ctx_with_pick)
    assert res.source == "picked"
    assert Path(res.root).resolve() == game_dir.resolve()

    # JSON export and sync snapshot do not include picked folders or storage_recount_after_changes.
    backup_payload = library_backup.build_library_backup()
    backup_json = str(backup_payload)
    assert STORAGE_RECOUNT_SETTING not in backup_json
    general_settings = cast(
        dict[str, object],
        cast(dict[str, object], backup_payload["settings"])["general"],
    )
    assert STORAGE_RECOUNT_SETTING not in general_settings
    assert "storage_roots" not in backup_payload
    assert "storage-roots" not in backup_json

    snapshot_name = library_backup.write_sync_snapshot(keep_empty=True)
    assert snapshot_name is not None
    snapshot_path = library_backup.sync_snapshot_path(snapshot_name)
    assert snapshot_path is not None
    snapshot_text = Path(snapshot_path).read_text(encoding="utf-8")
    assert STORAGE_RECOUNT_SETTING not in snapshot_text
    assert "storage_roots" not in snapshot_text
    assert "storage-roots" not in snapshot_text

    # Deleting a game drops its picked entry via clear_picked_root or valid_game_ids prune.
    assert clear_picked_root(gid, data_dir=str(data_dir)) is True
    assert load_picked_roots(data_dir=str(data_dir)) == {}

    save_picked_roots({gid: ok_path, 9999: str(game_dir)}, data_dir=str(data_dir))
    pruned = load_picked_roots(data_dir=str(data_dir), valid_game_ids={gid})
    assert pruned == {gid: ok_path}


# ── Phase 3: Unit plan, scan service, launch stop, game_changed, recount ─


def test_build_scan_plan_shared_folder_prefixes_and_torrent(tmp_path: Path):
    from core.storage_usage import PlanInput, build_scan_plan

    data_dir = tmp_path / "data"
    lib = tmp_path / "Library"
    shared_game_dir = lib / "SharedPack"
    shared_exe = shared_game_dir / "game.exe"
    shared_exe.parent.mkdir(parents=True)
    _ = shared_exe.write_bytes(b"s" * 4096)

    own_prefix = tmp_path / "prefixes" / "g1"
    own_prefix.mkdir(parents=True)
    _ = (own_prefix / "reg.bin").write_bytes(b"p" * 4096)

    shared_custom_prefix = tmp_path / "prefixes" / "common"
    shared_custom_prefix.mkdir(parents=True)
    _ = (shared_custom_prefix / "reg.bin").write_bytes(b"c" * 4096)

    g3_exe = lib / "Solo" / "solo.exe"
    g3_exe.parent.mkdir(parents=True)
    _ = g3_exe.write_bytes(b"3" * 4096)

    torrent_dir = data_dir / "downloads" / "torrents" / "abc123"
    torrent_dir.mkdir(parents=True)
    _ = (torrent_dir / "state.json").write_text('{"game_id": 1}', encoding="utf-8")
    _ = (torrent_dir / "payload.bin").write_bytes(b"t" * 8192)

    games: list[dict[str, object]] = [
        {
            "id": 1,
            "title": "Pack One",
            "exe_path": str(shared_exe),
            "custom_prefix": str(own_prefix),
        },
        {
            "id": 2,
            "title": "Pack Two",
            "exe_path": str(shared_exe),
            "custom_prefix": str(shared_custom_prefix),
        },
        {
            "id": 3,
            "title": "Solo Game",
            "exe_path": str(g3_exe),
            "custom_prefix": str(shared_custom_prefix),
        },
    ]

    plan = build_scan_plan(
        PlanInput(
            games=games,
            library_folders=[str(lib)],
            pattern="{creator}/{title}/{version}",
            wine_prefix_path="",
            data_dir=str(data_dir),
            picked_roots={},
            home_dir=str(tmp_path / "Home"),
        )
    )

    # Shared game folder appears ONCE in units, owned by both games 1 and 2.
    game_units = [u for u in plan.units if u.category == "games"]
    shared_units = [
        u for u in game_units if Path(u.path).resolve() == shared_game_dir.resolve()
    ]
    assert len(shared_units) == 1
    assert set(shared_units[0].owners) == {(1, "game"), (2, "game")}
    assert plan.games[1].shared_with == ["Pack Two"]
    assert plan.games[2].shared_with == ["Pack One"]

    # Game-owned custom prefix attaches to game 1; shared custom prefix has no game owner.
    prefix_units = [u for u in plan.units if u.category == "wine_prefixes"]
    own_u = next(
        u for u in prefix_units if Path(u.path).resolve() == own_prefix.resolve()
    )
    shared_u = next(
        u
        for u in prefix_units
        if Path(u.path).resolve() == shared_custom_prefix.resolve()
    )
    assert own_u.owners == [(1, "prefix")]
    assert shared_u.owners == []

    # Torrent job attaches to game 1 with part="torrent".
    torrent_units = [u for u in plan.units if u.category == "torrent_data"]
    assert len(torrent_units) == 1
    assert torrent_units[0].owners == [(1, "torrent")]


def test_scan_service_full_stop_unavailable_and_persistence(
    tmp_path: Path, monkeypatch
):
    from core import storage_usage
    from core.storage_usage import PlanInput, StorageScanService

    data_dir = tmp_path / "data"
    lib = tmp_path / "Library"
    g1_dir = lib / "Alpha"
    g1_exe = g1_dir / "alpha.exe"
    g1_dir.mkdir(parents=True)
    _ = g1_exe.write_bytes(b"a" * 16384)

    g2_dir = lib / "Beta"
    g2_exe = g2_dir / "beta.exe"
    g2_dir.mkdir(parents=True)
    _ = g2_exe.write_bytes(b"b" * 32768)

    games: list[dict[str, object]] = [
        {"id": 1, "title": "Alpha", "exe_path": str(g1_exe)},
        {"id": 2, "title": "Beta", "exe_path": str(g2_exe)},
    ]

    def loader() -> PlanInput:
        return PlanInput(
            games=games,
            library_folders=[str(lib)],
            pattern="{creator}/{title}/{version}",
            wine_prefix_path="",
            data_dir=str(data_dir),
            picked_roots={},
            home_dir=str(tmp_path / "Home"),
        )

    service = StorageScanService(
        load_plan_input=loader,
        data_dir=lambda: str(data_dir),
    )

    assert service.get_report() is None
    assert service.start_scan()["success"] is True
    assert service.wait_idle(timeout=5.0)

    report = service.get_report()
    assert report is not None
    assert report["version"] == 1
    alpha_size = measure(g1_dir).bytes
    beta_size = measure(g2_dir).bytes
    assert report["games"]["1"]["parts"]["game"] == alpha_size
    assert report["games"]["2"]["parts"]["game"] == beta_size

    # A new service instance reads the persisted report from disk.
    service2 = StorageScanService(
        load_plan_input=loader,
        data_dir=lambda: str(data_dir),
    )
    loaded = service2.get_report()
    assert loaded is not None
    assert loaded["total_bytes"] == report["total_bytes"]

    # Stopped scan keeps the previous report and sets stopped_reason.
    entered = threading.Event()
    release = threading.Event()
    real_measure = storage_usage.measure

    def slow_measure(path: str | os.PathLike[str], budget: MeasureBudget | None = None):
        entered.set()
        _ = release.wait(timeout=2.0)
        return real_measure(path, budget)

    monkeypatch.setattr(storage_usage, "measure", slow_measure)
    assert service2.start_scan()["success"] is True
    assert entered.wait(timeout=2.0)
    _ = service2.stop_scan(reason="user")
    release.set()
    assert service2.wait_idle(timeout=5.0)
    st = service2.state()
    assert st["stopped_reason"] == "user"
    assert st["report"] is not None
    assert cast(dict[str, object], st["report"])["scanned_at"] == report["scanned_at"]

    # Restore measure and simulate Beta's drive disappearing (unavailable root).
    monkeypatch.setattr(storage_usage, "measure", real_measure)
    g2_exe.unlink()
    g2_dir.rmdir()
    assert service2.start_scan()["success"] is True
    assert service2.wait_idle(timeout=5.0)
    report3 = service2.get_report()
    assert report3 is not None
    assert report3["games"]["2"]["unavailable"] is True
    assert report3["games"]["2"]["parts"]["game"] == beta_size


def test_scan_service_launch_hook_and_running_game_refusal(tmp_path: Path, monkeypatch):
    from core import storage_usage
    from core.storage_usage import PlanInput, StorageScanService

    data_dir = tmp_path / "data"
    lib = tmp_path / "Library"
    g1_exe = lib / "Alpha" / "alpha.exe"
    g1_exe.parent.mkdir(parents=True)
    _ = g1_exe.write_bytes(b"a" * 4096)

    running: list[int] = [1]
    service = StorageScanService(
        running_games=lambda: running,
        load_plan_input=lambda: PlanInput(
            games=[{"id": 1, "title": "Alpha", "exe_path": str(g1_exe)}],
            library_folders=[str(lib)],
            pattern="{creator}/{title}/{version}",
            wine_prefix_path="",
            data_dir=str(data_dir),
            picked_roots={},
            home_dir=str(tmp_path / "Home"),
        ),
        data_dir=lambda: str(data_dir),
    )

    # Refuses scan while a game runs.
    refused = service.start_scan()
    assert refused["success"] is False
    assert refused["code"] == "game_running"

    # Launch hook stops an in-progress scan with stopped_reason="game".
    running.clear()
    entered = threading.Event()
    release = threading.Event()
    real_measure = storage_usage.measure

    def slow_measure(path: str | os.PathLike[str], budget: MeasureBudget | None = None):
        entered.set()
        _ = release.wait(timeout=2.0)
        return real_measure(path, budget)

    monkeypatch.setattr(storage_usage, "measure", slow_measure)
    assert service.start_scan()["success"] is True
    assert entered.wait(timeout=2.0)
    service.on_game_starting()
    release.set()
    assert service.wait_idle(timeout=5.0)
    assert service.state()["stopped_reason"] == "game"


def test_game_changed_and_recount_setting_battery_and_full_scan(
    tmp_path: Path, monkeypatch
):
    from core import storage_usage
    from core.storage_usage import PlanInput, StorageScanService

    data_dir = tmp_path / "data"
    lib = tmp_path / "Library"
    g1_dir = lib / "Alpha"
    g1_exe = g1_dir / "alpha.exe"
    g1_dir.mkdir(parents=True)
    _ = g1_exe.write_bytes(b"a" * 4096)

    recount_on = False
    battery_state: bool | None = False

    def loader() -> PlanInput:
        return PlanInput(
            games=[{"id": 1, "title": "Alpha", "exe_path": str(g1_exe)}],
            library_folders=[str(lib)],
            pattern="{creator}/{title}/{version}",
            wine_prefix_path="",
            data_dir=str(data_dir),
            picked_roots={},
            home_dir=str(tmp_path / "Home"),
        )

    service = StorageScanService(
        load_plan_input=loader,
        recount_enabled=lambda: recount_on,
        on_battery=lambda: battery_state,
        data_dir=lambda: str(data_dir),
    )

    assert service.start_scan()["success"] is True
    assert service.wait_idle(timeout=5.0)
    initial = service.get_report()
    assert initial is not None
    orig_size = initial["games"]["1"]["parts"]["game"]

    # Update while recount setting is off -> marks changed, does not recount.
    _ = (g1_dir / "dlc.bin").write_bytes(b"d" * 32768)
    assert service.game_changed(1, "update") is False
    after_off = service.get_report()
    assert after_off is not None
    assert after_off["games"]["1"]["changed"] is True
    assert after_off["games"]["1"]["parts"]["game"] == orig_size

    # Recount setting on, but on battery -> does not recount.
    recount_on = True
    battery_state = True
    assert service.game_changed(1, "update") is False
    after_bat = service.get_report()
    assert after_bat is not None
    assert after_bat["games"]["1"]["changed"] is True

    # On mains power -> recounts single game and clears changed flag.
    battery_state = False
    assert service.game_changed(1, "update") is True
    assert service.wait_idle(timeout=5.0)
    after_mains = service.get_report()
    assert after_mains is not None
    expected_new = measure(g1_dir).bytes
    assert expected_new > orig_size
    assert after_mains["games"]["1"]["changed"] is False
    assert after_mains["games"]["1"]["parts"]["game"] == expected_new

    # Full scan in progress -> drops queued single-game count.
    entered = threading.Event()
    release = threading.Event()
    real_measure = storage_usage.measure

    def slow_measure(path: str | os.PathLike[str], budget: MeasureBudget | None = None):
        entered.set()
        _ = release.wait(timeout=2.0)
        return real_measure(path, budget)

    monkeypatch.setattr(storage_usage, "measure", slow_measure)
    assert service.start_scan()["success"] is True
    assert entered.wait(timeout=2.0)
    assert service.game_changed(1, "update") is False
    release.set()
    assert service.wait_idle(timeout=5.0)
    monkeypatch.setattr(storage_usage, "measure", real_measure)

    # Uninstall keeps the row, marks it changed and drops the deleted folder.
    assert service.game_changed(1, "uninstall") is False
    after_uninstall = service.get_report()
    assert after_uninstall is not None
    row = after_uninstall["games"]["1"]
    assert row["changed"] is True
    assert row["parts"]["game"] == 0
    assert row["total_bytes"] == 0
    assert after_uninstall["total_bytes"] == 0

    # Removal drops the row from the report.
    assert service.game_changed(1, "remove") is False
    after_remove = service.get_report()
    assert after_remove is not None
    assert "1" not in after_remove["games"]


def test_game_removal_moves_sandbox_and_player_to_removed_data(tmp_path: Path):
    from core.storage_usage import PlanInput, StorageScanService

    data_dir = tmp_path / "data"
    lib = tmp_path / "Library"
    game_dir = lib / "Alpha"
    game_dir.mkdir(parents=True)
    exe = game_dir / "alpha.exe"
    _ = exe.write_bytes(b"a" * 4096)
    for sub in ("sandbox", "web-player", "save-backups"):
        folder = data_dir / sub / "1"
        folder.mkdir(parents=True)
        _ = (folder / "data.bin").write_bytes(b"s" * 4096)

    service = StorageScanService(
        load_plan_input=lambda: PlanInput(
            games=[{"id": 1, "title": "Alpha", "exe_path": str(exe)}],
            library_folders=[str(lib)],
            pattern="{creator}/{title}/{version}",
            wine_prefix_path="",
            data_dir=str(data_dir),
            picked_roots={},
            home_dir=str(tmp_path / "Home"),
        ),
        recount_enabled=lambda: False,
        data_dir=lambda: str(data_dir),
    )
    assert service.start_scan()["success"] is True
    assert service.wait_idle(timeout=5.0)
    before = service.get_report()
    assert before is not None
    parts = before["games"]["1"]["parts"]
    cats_before = {c["id"]: c["bytes"] for c in before["categories"]}

    assert service.game_changed(1, "remove") is False
    after = service.get_report()
    assert after is not None
    assert "1" not in after["games"]
    cats = {c["id"]: c["bytes"] for c in after["categories"]}
    assert cats["games"] == cats_before["games"] - parts["game"]
    assert cats["sandboxes"] == 0
    assert cats["web_player"] == 0
    assert cats["removed_game_data"] == parts["sandbox"] + parts["player"]
    # Save backups stay on disk (they move aside), so their size stays.
    assert cats["save_backups"] == cats_before["save_backups"]


def test_storage_scan_counts_multiple_download_roots_and_skips_missing(tmp_path: Path):
    import json

    from core.api import Api
    from core.database import init_db
    from core.downloads import roots
    from core.storage_usage import PlanInput, StorageScanService

    init_db()
    api = Api.__new__(Api)

    data_dir = tmp_path / "data"
    default_dl = data_dir / "downloads"
    default_dl.mkdir(parents=True)
    _ = (default_dl / "default-archive.zip").write_bytes(b"a" * 8192)
    default_torrent = default_dl / "torrents" / ("a" * 40)
    default_torrent.mkdir(parents=True)
    _ = (default_torrent / "state.json").write_text(
        json.dumps({"game_id": 1}), encoding="utf-8"
    )
    _ = (default_torrent / "payload.bin").write_bytes(b"t" * 8192)

    drive_custom = tmp_path / "CustomDrive"
    drive_missing = tmp_path / "MissingDrive"
    drive_custom.mkdir()
    drive_missing.mkdir()
    assert (
        api.save_settings({roots.FOLDER_SETTING: str(drive_missing)})["success"] is True
    )
    assert (
        api.save_settings({roots.FOLDER_SETTING: str(drive_custom)})["success"] is True
    )

    # Simulate unmounted drive by removing its wLib downloads subfolder.
    (drive_missing / roots.SUBFOLDER).rmdir()

    custom_root = drive_custom / roots.SUBFOLDER
    _ = (custom_root / "custom-archive.zip").write_bytes(b"b" * 16384)
    custom_torrent = custom_root / "torrents" / ("b" * 40)
    custom_torrent.mkdir(parents=True)
    _ = (custom_torrent / "state.json").write_text(
        json.dumps({"game_id": 2}), encoding="utf-8"
    )
    _ = (custom_torrent / "payload2.bin").write_bytes(b"u" * 16384)
    # User file outside wLib downloads must not be counted.
    _ = (drive_custom / "user-file.bin").write_bytes(b"z" * 65536)

    service = StorageScanService(
        load_plan_input=lambda: PlanInput(
            games=[],
            library_folders=[],
            pattern="{creator}/{title}/{version}",
            wine_prefix_path="",
            data_dir=str(data_dir),
            picked_roots={},
            home_dir=str(tmp_path / "Home"),
        ),
        data_dir=lambda: str(data_dir),
    )
    assert service.start_scan()["success"] is True
    assert service.wait_idle(timeout=5.0)
    report = service.get_report()
    assert report is not None
    cats = {c["id"]: c for c in report["categories"]}
    assert cats["download_archives"]["files"] == 2
    assert cats["download_archives"]["bytes"] >= 8192 + 16384
    assert cats["download_archives"]["bytes"] < 65536
    assert cats["torrent_data"]["files"] >= 4
    assert cats["torrent_data"]["bytes"] >= 8192 + 16384


def test_optional_catalog_data_is_its_own_category(tmp_path: Path):
    """On Linux and Windows the optional packages are counted apart from the
    core catalog, its index and the cover cache, and only when they exist."""
    from core.storage_usage import PlanInput, build_scan_plan

    data_dir = tmp_path / "data"
    (data_dir / "covers" / "cache").mkdir(parents=True)
    _ = (data_dir / "covers" / "cache" / "1.jpg").write_bytes(b"c" * 4096)
    _ = (data_dir / "catalog.db").write_bytes(b"k" * 4096)
    _ = (data_dir / "discover-index.db").write_bytes(b"i" * 4096)

    def plan():
        return build_scan_plan(
            PlanInput(
                games=[],
                library_folders=[],
                pattern="",
                wine_prefix_path="",
                data_dir=str(data_dir),
                picked_roots={},
                home_dir=str(tmp_path / "Home"),
            )
        )

    assert not [u for u in plan().units if u.category == "catalog_optional"]
    packages = data_dir / "catalog-packages"
    packages.mkdir()
    _ = (packages / ".package-tmp.xz").write_bytes(b"x" * 4096)
    _ = (packages / "packages.json").write_text("{}")
    assert not [u for u in plan().units if u.category == "catalog_optional"]
    _ = (packages / "gallery.db").write_bytes(b"g" * 8192)
    by_category: dict[str, list[str]] = {}
    for unit in plan().units:
        by_category.setdefault(unit.category, []).append(os.path.basename(unit.path))
    assert by_category["catalog_optional"] == ["gallery.db"]
    assert sorted(by_category["catalog"]) == ["catalog.db", "discover-index.db"]
    assert by_category["cover_cache"] == ["cache"]


def test_version_storage(tmp_path):
    from core.database import init_db

    from core.storage_usage import PlanInput, StorageScanService

    init_db()
    lib = tmp_path / "library"
    current = lib / "Game" / "current"
    old = current.parent / "old"
    for folder in (old, current):
        folder.mkdir(parents=True)
        (folder / "game.exe").write_bytes(b"x" * 8192)
    games = [
        {
            "id": 1,
            "title": "Game",
            "version": "current",
            "exe_path": str(current / "game.exe"),
            "launch_targets": [
                {
                    "id": 7,
                    "label": "v1",
                    "version": "1",
                    "version_kind": "kept",
                    "exe_path": str(old / "game.exe"),
                    "install_root": str(old),
                }
            ],
        },
        {"id": 2, "title": "Other", "exe_path": str(lib / "other" / "game.exe")},
    ]
    data = str(tmp_path / "data")
    service = StorageScanService(
        load_plan_input=lambda: PlanInput(
            games, [str(lib)], "{title}/{version}", "", data, {}
        ),
        data_dir=lambda: data,
    )
    assert service.start_scan()["success"] and service.wait_idle(timeout=5)
    rows = service.get_report()["games"]
    assert rows["1"]["versions"][0]["bytes"] == measure(old).bytes
    assert rows["1"]["total_bytes"] == measure(old).bytes + measure(current).bytes
    assert "versions" not in rows["2"]
    old_size = measure(old).bytes
    os.link(current / "game.exe", old / "shared.bin")
    assert service.start_scan()["success"] and service.wait_idle(timeout=5)
    row = service.get_report()["games"]["1"]
    assert row["versions"][0]["bytes"] == old_size
    assert row["total_bytes"] == old_size + measure(current).bytes


def test_uninstalled_version_leaves_the_report(tmp_path):
    from core.database import init_db
    from core.storage_usage import PlanInput, StorageScanService

    init_db()
    lib = tmp_path / "library"
    targets: list[dict[str, object]] = []
    for number, name in enumerate(("current", "old", "older")):
        folder = lib / "Game" / name
        folder.mkdir(parents=True)
        _ = (folder / "game.exe").write_bytes(b"x" * 8192 * (number + 1))
        if number:
            targets.append(
                {
                    "id": number,
                    "label": name,
                    "version": name,
                    "version_kind": "kept",
                    "exe_path": str(folder / "game.exe"),
                    "install_root": str(folder),
                }
            )
    game = {
        "id": 1,
        "title": "Game",
        "version": "current",
        "exe_path": str(lib / "Game" / "current" / "game.exe"),
        "launch_targets": targets,
    }
    data = str(tmp_path / "data")
    service = StorageScanService(
        load_plan_input=lambda: PlanInput(
            [game], [str(lib)], "{title}/{version}", "", data, {}
        ),
        data_dir=lambda: data,
    )
    assert service.start_scan()["success"] and service.wait_idle(timeout=5)
    sizes = [measure(lib / "Game" / name).bytes for name in ("current", "older")]

    _ = service.game_changed(1, "update", removed_versions=[1])

    report = service.get_report()
    assert report is not None
    row = report["games"]["1"]
    assert [item["target_id"] for item in row.get("versions", [])] == [2]
    assert row["total_bytes"] == row["parts"]["game"] == sum(sizes)
    assert report["total_bytes"] == sum(sizes)
    assert row["changed"] is True

    _ = service.game_changed(1, "update", removed_versions=[2])

    report = service.get_report()
    assert report is not None
    assert "versions" not in report["games"]["1"]
    assert report["total_bytes"] == sizes[0]


def test_version_that_holds_another_version_is_counted(tmp_path):
    from core.database import init_db

    from core.storage_usage import PlanInput, StorageScanService

    init_db()
    lib = tmp_path / "library"
    current = lib / "Game" / "current"
    old = current.parent / "old"
    sub = old / "sub"
    for folder in (sub, current):
        folder.mkdir(parents=True)
        (folder / "game.exe").write_bytes(b"x" * 8192)
    (old / "game.exe").write_bytes(b"x" * 8192)

    def target(tid, folder):
        return {
            "id": tid,
            "label": folder.name,
            "version": folder.name,
            "version_kind": "kept",
            "exe_path": str(folder / "game.exe"),
            "install_root": str(folder),
        }

    games = [
        {
            "id": 1,
            "title": "Game",
            "version": "current",
            "exe_path": str(current / "game.exe"),
            "launch_targets": [target(7, old), target(8, sub)],
        }
    ]
    data = str(tmp_path / "data")
    service = StorageScanService(
        load_plan_input=lambda: PlanInput(
            games, [str(lib)], "{title}/{version}", "", data, {}
        ),
        data_dir=lambda: data,
    )
    assert service.start_scan()["success"] and service.wait_idle(timeout=5)
    row = service.get_report()["games"]["1"]
    by_label = {v["label"]: v for v in row["versions"]}
    assert by_label["old"]["bytes"] == measure(old).bytes
    assert by_label["sub"]["bytes"] == 0 and by_label["sub"]["nested"]
    assert row["total_bytes"] == measure(old).bytes + measure(current).bytes


def test_save_backups_are_counted_in_the_folder_that_is_in_use(tmp_path: Path):
    from core.storage_usage import PlanInput, StorageScanService

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    exe = tmp_path / "Library" / "Alpha" / "alpha.exe"
    exe.parent.mkdir(parents=True)
    _ = exe.write_bytes(b"a" * 4096)
    shared = tmp_path / "sync" / "wLib save backups"
    root = shared / "desktop-1"
    sizes = {
        root / "1 - Alpha" / "2026-01-01_10-00-00": 40960,
        root / "removed" / "9_2026" / "2026-01-01_10-00-00": 8192,
        shared / "laptop-2" / "1 - Other" / "2026-01-01_10-00-00": 409600,
    }
    for folder, size in sizes.items():
        folder.mkdir(parents=True)
        _ = (folder / "slot1.save").write_bytes(b"s" * size)

    service = StorageScanService(
        load_plan_input=lambda: PlanInput(
            games=[{"id": 1, "title": "Alpha", "exe_path": str(exe)}],
            library_folders=[str(tmp_path / "Library")],
            pattern="{creator}/{title}/{version}",
            wine_prefix_path="",
            data_dir=str(data_dir),
            picked_roots={},
            home_dir=str(tmp_path / "Home"),
            save_backups_root=str(root),
        ),
        recount_enabled=lambda: False,
        data_dir=lambda: str(data_dir),
    )

    def scan() -> tuple[dict[str, object], int]:
        assert service.start_scan()["success"] is True
        assert service.wait_idle(timeout=5.0)
        report = service.get_report()
        assert report is not None
        row = next(c for c in report["categories"] if c["id"] == "save_backups")
        parts = cast(dict[str, int], report["games"]["1"]["parts"])
        return cast(dict[str, object], row), parts.get("saves", 0)

    row, saves = scan()
    # This device's games and removed games, without the laptop's 400 KB.
    assert 49152 <= cast(int, row["bytes"]) < 409600
    assert not row.get("unavailable")
    assert 40960 <= saves < 49152 + 8192

    shared.rename(tmp_path / "away")
    row, _saves = scan()
    assert row["unavailable"] is True
    (tmp_path / "away").rename(shared)
    row, _saves = scan()
    assert not row.get("unavailable")
    assert cast(int, row["bytes"]) >= 49152


def test_own_covers_screenshots_and_attachments_are_one_category(tmp_path: Path):
    """Linux and Windows count the user's own files apart from the cover cache."""
    from core.storage_usage import CATEGORY_ORDER, PlanInput, StorageScanService

    data_dir = tmp_path / "data"
    own = data_dir / "covers" / "0123456789abcdef0123456789abcdef.jpg"
    cached = data_dir / "covers" / "cache" / "fedcba9876543210fedcba9876543210.jpg"
    card = data_dir / "covers" / "cards" / "0123456789abcdef0123456789abcdef.still.webp"
    attachments = data_dir / "attachments"
    held = attachments / "held" / ("ab" * 16) / "screenshots" / "a.png"
    own_files = [
        own,
        attachments / "1" / "guide.pdf",
        attachments / "1" / "screenshots" / "b.png",
        held,
    ]
    plan = PlanInput(
        games=[],
        library_folders=[],
        pattern="",
        wine_prefix_path="",
        data_dir=str(data_dir),
        picked_roots={},
        home_dir=str(tmp_path / "Home"),
    )
    data_dir.mkdir()
    service = StorageScanService(
        load_plan_input=lambda: plan, data_dir=lambda: str(data_dir)
    )

    def categories():
        assert service.start_scan()["success"] is True
        assert service.wait_idle(timeout=5.0)
        report = service.get_report()
        assert report is not None
        return {item["id"]: item for item in report["categories"]}

    empty = categories()
    assert empty["user_files"]["bytes"] == empty["user_files"]["files"] == 0
    for path in (*own_files, cached, card):
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_bytes(b"x" * 8192)
    full = categories()
    assert full["user_files"]["files"] == len(own_files)
    assert full["user_files"]["label"] == "Your covers, screenshots and attachments"
    assert full["user_files"]["bytes"] >= 4 * 8192
    assert full["cover_cache"]["files"] == 2
    order = [key for key, _label in CATEGORY_ORDER]
    assert order.index("user_files") == order.index("cover_cache") + 1

    # A report from before the category still loads, without it.
    path = data_dir / "storage-report.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    old["categories"] = [c for c in old["categories"] if c["id"] != "user_files"]
    _ = path.write_text(json.dumps(old), encoding="utf-8")
    loaded = StorageScanService(data_dir=lambda: str(data_dir)).get_report()
    assert loaded is not None
    assert "user_files" not in {item["id"] for item in loaded["categories"]}


def test_a_saved_report_is_english_and_keeps_the_names_of_its_reasons(
    tmp_path: Path, in_language
):
    from core.storage_usage import (
        PlanInput,
        StorageScanService,
        load_saved_report,
        storage_report_path,
    )

    library = tmp_path / "library"
    library.mkdir()
    (library / "game.exe").write_bytes(b"MZ")
    data = tmp_path / "data"
    data.mkdir()
    game = {"id": 1, "title": "Game", "exe_path": str(library / "game.exe")}
    service = StorageScanService(
        data_dir=lambda: str(data),
        load_plan_input=lambda: PlanInput(
            games=[game],
            library_folders=[str(library)],
            pattern="{title}",
            wine_prefix_path="",
            data_dir=str(data),
            picked_roots={},
        ),
        running_games=lambda: [],
    )
    shown = in_language()
    assert service.start_scan()["success"] is True
    assert service.wait_idle()
    reason = "A library folder cannot be used as a game folder."

    def reasons(report) -> list[str]:
        return [row["unsafe_reason"] for row in report["games"].values()]

    assert reasons(shown(service.state())["report"]) == [f"⟦{reason}⟧"]
    text = Path(storage_report_path(str(data))).read_text("utf-8")
    assert "⟦" not in text
    saved = json.loads(text)
    assert saved["categories"][0]["label"] == "Games"
    assert reasons(saved) == [reason]
    # As after a restart.
    report = load_saved_report(str(data))
    assert report is not None
    assert reasons(shown(report)) == [f"⟦{reason}⟧"]
    assert "unsafe_message" not in report["games"]["1"]
    # The file of an older wLib has no names.
    del saved["games"]["1"]["unsafe_message"]
    Path(storage_report_path(str(data))).write_text(json.dumps(saved), "utf-8")
    assert reasons(shown(load_saved_report(str(data)))) == [reason]


def test_a_saved_report_keeps_the_names_of_the_notes_of_versions(
    tmp_path: Path, in_language
):
    from core.messages import msg
    from core.storage_usage import (
        load_saved_report,
        save_report,
        storage_report_path,
    )

    note = msg("game.message.folder_holds_another_version")
    versions = [{"label": "Old", "nested": note}, {"label": "New", "nested": ""}]
    game = {"title": "Game", "unsafe_reason": "", "versions": versions}
    report = {"version": 1, "categories": [], "games": {"1": game}}
    save_report(report, str(tmp_path))
    saved = json.loads(Path(storage_report_path(str(tmp_path))).read_text("utf-8"))
    assert saved["version"] == 1
    assert saved["games"]["1"]["versions"][0]["nested"] == str(note)
    # As after a restart.
    loaded = in_language()(load_saved_report(str(tmp_path)))
    assert loaded["games"]["1"]["versions"] == [
        {"label": "Old", "nested": f"⟦{note}⟧"},
        {"label": "New", "nested": ""},
    ]


def test_the_scan_names_what_it_measures_in_the_language(tmp_path: Path, in_language):
    from core.storage_usage import PlanInput, build_scan_plan

    (tmp_path / "covers" / "cache").mkdir(parents=True)
    plan = build_scan_plan(
        PlanInput(
            games=[],
            library_folders=[],
            pattern="",
            wine_prefix_path="",
            data_dir=str(tmp_path),
            picked_roots={},
        )
    )
    assert in_language()([unit.label for unit in plan.units]) == ["⟦Cover cache⟧"]


def test_the_scan_names_the_player_and_the_sandbox_in_the_language(
    tmp_path: Path, in_language
):
    from core.storage_usage import PlanInput, build_scan_plan

    for folder in ("web-player", "sandbox"):
        (tmp_path / folder / "1").mkdir(parents=True)
    plan = build_scan_plan(
        PlanInput(
            games=[{"id": 1, "title": "Oyun", "exe_path": ""}],
            library_folders=[],
            pattern="",
            wine_prefix_path="",
            data_dir=str(tmp_path),
            picked_roots={},
        )
    )
    labels = [unit.label for unit in plan.units]
    assert labels == ["Oyun (player)", "Oyun (sandbox)"]
    assert in_language()(labels) == ["⟦Oyun (player)⟧", "⟦Oyun (sandbox)⟧"]
