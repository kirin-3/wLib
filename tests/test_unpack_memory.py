# SPDX-License-Identifier: GPL-3.0-or-later
"""Memory for unpacking: what an archive needs, what the machine or its
container can give, and what 7-Zip is told."""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

import pytest

import core.archive_install as ai
from core import unpack_memory as um

MiB = um.MiB


def _seven_zip_listing(
    *members: tuple[str, int, str, str], version: str = "7-Zip 25.01 (x64)"
) -> str:
    """`7z l -slt` output for (path, size, method, block) members."""
    lines = [
        f"{version} : Copyright (c) 1999-2025 Igor Pavlov : 2025-08-03",
        "",
        "--",
        "Path = /a/game.7z",
        "Type = 7z",
        "Method = LZMA2:192m",
        "Solid = +",
        "",
        "----------",
    ]
    for path, size, method, block in members:
        lines += [
            f"Path = {path}",
            f"Size = {size}",
            "Packed Size =",
            f"Method = {method}",
            f"Block = {block}",
            "",
        ]
    return "\n".join(lines)


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("LZMA2:384m", 384 * MiB),
        ("BCJ2 LZMA2:1536m LZMA:20", 1536 * MiB),
        ("LZMA:24", 16 * MiB),
        ("LZMA2:30", 1024 * MiB),
        ("PPMD:o32:mem192m", 192 * MiB),
        ("PPMD:o6:mem24", 16 * MiB),
        ("v6:m3:128M", 128 * MiB),
        ("m3:28", 256 * MiB),  # 7-Zip 23 on RAR5: the window in bits
        ("v5:m5:4G AES", 4096 * MiB),
        ("Deflate", 0),
        ("Copy", 0),
    ],
)
def test_the_method_names_the_memory(method, expected):
    listing = _seven_zip_listing(("Game.exe", 8 * 1024 * MiB, method, "0"))
    assert um.dictionary_size(listing) == expected


def test_a_dictionary_is_never_larger_than_its_block():
    listing = _seven_zip_listing(
        ("a.bin", 100 * MiB, "LZMA2:384m", "0"),
        ("b.bin", 50 * MiB, "LZMA2:384m", "0"),
        ("small.txt", 10, "LZMA2:384m", "1"),
    )
    # Block 0 unpacks 150 MiB, so the decoder never takes more.
    assert um.dictionary_size(listing) == 150 * MiB
    assert um.window_size(listing) == 384 * MiB


def test_ppmd_takes_its_whole_model():
    listing = _seven_zip_listing(("a.txt", 10, "PPMD:o32:mem192m", "0"))
    assert um.dictionary_size(listing) == 192 * MiB


def test_a_listing_without_sizes_is_not_capped():
    assert um.dictionary_size("Path = game.7z\nMethod = LZMA2:1536m\n") == 1536 * MiB


def test_unrar_technical_listing():
    listing = """
UNRAR 7.00 freeware      Copyright (c) 1993-2024 Alexander Roshal

Archive: game.rar
Details: RAR 5, solid

        Name: Game/data.pak
        Type: File
        Size: 3221225472
 Compression: RAR 5.0(v50) -m3 -md=1G

        Name: Game/readme.txt
        Type: File
        Size: 100
 Compression: RAR 5.0(v50) -m3 -md=1G
"""
    assert um.dictionary_size(listing) == 1024 * MiB


def test_a_solid_rar_listed_by_unrar_caps_by_the_whole_archive():
    # unrar 7.12 on a solid archive: the first member has no "solid" flag.
    member = """
        Name: src/data{n}.bin
        Type: File
        Size: 101882158
 Compression: RAR 5.0(v50) -m3 -md=256m
"""
    listing = (
        "\nUNRAR 7.12 freeware\n\nArchive: solid256.rar\nDetails: RAR 5, solid\n"
        + "".join(member.format(n=n) for n in range(6))
    )
    assert um.dictionary_size(listing) == 256 * MiB


def test_a_solid_rar_listed_by_seven_zip():
    listing = "Path = solid256.rar\nType = Rar5\nSolid = +\n\n----------\n" + "".join(
        f"Path = src/data{n}.bin\nSize = 101882158\nSolid = {'+' if n else '-'}\n"
        + "Method = m3:28\n\n"
        for n in range(6)
    )
    assert um.dictionary_size(listing) == 256 * MiB
    assert not um.is_7z_archive(listing)


def test_a_non_solid_rar_caps_each_file():
    listing = """
Archive: game.rar
Details: RAR 5

        Name: a.txt
        Size: 1000
 Compression: RAR 5.0(v50) -m3 -md=256M
"""
    assert um.dictionary_size(listing) == MiB


