# SPDX-License-Identifier: GPL-3.0-or-later
"""Memory for unpacking: what an archive needs, what the machine or its
container can give, and what 7-Zip is told."""

from __future__ import annotations

import subprocess
import sys
import threading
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
    assert um.seven_zip_switches((25, 1), 600 * MiB) == ["-mmemuse=600m"]
    assert um.seven_zip_switches((21, 6), 600 * MiB) == ["-mmemuse=600m"]
    # Before 21.06 there is no -mmemuse: 7-Zip runs as it always did.
    assert um.seven_zip_switches((21, 5), 600 * MiB) == []
    assert um.seven_zip_switches((16, 2), 100 * MiB) == []
    assert um.seven_zip_switches(None, 100 * MiB) == []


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
    arcstats = tmp_path / "arcstats"
    room, swap = um._meminfo(str(meminfo), str(arcstats))  # pyright: ignore[reportPrivateUsage]
    assert room == um.Room(1024000 * 1024, 1280000 * 1024, container=False)
    assert swap == 256000 * 1024


def test_zfs_cache_keeps_an_archive_from_being_refused(tmp_path):
    """MemAvailable leaves out ZFS's cache, which shrinks on demand."""
    meminfo = tmp_path / "meminfo"
    _write(meminfo, f"MemAvailable: {500 * 1024} kB\nSwapFree: 0 kB\n")
    arcstats = tmp_path / "arcstats"
    _write(
        arcstats,
        "13 1 0x01 147 39984 8210915349 906311586\n"
        + "name                            type data\n"
        + f"c_min                           4    {512 * MiB}\n"
        + f"size                            4    {4608 * MiB}\n",
    )
    room, swap = um._meminfo(str(meminfo), str(arcstats))  # pyright: ignore[reportPrivateUsage]
    assert room == um.Room(500 * MiB, 4596 * MiB, container=False)
    assert swap == 0
    # Not refused, and one thread: the cache is not planned on.
    assert um.budget_for(1536 * MiB, room) == 1536 * MiB + um.OVERHEAD


def test_the_tighter_bound_takes_the_least_of_each_figure():
    host = um.Room(1024 * MiB, 20480 * MiB, container=False)
    container = um.Room(8192 * MiB, 10240 * MiB, container=True)
    expected = um.Room(1024 * MiB, 10240 * MiB, container=True)
    assert host.tighter(container) == container.tighter(host) == expected
    assert host.tighter(None) == host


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
    room = um._cgroup_room(512 * MiB, str(proc), str(tmp_path / "sys"))  # pyright: ignore[reportPrivateUsage]
    # v1 limits swap only through memsw, which is not read: the machine's
    # free swap counts.
    assert room == um.Room(524 * MiB, 1036 * MiB, container=True)


def test_no_limit_means_no_cgroup_room(tmp_path):
    proc = tmp_path / "cgroup"
    _write(proc, "4:memory:/\n")
    memory = tmp_path / "sys" / "memory"
    _write(memory / "memory.limit_in_bytes", str(9223372036854771712))
    _write(memory / "memory.usage_in_bytes", str(600 * MiB))
    assert um._cgroup_room(0, str(proc), str(tmp_path / "sys")) is None  # pyright: ignore[reportPrivateUsage]


def test_measure_is_unknown_off_linux_and_windows():
    assert um.measure("darwin") is None


# --- Taking turns ----------------------------------------------------------


class _Cancelled(Exception):
    pass


def _room(free: int, possible: int | None = None) -> um.Room:
    return um.Room(free, free if possible is None else possible, container=True)


def test_alone_it_gets_most_of_the_free_memory():
    # An eighth stays free for the rest, at least 128 MiB.
    assert um.budget_for(100 * MiB, _room(1000 * MiB)) == 872 * MiB
    assert um.budget_for(100 * MiB, _room(8192 * MiB)) == 7168 * MiB


def test_too_big_for_the_machine_is_refused_before_it_starts():
    with pytest.raises(um.NotEnoughMemory) as caught:
        _ = um.budget_for(1024 * MiB, _room(300 * MiB))
    assert "about 1.0 GiB" in str(caught.value)
    assert "this container can give about 300 MiB" in str(caught.value)


def test_swap_lets_it_run_on_one_thread():
    budget = um.budget_for(1024 * MiB, _room(300 * MiB, 2048 * MiB))
    assert budget == 1024 * MiB + um.OVERHEAD


def test_windows_is_never_refused_up_front():
    """Windows fails the allocation instead of killing 7-Zip, and can grow
    its page file: too little memory means one thread, not a refusal."""
    room = um.Room(300 * MiB, 300 * MiB, container=False, kills=False)
    assert um.budget_for(1024 * MiB, room) == 1024 * MiB + um.OVERHEAD


def test_unknown_memory_gives_no_budget():
    assert um.budget_for(1024 * MiB, None) is None


