# SPDX-License-Identifier: GPL-3.0-or-later
"""DLsite purchase downloads through a local HTTP server (design D4)."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.request import Request, urlopen

import pytest

from core import dlsite_account
from core.downloads.hosts import dlsite as dlsite_host
from core.downloads.manager import DONE, FAILED, STOPPED, DownloadManager
from core.downloads.pacing import SpeedLimiter

WORKNO = "RJ01609862"
SITE = "maniax"
PAGE = dlsite_host.page_url(SITE, WORKNO)


def _part(index: int, size: int) -> bytes:
    head = b"MZ" if index == 0 else b"Rar!\x1a\x07\x01\x00"
    return head + bytes([65 + index]) * (size - len(head))


class _Server:
    """Serves a DLsite download page and its part files; records Range requests."""

    def __init__(self, parts: list[tuple[str, bytes]], *, html: bool = True) -> None:
        self.parts = parts
        self.html = html
        self.page_status = 200
        self.slow = threading.Event()
        self.ranges: list[str] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                _ = (format, args)

            def do_GET(self) -> None:  # noqa: N802
                if (
                    self.path.endswith(f"/product_id/{WORKNO}.html")
                    and "/number/" not in self.path
                ):
                    if server.page_status != 200:
                        self.send_error(server.page_status)
                        return
                    if not server.html:
                        self._file(0)
                        return
                    links = "".join(
                        f'<a href="/{SITE}/download/=/number/{n + 1}/product_id/{WORKNO}.html">Part {n + 1}</a>'
                        for n in range(len(server.parts))
                    )
                    body = f"<html><body>{links}</body></html>".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    _ = self.wfile.write(body)
                    return
                if "/number/" in self.path:
                    number = int(self.path.split("/number/")[1].split("/")[0])
                    # DLsite redirects each part to its file host.
                    self.send_response(302)
                    self.send_header("Location", f"/files/{number - 1}")
                    self.end_headers()
                    return
                if self.path.startswith("/files/"):
                    self._file(int(self.path.rsplit("/", 1)[1]))
                    return
                self.send_error(404)

            def _file(self, index: int) -> None:
                name, data = server.parts[index]
                start = 0
                wanted = self.headers.get("Range")
                if wanted:
                    server.ranges.append(f"{index}:{wanted}")
                    start = int(wanted.split("=")[1].split("-")[0])
                    self.send_response(206)
                    self.send_header(
                        "Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}"
                    )
                else:
                    self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header(
                    "Content-Disposition", f'attachment; filename="{name}"'
                )
                self.send_header("Content-Length", str(len(data) - start))
                self.end_headers()
                chunk = 4096
                for offset in range(start, len(data), chunk):
                    try:
                        _ = self.wfile.write(data[offset : offset + chunk])
                    except OSError:
                        return
                    if server.slow.is_set():
                        time.sleep(0.002)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Server]:
    parts = [
        (f"{WORKNO}.part1.exe", _part(0, 300_000)),
        (f"{WORKNO}.part2.rar", _part(1, 300_000)),
        (f"{WORKNO}.part3.rar", _part(2, 120_000)),
    ]
    local = _Server(parts)

    def open_response(url: str, *, headers: dict[str, str] | None = None, **_: object):
        local_url = url.replace("https://www.dlsite.com", local.base)
        request = Request(local_url, headers=headers or {})
        return urlopen(request, timeout=10)

    def request(url: str, *, read=None, **_: object):
        with open_response(url) as response:
            final = response.url.replace(local.base, "https://www.dlsite.com")
            return final, (read(response) if read else response.read())

    monkeypatch.setattr(dlsite_account, "open_response", open_response)
    monkeypatch.setattr(dlsite_account, "request", request)
    yield local
    local.close()


def _resolve(progress: object, cancel: object) -> dict[str, object]:
    _ = (progress, cancel)
    parts = dlsite_host.part_urls(SITE, WORKNO)
    return {"ok": True, "url": parts[0], "parts": parts, "workno": WORKNO}


def _wait(
    manager: DownloadManager,
    job_id: str,
    outcomes: tuple[str, ...],
    seconds: float = 10.0,
) -> dict[str, object]:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        snapshot = manager.snapshot(job_id) or {}
        if snapshot.get("outcome") in outcomes and not manager.busy(job_id):
            return snapshot
        time.sleep(0.02)
    raise AssertionError(f"job did not reach {outcomes}: {manager.snapshot(job_id)}")


def test_part_urls_of_a_split_and_a_one_file_work(server: _Server) -> None:
    urls = dlsite_host.part_urls(SITE, WORKNO)
    assert [url.rsplit("/number/", 1)[1].split("/")[0] for url in urls] == [
        "1",
        "2",
        "3",
    ]
    assert all(url.startswith(server.base) is False for url in urls)
    server.html = False
    assert dlsite_host.part_urls(SITE, WORKNO) == [PAGE]


@pytest.mark.parametrize("status", [403, 404])
def test_not_offered_message(server: _Server, status: int) -> None:
    server.page_status = status
    with pytest.raises(
        dlsite_host.DownloadError, match="DLsite did not offer this work"
    ):
        _ = dlsite_host.part_urls(SITE, WORKNO)


def test_three_parts_download_in_order(server: _Server, tmp_path: Path) -> None:
    manager = DownloadManager(SpeedLimiter())
    manager.add("job1", 1, "dlsite", directory=tmp_path)
    manager.run("job1", _resolve)
    snapshot = _wait(manager, "job1", (DONE, FAILED))
    assert snapshot["outcome"] == DONE, snapshot
    names = [Path(str(p)).name for p in cast(list[str], snapshot["archive_parts"])]
    assert names == [f"job1-{name}" for name, _ in server.parts]
    assert Path(str(snapshot["archive_path"])).name == f"job1-{WORKNO}.part1.exe"
    assert (
        snapshot["bytes"]
        == snapshot["total"]
        == sum(len(data) for _, data in server.parts)
    )
    for name, data in server.parts:
        assert (tmp_path / f"job1-{name}").read_bytes() == data


def test_pause_resume_and_restart_continue_each_part(
    server: _Server, tmp_path: Path
) -> None:
    # A part larger than one read (1 MiB), so the pause lands inside it.
    server.parts[1] = (f"{WORKNO}.part2.rar", _part(1, 3_000_000))
    server.slow.set()
    manager = DownloadManager(SpeedLimiter())
    manager.add("job2", 1, "dlsite", directory=tmp_path)
    manager.run("job2", _resolve)
    deadline = time.monotonic() + 10
    while cast(int, (manager.snapshot("job2") or {}).get("bytes", 0)) < 1_348_576:
        assert time.monotonic() < deadline
        time.sleep(0.002)
    assert manager.pause("job2")
    paused = _wait(manager, "job2", (STOPPED,))
    assert paused["stage"] == "paused"
    assert (tmp_path / f"job2-{WORKNO}.part1.exe").is_file()
    print("after pause", sorted(p.name for p in tmp_path.iterdir()), paused)
    # A restart: a new manager reads the parts again; part 1 is kept, part 2 continues.
    server.slow.clear()
    restarted = DownloadManager(SpeedLimiter())
    restarted.add("job2", 1, "dlsite", directory=tmp_path)
    restarted.run("job2", _resolve)
    done = _wait(restarted, "job2", (DONE, FAILED))
    assert done["outcome"] == DONE, done
    assert any(entry.startswith("1:bytes=") for entry in server.ranges)
    for name, data in server.parts:
        assert (tmp_path / f"job2-{name}").read_bytes() == data
    assert not list(tmp_path.glob("*.part")), "no partial file stays"


def test_a_part_that_is_not_an_archive_fails(server: _Server, tmp_path: Path) -> None:
    server.parts[1] = (f"{WORKNO}.part2.rar", b"hello, not a rar volume" * 100)
    manager = DownloadManager(SpeedLimiter())
    manager.add("job3", 1, "dlsite", directory=tmp_path)
    manager.run("job3", _resolve)
    failed = _wait(manager, "job3", (DONE, FAILED))
    assert failed["outcome"] == FAILED
    assert failed["error"] == "file invalid"


def test_expired_session_fails_with_the_sign_in_message(
    monkeypatch, tmp_path: Path
) -> None:
    def expired(url: str, **_: object):
        raise dlsite_account.DlsiteError(dlsite_account.EXPIRED_MESSAGE, "expired")

    monkeypatch.setattr(dlsite_account, "request", expired)
    manager = DownloadManager(SpeedLimiter())
    manager.add("job4", 1, "dlsite", directory=tmp_path)
    manager.run("job4", _resolve)
    failed = _wait(manager, "job4", (DONE, FAILED))
    assert failed["error"] == dlsite_account.EXPIRED_MESSAGE
