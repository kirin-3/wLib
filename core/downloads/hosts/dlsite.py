# SPDX-License-Identifier: GPL-3.0-or-later
"""DLsite purchase downloads (design D4).

A purchase downloads from `https://www.dlsite.com/<site_id>/download/=/product_id/<workno>.html`
with the signed-in session. A one-file work redirects to the file. A work
split in several files answers an HTML page that links one page per part
(`/download/=/number/<n>/product_id/<workno>.html`), each of which redirects
to its file. The queue job holds no URL or cookie: the part URLs are read
again when the job starts. The session goes only to `dlsite.com` hosts
(`core.dlsite_account`).
"""

from __future__ import annotations

import re
from email.message import Message
from http.client import HTTPResponse
from typing import BinaryIO, cast
from urllib.error import HTTPError
from urllib.parse import unquote, urljoin, urlsplit

from core import dlsite_account
from core.dlsite_account import DlsiteError
from core.downloads.transfer import DownloadError, FileInfo, open_range
from core.messages import msg

HOST = "dlsite"
NOT_OFFERED_MESSAGE = msg("downloads.message.dlsite_did_not_offer_work")
PAGE_LIMIT_BYTES = 2 * 1024 * 1024
_WORKNO_RE = re.compile(r"^[A-Z]{2}\d{6,10}$")
_SITE_ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


def valid_work(workno: str, site_id: str) -> bool:
    return bool(_WORKNO_RE.match(workno)) and bool(_SITE_ID_RE.match(site_id))


def page_url(site_id: str, workno: str) -> str:
    return f"https://www.dlsite.com/{site_id}/download/=/product_id/{workno}.html"


def matches(url: str) -> bool:
    """A DLsite download page (the mirror URL the picker holds)."""
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and (parts.hostname or "").lower() == "www.dlsite.com"
        and "/download/=/" in parts.path
    )


def _is_html(response: HTTPResponse) -> bool:
    return "text/html" in str(response.headers.get("Content-Type") or "").lower()


def _part_links(html: str, base_url: str, workno: str) -> list[str]:
    """Part pages linked from a split work's download page, in part order."""
    pattern = re.compile(
        r"""href\s*=\s*["']([^"']*/download/=/number/(\d+)/product_id/"""
        + re.escape(workno)
        + r"""(?:\.html)?[^"']*)["']""",
        re.IGNORECASE,
    )
    found: dict[int, str] = {}
    for match in pattern.finditer(html):
        url = urljoin(base_url, match.group(1).replace("&amp;", "&"))
        if dlsite_account.is_dlsite_host(url):
            _ = found.setdefault(int(match.group(2)), url)
    return [found[number] for number in sorted(found)]


def _error(exc: BaseException) -> DownloadError:
    if isinstance(exc, DlsiteError):
        return DownloadError(str(exc))
    if isinstance(exc, HTTPError) and exc.code in (403, 404, 410):
        exc.close()
        return DownloadError(NOT_OFFERED_MESSAGE)
    if isinstance(exc, HTTPError):
        exc.close()
    return DownloadError(msg("common.message.network_error"))


def part_urls(site_id: str, workno: str) -> list[str]:
    """The URL of each file of the work, in order. Raises DownloadError."""
    if not valid_work(workno, site_id):
        raise DownloadError(NOT_OFFERED_MESSAGE)
    url = page_url(site_id, workno)

    def read(response: HTTPResponse) -> object:
        # A one-file work redirects to the file: read no file bytes here.
        if not _is_html(response):
            return None
        return response.read(PAGE_LIMIT_BYTES).decode("utf-8", "replace")

    try:
        final_url, page = dlsite_account.request(url, read=read)
    except (DlsiteError, HTTPError, OSError) as exc:
        raise _error(exc) from None
    if page is None:
        return [url]
    parts = _part_links(cast(str, page), final_url, workno)
    if not parts:
        raise DownloadError(NOT_OFFERED_MESSAGE)
    return parts


def _file_name(response: HTTPResponse, fallback: str) -> str:
    """The server's file name: Content-Disposition, else the final URL's path."""
    message = Message()
    message["Content-Disposition"] = str(
        response.headers.get("Content-Disposition") or ""
    )
    name = message.get_filename()
    if not name:
        name = unquote(urlsplit(response.url).path.rsplit("/", 1)[-1])
    return name.strip() or fallback


def _size(response: HTTPResponse) -> int | None:
    raw = str(response.headers.get("Content-Length") or "").strip()
    return int(raw) if raw.isdigit() else None


def _open(url: str) -> HTTPResponse:
    try:
        response = dlsite_account.open_response(url)
    except (DlsiteError, HTTPError) as exc:
        raise _error(exc) from None
    except OSError as exc:
        raise DownloadError(msg("common.message.network_error")) from exc
    if _is_html(response):
        # A page in place of the file: DLsite did not hand the file over.
        response.close()
        raise DownloadError(NOT_OFFERED_MESSAGE)
    return response


def probe(url: str, workno: str, index: int) -> FileInfo:
    """Name and size of one part; the stream opens again when the transfer starts."""
    response = _open(url)
    try:
        name = _file_name(response, f"{workno}.part{index + 1}")
        size = _size(response)
    finally:
        response.close()

    def stream() -> BinaryIO:
        return cast(BinaryIO, _open(url))

    def open_with(extra: dict[str, str]) -> BinaryIO:
        # HTTP errors stay raw here: the transfer starts the part over on a
        # refused range (416) and fails on a rate limit, as for other hosts.
        try:
            return cast(BinaryIO, dlsite_account.open_response(url, headers=extra))
        except DlsiteError as exc:
            raise DownloadError(str(exc)) from None

    def resume(offset: int) -> BinaryIO | None:
        return open_range(open_with, offset)

    return FileInfo(
        name=name,
        size=size,
        stream_factory=stream,
        resume_factory=resume,
        resume_key=f"dlsite:{workno}:{index}",
    )