@pytest.mark.parametrize(
    ("banner", "expected"),
    [
        ("7-Zip 25.01 (x64) : Copyright", (25, 1)),
        ("7-Zip (a) 23.01 (x64) : Copyright", (23, 1)),
        ("7-Zip [64] 16.02 : Copyright (c) 1999-2016", (16, 2)),
        ("7-Zip 19.00 (x64) : Copyright", (19, 0)),
        ("UNRAR 7.00 freeware", None),
    ],
)
def test_seven_zip_version(banner, expected):
    assert um.seven_zip_version(f"\n{banner}\n") == expected


def test_only_7z_and_xz_decode_on_threads():
    assert um.is_7z_archive("Type = 7z\n")
    assert um.is_7z_archive("Type = xz\n")
    assert not um.is_7z_archive("Type = zip\n")
    assert not um.is_7z_archive("Type = Rar5\n")


def test_switches_by_version():
    window = 192 * MiB
    assert um.seven_zip_switches((25, 1), window, 600 * MiB, 8) == ["-mmemuse=600m"]
    assert um.seven_zip_switches((21, 6), window, 600 * MiB, 8) == ["-mmemuse=600m"]
    # 18.00 to 21.05 have no -mmemuse: threads that fit (528 MiB each here).
    assert um.seven_zip_switches((19, 0), window, 600 * MiB, 8) == ["-mmt=1"]
    assert um.seven_zip_switches((19, 0), window, 1200 * MiB, 8) == ["-mmt=2"]
    assert um.seven_zip_switches((19, 0), window, 64 * 1024 * MiB, 8) == []
    # Older builds decode on one thread anyway.
    assert um.seven_zip_switches((16, 2), window, 100 * MiB, 8) == []
    assert um.seven_zip_switches(None, window, 100 * MiB, 8) == []


def test_estimated_use():
    window = 192 * MiB
    single = window + um.OVERHEAD
    assert um.estimated_use(window, window, 300 * MiB, 8) == single
    two = um.estimated_use(window, window, 1100 * MiB, 8)
    assert 1000 * MiB < two <= 1100 * MiB
    assert um.estimated_use(window, window, 64 * 1024 * MiB, 1) == single


# --- Measuring -------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text)


def test_meminfo(tmp_path):
    meminfo = tmp_path / "meminfo"
    _write(
        meminfo,
        "MemTotal: 2048000 kB\nMemAvailable: 1024000 kB\n"
        + "SwapTotal: 512000 kB\nSwapFree: 256000 kB\n",
    )
    room, swap = um._meminfo(str(meminfo), str(tmp_path / "none"))  # pyright: ignore[reportPrivateUsage]
    assert room == um.Room(1024000 * 1024, 1280000 * 1024, container=False)
    assert swap == 256000 * 1024


def test_cgroup_v2_limit_counts_cache_and_swap(tmp_path):
    proc = tmp_path / "cgroup"
    _write(proc, "0::/docker/abc\n")
    root = tmp_path / "sys"
    # A container sees its own cgroup at the root.
    _write(root / "memory.max", str(500 * MiB))
    _write(root / "memory.current", str(300 * MiB))
    _write(root / "memory.stat", f"anon 1\ninactive_file {50 * MiB}\n")
    _write(root / "memory.swap.max", "0")
    _write(root / "memory.swap.current", "0")
    room = um._cgroup_room(GIB := 1024 * MiB, str(proc), str(root))  # pyright: ignore[reportPrivateUsage]
    assert room == um.Room(250 * MiB, 250 * MiB, container=True)
    _write(root / "memory.swap.max", "max")
    room = um._cgroup_room(GIB, str(proc), str(root))  # pyright: ignore[reportPrivateUsage]
    assert room == um.Room(250 * MiB, 250 * MiB + GIB, container=True)


def test_zfs_cache_counts_as_free(tmp_path):
    meminfo = tmp_path / "meminfo"
    _write(meminfo, "MemAvailable: 1024000 kB\nSwapFree: 0 kB\n")
    arcstats = tmp_path / "arcstats"
    _write(
        arcstats,
        "13 1 0x01 123 33456 1 2\nname type data\n"
        + f"size 4 {3000 * MiB}\nc_min 4 {1000 * MiB}\n",
    )
    room, _swap = um._meminfo(str(meminfo), str(arcstats))  # pyright: ignore[reportPrivateUsage]
    assert room is not None
    assert room.free == 1024000 * 1024 + 2000 * MiB


