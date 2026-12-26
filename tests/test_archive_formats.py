# SPDX-License-Identifier: GPL-3.0-or-later
import bz2
import gzip
import io
import lzma
import tarfile

import pytest

from core.archive_formats import (
    accepted_single_files,
    archive_family,
    archive_suffix,
    looks_like_archive,
    looks_like_single_file,
    single_file_suffix,
    split_archive_name,
    split_download_name,
)


def _plain_tar() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        data = b"hello"
        info = tarfile.TarInfo("Game/readme.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize(
    ("name", "suffix", "family"),
    [
        ("Game-1.0-linux.tar.bz2", ".tar.bz2", "tar"),
        ("Game-1.0-linux.TAR.BZ2", ".tar.bz2", "tar"),
        ("Game.tar.gz", ".tar.gz", "tar"),
        ("Game.tar.xz", ".tar.xz", "tar"),
        ("Game.tar", ".tar", "tar"),
        ("Game.tgz", ".tgz", "tar"),
        ("Game.TBZ", ".tbz", "tar"),
        ("Game.tbz2", ".tbz2", "tar"),
        ("Game.txz", ".txz", "tar"),
        ("Game.zip", ".zip", "zip"),
        ("Game.7Z", ".7z", "7z"),
        ("Game.rar", ".rar", "rar"),
        ("Game.bz2", "", ""),
        ("Game.gz", "", ""),
        ("Game.tar.zst", "", ""),
        ("Game.tar.bz2.crdownload", "", ""),
        ("Game", "", ""),
    ],
)
def test_archive_suffix_and_family(name: str, suffix: str, family: str) -> None:
    assert archive_suffix(name) == suffix
    assert archive_family(name) == family


def test_split_archive_name_keeps_full_suffix_and_case() -> None:
    assert split_archive_name("Game-1.0.tar.bz2") == ("Game-1.0", ".tar.bz2")
    assert split_archive_name("Game-1.0.TAR.GZ") == ("Game-1.0", ".TAR.GZ")
    assert split_archive_name("Game-1.0.zip") == ("Game-1.0", ".zip")
    assert split_archive_name("Game-1.0.bz2") == ("Game-1.0.bz2", "")


@pytest.mark.parametrize(
    ("head", "suffix"),
    [
        (b"PK\x03\x04rest", ".zip"),
        (b"7z\xbc\xaf\x27\x1crest", ".7z"),
        (b"Rar!\x1a\x07\x00", ".rar"),
        (gzip.compress(b"x"), ".tar.gz"),
        (bz2.compress(b"x"), ".tar.bz2"),
        (lzma.compress(b"x"), ".tar.xz"),
        (_plain_tar()[:512], ".tar"),
        # tarfile reads the compression from the content, so any tar
        # signature passes for any tar suffix.
        (bz2.compress(b"x"), ".TGZ"),
        (gzip.compress(b"x"), ".txz"),
    ],
)
def test_looks_like_archive_accepts_signatures(head: bytes, suffix: str) -> None:
    assert looks_like_archive(head, suffix)


@pytest.mark.parametrize(
    "suffix", [".zip", ".7z", ".rar", ".tar", ".tar.gz", ".tar.bz2", ".tar.xz", ".tgz"]
)
def test_looks_like_archive_rejects_html(suffix: str) -> None:
    page = b"<!DOCTYPE html><html><head><title>Download</title></head>" + b" " * 600
    assert not looks_like_archive(page[:512], suffix)


def test_looks_like_archive_rejects_wrong_family() -> None:
    assert not looks_like_archive(b"PK\x03\x04", ".tar.gz")
    assert not looks_like_archive(gzip.compress(b"x"), ".zip")
    assert not looks_like_archive(b"PK\x03\x04", ".bz2")


@pytest.mark.parametrize(
    ("name", "suffix"),
    [
        ("Game.exe", ".exe"),
        ("GAME.EXE", ".exe"),
        ("Game-1.2.swf", ".swf"),
        ("Game.Jar", ".jar"),
        ("Game-1.0.AppImage", ".appimage"),
        ("Game.html", ""),
        ("Game.htm", ""),
        ("Game.part1.exe", ""),
        ("Game.apk", ""),
        ("Game.sh", ""),
        ("Game.zip", ""),
        (".exe", ""),
        ("exe", ""),
        ("", ""),
    ],
)
def test_single_file_suffix_on_linux(name: str, suffix: str) -> None:
    assert single_file_suffix(name, platform="linux") == suffix
    # Mods, recipes and multi-part detection must not start to accept programs.
    if suffix:
        assert archive_suffix(name) == "" and archive_family(name) == ""


def test_part_program_stays_an_archive() -> None:
    assert archive_suffix("RJ01.part1.exe") == ".exe"
    assert archive_family("RJ01.part1.exe") == "rar"
    assert single_file_suffix("RJ01.PART1.EXE", by_hand=True) == ""


def test_web_pages_only_by_hand() -> None:
    assert single_file_suffix("Story.HTML", by_hand=True) == ".html"
    assert single_file_suffix("Story.htm", by_hand=True) == ".htm"
    assert ".html" not in accepted_single_files(by_hand=False, platform="linux")


def test_appimage_only_on_linux() -> None:
    for by_hand in (True, False):
        assert single_file_suffix("G.AppImage", by_hand=by_hand, platform="win32") == ""
        assert single_file_suffix("G.exe", by_hand=by_hand, platform="win32") == ".exe"
    assert accepted_single_files(platform="win32") == [
        ".exe",
        ".swf",
        ".jar",
        ".html",
        ".htm",
    ]
    assert ".AppImage" in accepted_single_files(platform="linux")


@pytest.mark.parametrize(
    ("suffix", "head"),
    [
        (".exe", b"MZ\x90\0"),
        (".swf", b"FWS\x09"),
        (".swf", b"CWS\x09"),
        (".swf", b"ZWS\x09"),
        (".jar", b"PK\x03\x04"),
        (".appimage", b"\x7fELF\x02\x01\x01\0AI\x02"),
    ],
)
def test_single_file_signatures(suffix: str, head: bytes) -> None:
    assert looks_like_single_file(head, suffix)
    assert looks_like_single_file(head, suffix.upper())
    for wrong in (b"", b"<!DOCTYPE html>", b"\x7fELF\x02\x01\x01\0\0\0\0"):
        assert not looks_like_single_file(wrong, suffix)


def test_web_page_and_other_suffixes_have_no_signature() -> None:
    assert not looks_like_single_file(b"<!DOCTYPE html>", ".html")
    assert not looks_like_single_file(b"MZ", ".zip")


def test_split_download_name() -> None:
    assert split_download_name("Game-1.0.EXE") == ("Game-1.0", ".EXE")
    assert split_download_name("G.AppImage") == ("G", ".AppImage")
    assert split_download_name("G.tar.gz") == ("G", ".tar.gz")
    assert split_download_name("G.part1.exe") == ("G.part1", ".exe")
    assert split_download_name("G.apk") == ("G.apk", "")