@pytest.mark.skipif(
    not (sys.platform == "win32" or sys.platform.startswith("linux")),
    reason="memory is measured on Linux and Windows only",
)
def test_measure_this_machine():
    room = um.measure()
    assert room is not None
    assert 0 < room.free <= room.possible
    assert room.kills is (sys.platform != "win32")


def test_extractions_take_turns_and_each_measures_after_the_one_before():
    measured: list[str] = []
    order: list[str] = []

    def room() -> um.Room:
        measured.append("measure")
        return _room(1000 * MiB)

    with um.budget(400 * MiB, None, _Cancelled, room=room):

        def second() -> None:
            with um.budget(400 * MiB, None, _Cancelled, room=room):
                order.append("second")

        thread = threading.Thread(target=second)
        thread.start()
        thread.join(0.3)
        # Still waiting, and it has not measured yet.
        assert thread.is_alive() and measured == ["measure"]
        order.append("first done")
    thread.join(5)
    assert order == ["first done", "second"]
    assert measured == ["measure", "measure"]


def test_a_waiting_extraction_can_be_cancelled():
    cancel = threading.Event()
    with um.budget(400 * MiB, None, _Cancelled, room=lambda: _room(1000 * MiB)):
        cancel.set()
        with pytest.raises(_Cancelled):
            with um.budget(400 * MiB, cancel, _Cancelled, room=lambda: None):
                pass
    # The turn was given back: the next one runs at once.
    with um.budget(1, None, _Cancelled, room=lambda: None) as budget:
        assert budget is None


def test_a_refusal_gives_the_turn_back():
    with pytest.raises(um.NotEnoughMemory):
        with um.budget(1024 * MiB, None, _Cancelled, room=lambda: _room(100 * MiB)):
            pass
    with um.budget(1, None, _Cancelled, room=lambda: None) as budget:
        assert budget is None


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
    return calls, state


def _extract_args(calls: list[list[str]]) -> list[list[str]]:
    return [args for args in calls if args and args[0] == "x"]


def test_seven_zip_gets_a_memory_budget(tmp_path, seven_zip, monkeypatch):
    calls, _state = seven_zip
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


# --- With a real 7-Zip -----------------------------------------------------


@pytest.fixture
def real_archive(tmp_path):
    """A small 7z archive made by the 7-Zip on this machine."""
    archive = tmp_path / "game.7z"
    tool = ai.find_7zip_tool(str(archive))
    if tool is None or ai._tool_basename(tool) == "bsdtar":  # pyright: ignore[reportPrivateUsage]
        pytest.skip("7-Zip is not installed")
    source = tmp_path / "src" / "Game"
    source.mkdir(parents=True)
    _ = (source / "readme.txt").write_text("words " * 50_000)
    made = subprocess.run(
        [tool, "a", "-t7z", "-mx1", "-md=1m", str(archive), str(source)],
        capture_output=True,
        check=False,
    )
    assert made.returncode == 0, made.stdout
    listing: list[str] = []
    _ = ai.list_tool_entries(tool, str(archive), listing=listing)
    text = "\n".join(listing)
    return tool, archive, um.seven_zip_version(text), um.dictionary_size(text)


def _spy_memory_args(monkeypatch) -> list[list[str]]:
    seen: list[list[str]] = []
    run = ai._run_extraction  # pyright: ignore[reportPrivateUsage]

    def spy(*args, **kwargs):
        seen.append(list(kwargs["memory_args"]))
        return run(*args, **kwargs)

    monkeypatch.setattr(ai, "_run_extraction", spy)
    return seen


def test_real_seven_zip_takes_the_budget(tmp_path, real_archive, monkeypatch):
    """This machine's memory and 7-Zip, end to end."""
    tool, archive, version, _dictionary = real_archive
    seen = _spy_memory_args(monkeypatch)
    out = tmp_path / "out"
    assert ai.extract_with_tool(tool, str(archive), str(out)) >= 1
    assert (out / "Game" / "readme.txt").read_text() == "words " * 50_000
    if version is not None and version >= (21, 6) and um.measure() is not None:
        assert any(arg.startswith("-mmemuse=") for arg in seen[-1])


def test_real_seven_zip_unpacks_with_the_least_budget(
    tmp_path, real_archive, monkeypatch
):
    """A budget below what one thread needs: 7-Zip decodes on one thread
    rather than refusing."""
    tool, archive, version, dictionary = real_archive
    if version is None or version < (21, 6):
        pytest.skip("this 7-Zip has no -mmemuse")
    seen = _spy_memory_args(monkeypatch)
    monkeypatch.setattr(
        um, "measure", lambda platform=None: um.Room(20 * MiB, 20 * MiB, True)
    )
    out = tmp_path / "out"
    assert ai.extract_with_tool(tool, str(archive), str(out)) >= 1
    assert (out / "Game" / "readme.txt").read_text() == "words " * 50_000
    assert seen[-1] == [f"-mmemuse={(um.OVERHEAD + dictionary) // MiB}m"]