def test_cgroup_cache_read_twice_is_free_too(tmp_path):
    """A 1 GiB container that wrote and read a 600 MiB file: the cache is
    active, and the kernel still drops it (measured in Docker)."""
    proc = tmp_path / "cgroup"
    _write(proc, "4:memory:/docker/abc\n")
    memory = tmp_path / "sys" / "memory"
    _write(memory / "memory.limit_in_bytes", str(1024 * MiB))
    _write(memory / "memory.usage_in_bytes", str(638 * MiB))
    _write(
        memory / "memory.stat",
        f"total_active_file {601 * MiB}\ntotal_inactive_file {8 * MiB}\n"
        + f"total_dirty {20 * MiB}\ntotal_writeback 0\n",
    )
    room = um._cgroup_room(0, str(proc), str(tmp_path / "sys"))  # pyright: ignore[reportPrivateUsage]
    # Not yet written to disk: not free yet.
    assert room == um.Room(975 * MiB, 975 * MiB, container=True)


def test_cgroup_v2_dirty_file_cache_is_not_free(tmp_path):
    proc = tmp_path / "cgroup"
    _write(proc, "0::/\n")
    root = tmp_path / "sys"
    _write(root / "memory.max", str(1024 * MiB))
    _write(root / "memory.current", str(800 * MiB))
    _write(
        root / "memory.stat",
        f"active_file {300 * MiB}\ninactive_file {200 * MiB}\n"
        + f"file_dirty {100 * MiB}\nfile_writeback {50 * MiB}\n",
    )
    room = um._cgroup_room(0, str(proc), str(root))  # pyright: ignore[reportPrivateUsage]
    assert room == um.Room(574 * MiB, 574 * MiB, container=True)


def test_cgroup_v2_takes_the_tightest_parent(tmp_path):
    proc = tmp_path / "cgroup"
    _write(proc, "0::/system.slice/wlib.service\n")
    root = tmp_path / "sys"
    service = root / "system.slice" / "wlib.service"
    _write(service / "memory.max", "max")
    _write(service / "memory.current", str(100 * MiB))
    _write(root / "system.slice" / "memory.max", str(400 * MiB))
    _write(root / "system.slice" / "memory.current", str(300 * MiB))
    room = um._cgroup_room(0, str(proc), str(root))  # pyright: ignore[reportPrivateUsage]
    assert room == um.Room(100 * MiB, 100 * MiB, container=True)


def test_cgroup_v1(tmp_path):
    proc = tmp_path / "cgroup"
    _write(proc, "4:memory:/docker/abc\n3:cpu:/docker/abc\n")
    memory = tmp_path / "sys" / "memory"
    _write(memory / "memory.limit_in_bytes", str(1024 * MiB))
    _write(memory / "memory.usage_in_bytes", str(600 * MiB))
    _write(memory / "memory.stat", f"total_inactive_file {100 * MiB}\n")
    _write(memory / "memory.memsw.limit_in_bytes", str(1024 * MiB))
    _write(memory / "memory.memsw.usage_in_bytes", str(600 * MiB))
    room = um._cgroup_room(512 * MiB, str(proc), str(tmp_path / "sys"))  # pyright: ignore[reportPrivateUsage]
    assert room == um.Room(524 * MiB, 524 * MiB, container=True)


def test_no_limit_means_no_cgroup_room(tmp_path):
    proc = tmp_path / "cgroup"
    _write(proc, "4:memory:/\n")
    memory = tmp_path / "sys" / "memory"
    _write(memory / "memory.limit_in_bytes", str(9223372036854771712))
    _write(memory / "memory.usage_in_bytes", str(600 * MiB))
    assert um._cgroup_room(0, str(proc), str(tmp_path / "sys")) is None  # pyright: ignore[reportPrivateUsage]


def test_measure_is_unknown_off_linux_and_windows():
    assert um.measure("darwin") is None


# --- The gate --------------------------------------------------------------


class _Cancelled(Exception):
    pass


def _room(free: int, possible: int | None = None):
    return lambda: um.Room(free, free if possible is None else possible, container=True)


def test_alone_it_gets_most_of_the_free_memory():
    gate = um._Gate()  # pyright: ignore[reportPrivateUsage]
    with gate.budget(100 * MiB, None, _Cancelled, room=_room(1000 * MiB)) as budget:
        # An eighth stays free for the rest, at least 128 MiB.
        assert budget == 872 * MiB


def test_too_big_for_the_machine_is_refused_before_it_starts():
    gate = um._Gate()  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(um.NotEnoughMemory) as caught:
        with gate.budget(1024 * MiB, None, _Cancelled, room=_room(300 * MiB)):
            pass
    assert "about 1.0 GiB" in str(caught.value)
    assert "this container can give about 300 MiB" in str(caught.value)


def test_swap_lets_it_run_on_one_thread():
    gate = um._Gate()  # pyright: ignore[reportPrivateUsage]
    room = _room(300 * MiB, 2048 * MiB)
    with gate.budget(1024 * MiB, None, _Cancelled, room=room) as budget:
        assert budget == 1024 * MiB + um.OVERHEAD


