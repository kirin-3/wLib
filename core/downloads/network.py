# SPDX-License-Identifier: GPL-3.0-or-later
"""Restrict file-host requests and redirects to the selected provider."""

from __future__ import annotations

from http.client import HTTPException, HTTPMessage, HTTPResponse
from typing import IO, cast, final, override
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from core.network_policy import NetworkPolicyBlockedError, assert_network_allowed


def cloudflare_refusal(exc: HTTPError) -> bool:
    """True when Cloudflare refused the client signature (HTTP 403, error code: 1010)."""
    if exc.code != 403:
        return False
    try:
        raw = exc.read(512)
    except (OSError, ValueError, HTTPException):
        return False
    finally:
        exc.close()
    return raw.strip().startswith(b"error code: 1010")


def allowed(url: str, domains: tuple[str, ...]) -> bool:
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").lower()
        return (
            parsed.scheme == "https"
            and parsed.port in (None, 443)
            and any(host == domain or host.endswith("." + domain) for domain in domains)
        )
    except ValueError:
        return False


@final
class _Redirect(HTTPRedirectHandler):
    def __init__(self, domains: tuple[str, ...]) -> None:
        self.domains = domains

    @override
    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> Request | None:
        if not allowed(newurl, self.domains):
            raise URLError(
                "redirect to an unrelated host refused"
            )  # i18n-ignore: never shown
        try:
            assert_network_allowed(url=newurl)
        except NetworkPolicyBlockedError as exc:
            raise URLError(exc.message) from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_host(
    request: Request,
    domains: tuple[str, ...],
    timeout: int = 30,
    user_agent: str = "",
) -> HTTPResponse:
    if not allowed(request.full_url, domains):
        raise URLError("unrelated host refused")  # i18n-ignore: never shown
    try:
        assert_network_allowed(url=request.full_url)
    except NetworkPolicyBlockedError as exc:
        raise URLError(exc.message) from exc
    if user_agent and not request.has_header("User-agent"):  # i18n-ignore: a header
        request.add_header("User-Agent", user_agent)
    return cast(
        HTTPResponse, build_opener(_Redirect(domains)).open(request, timeout=timeout)
    )