def test_unknown_memory_gives_no_budget():
    gate = um._Gate()  # pyright: ignore[reportPrivateUsage]
    with gate.budget(1024 * MiB, None, _Cancelled, room=lambda: None) as budget:
        assert budget is None


def test_next_to_another_it_takes_one_thread_or_waits():
    gate = um._Gate()  # pyright: ignore[reportPrivateUsage]
    room = _room(600 * MiB)
    order: list[str] = []
    with gate.budget(200 * MiB, None, _Cancelled, room=room):
        # Fits next to the first: one thread, the least it needs.
        with gate.budget(100 * MiB, None, _Cancelled, room=room) as budget:
            assert budget == 100 * MiB + um.OVERHEAD

        def big() -> None:
            with gate.budget(400 * MiB, None, _Cancelled, room=room):
                order.append("big")

        thread = threading.Thread(target=big)
        thread.start()
        time.sleep(0.2)
        order.append("first done")
    thread.join(5)
    assert order == ["first done", "big"]


def test_a_waiting_extraction_can_be_cancelled():
    gate = um._Gate()  # pyright: ignore[reportPrivateUsage]
    room = _room(600 * MiB)
    cancel = threading.Event()
    with gate.budget(400 * MiB, None, _Cancelled, room=room):
        cancel.set()
        with pytest.raises(_Cancelled):
            with gate.budget(400 * MiB, cancel, _Cancelled, room=room):
                pass


# --- In extract_with_tool --------------------------------------------------


@pytest.fixture
def seven_zip(monkeypatch):
    calls: list[list[str]] = []
    state = {
        "extract_code": 0,
        "listing": _seven_zip_listing(("Game.exe", 1024 * MiB, "LZMA2:192m", "0")),
    }

    def run(tool, args, env):
        calls.append(list(args))
        if args[:2] == ["l", "-slt"]:
            return subprocess.CompletedProcess([tool, *args], 0, state["listing"], "")
        code = state["extract_code"]
        if code and any(arg.startswith("-mmemuse") for arg in args):
            return subprocess.CompletedProcess([tool, *args], code, "", "bad switch")
        return subprocess.CompletedProcess([tool, *args], 0, "", "")

    monkeypatch.setattr(ai, "_run_tool", run)
    monkeypatch.setattr(ai, "check_symlinks_inside_staging", lambda folder: None)
    monkeypatch.setattr(
        um, "measure", lambda platform=None: um.Room(800 * MiB, 800 * MiB, True)
    )
    monkeypatch.setattr(um.GATE, "budget", um._Gate().budget)  # pyright: ignore[reportPrivateUsage]
    return calls, state


def _extract_args(calls: list[list[str]]) -> list[list[str]]:
    return [args for args in calls if args and args[0] == "x"]


def test_seven_zip_gets_a_memory_budget(tmp_path, seven_zip, monkeypatch):
    calls, _state = seven_zip
    monkeypatch.setattr(um.GATE, "budget", um._Gate().budget)  # pyright: ignore[reportPrivateUsage]
    _ = ai.extract_with_tool("7z", str(tmp_path / "game.7z"), str(tmp_path / "out"))
    (args,) = _extract_args(calls)
    assert "-mmemuse=672m" in args


def test_a_seven_zip_without_the_switch_runs_as_before(tmp_path, seven_zip):
    calls, state = seven_zip
    state["extract_code"] = 7
    _ = ai.extract_with_tool("7z", str(tmp_path / "game.7z"), str(tmp_path / "out"))
    first, second = _extract_args(calls)
    assert "-mmemuse=672m" in first
    assert not any(arg.startswith("-mmemuse") for arg in second)


def test_an_archive_too_big_is_refused_with_a_message(tmp_path, seven_zip):
    _calls, state = seven_zip
    state["listing"] = _seven_zip_listing(("Game.exe", 4096 * MiB, "LZMA2:1536m", "0"))
    with pytest.raises(ai.ArchiveInstallError) as caught:
        _ = ai.extract_with_tool("7z", str(tmp_path / "game.7z"), str(tmp_path / "out"))
    message = str(caught.value)
    assert message.startswith("Not enough memory to unpack this archive")
    assert "1.5 GiB" in message and "800 MiB" in message


def test_zip_archives_get_no_switch(tmp_path, seven_zip):
    calls, state = seven_zip
    state["listing"] = state["listing"].replace("Type = 7z", "Type = zip")
    _ = ai.extract_with_tool("7z", str(tmp_path / "game.zip"), str(tmp_path / "out"))
    (args,) = _extract_args(calls)
    assert not any(arg.startswith("-mm") for arg in args)
