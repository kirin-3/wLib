# SPDX-License-Identifier: GPL-3.0-or-later
"""Dispatch-time enforcement of effective provider choices and Local only.

Provider eligibility and Local only are read from `core.source_choices`.
Explicit user-confirmed operations enter `explicit_network_scope(...)` for the
lifetime of that single operation only; disabled providers are never allowed
even inside an explicit scope.
"""

from __future__ import annotations

from collections.abc import Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from ssl import SSLContext
from typing import cast, final
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import BaseHandler, HTTPSHandler, Request, build_opener

from core.messages import msg
from core.source_choices import current_policy, local_only, site_enabled

PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "f95": "F95Zone",
    "lc": "LewdCorner",
    "dlsite": "DLsite",
    "vndb": "VNDB",
    "ryuugames": "Ryuugames",
    "steam": "Steam",
    "itch": "itch.io",
    "animesharing": "Anime-Sharing",
}

_PROVIDER_HOST_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("f95zone.to", "f95"),
    ("lewdcorner.com", "lc"),
    ("dlsite.com", "dlsite"),
    ("dlsite.jp", "dlsite"),
    ("vndb.org", "vndb"),
    ("ryuugames.com", "ryuugames"),
    ("steampowered.com", "steam"),
    ("steamstatic.com", "steam"),
    ("steamcommunity.com", "steam"),
    ("itch.io", "itch"),
    ("itch.zone", "itch"),
    ("anime-sharing.com", "animesharing"),
)

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOCAL_SCHEMES = frozenset({"data", "blob", "about", "devtools", "chrome"})

# None = no explicit one-operation approval in this context.
# frozenset() = approved for any enabled site / generic transfer in this operation.
# frozenset({...}) = approved only for the named site(s) in this operation.
_explicit_scope: ContextVar[frozenset[str] | None] = ContextVar(
    "wlib_explicit_network_scope", default=None
)


class NetworkPolicyBlockedError(RuntimeError):
    """Raised at transport dispatch when provider or Local only policy blocks a request."""

    def __init__(self, code: str, message: str, *, site: str = "") -> None:
        super().__init__(message)
        self.code: str = code
        self.message: str = message
        self.site: str = site


def provider_display_name(site: str) -> str:
    key = site.strip().lower()
    return PROVIDER_DISPLAY_NAMES.get(key, key or msg("common.message.this_source"))


def provider_for_url(url: str) -> str:
    """Return the built-in provider id owning `url`'s host, or ''."""
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        host = (urlsplit(text.replace("\\", "/")).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    if not host:
        return ""
    for suffix, provider in _PROVIDER_HOST_SUFFIXES:
        if host == suffix or host.endswith("." + suffix):
            return provider
    return ""


def is_local_url(url: str) -> bool:
    """True for local/loopback/inline URLs that never leave this device."""
    text = str(url or "").strip()
    if not text:
        return True
    try:
        parsed = urlsplit(text.replace("\\", "/"))
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if not scheme or scheme == "file":
        return not parsed.netloc or host in _LOCAL_HOSTS
    if scheme in _LOCAL_SCHEMES:
        return True
    return scheme in ("http", "https", "ws", "wss") and host in _LOCAL_HOSTS


@contextmanager
def explicit_network_scope(*, sites: Iterable[str] | None = None) -> Generator[None]:
    """Allow one explicitly confirmed game network operation in this context.

    Never enables a disabled provider and never changes the stored Local only
    preference.
    """
    scoped = (
        frozenset(s.strip().lower() for s in sites if s.strip())
        if sites is not None
        else frozenset[str]()
    )
    token = _explicit_scope.set(scoped)
    try:
        yield
    finally:
        _explicit_scope.reset(token)


def has_explicit_scope(site: str = "") -> bool:
    """True when the current context holds a one-operation network approval."""
    scope = _explicit_scope.get()
    if scope is None:
        return False
    normalized = site.strip().lower()
    return not normalized or not scope or normalized in scope


def assert_network_allowed(
    *, site: str = "", url: str = "", allow_once: bool = False
) -> None:
    """Check both the initiating provider and the actual destination."""
    policy = current_policy()
    origin = site.strip().lower()
    target = provider_for_url(url) if url else ""
    for provider in (origin, target):
        if provider and not policy.site_enabled(provider):
            raise NetworkPolicyBlockedError(
                "provider_disabled",
                msg("add.lookup.site_off", site=provider_display_name(provider)),
                site=provider,
            )
    explicit = allow_once or (has_explicit_scope(origin) and has_explicit_scope(target))
    if policy.local_only and not explicit:
        raise NetworkPolicyBlockedError(
            "local_only",
            msg("common.message.local_only_enabled_on_device"),
            site=origin or target,
        )
    if policy.setup_hold and not explicit:
        # First-run setup: nothing automatic goes out before the user leaves
        # Information sources or ends setup.
        raise NetworkPolicyBlockedError(
            "setup_pending",
            msg("common.message.wlib_waits_for_choices_in_setup"),
            site=origin or target,
        )


def request_allowed(
    *, site: str = "", url: str = "", allow_once: bool = False
) -> tuple[bool, str, str]:
    """Return (allowed, error_code, error_message) at dispatch time."""
    try:
        assert_network_allowed(site=site, url=url, allow_once=allow_once)
    except NetworkPolicyBlockedError as exc:
        return False, exc.code, exc.message
    return True, "", ""


def require_explicit_network_action(
    *,
    action: str,
    site: str = "",
    allow_network_once: object = False,
) -> dict[str, object] | None:
    """Validate an explicit user-triggered game network action at the bridge.

    Returns a failure payload dict if blocked (provider disabled or waiting for
    one-time confirmation under Local only), or None when permitted to proceed.
    """
    normalized_site = site.strip().lower()
    if normalized_site and not site_enabled(normalized_site):
        name = provider_display_name(normalized_site)
        return {
            "success": False,
            "error": msg("add.lookup.site_off", site=name),
            "error_code": "provider_disabled",
            "site": normalized_site,
        }
    if current_policy().local_only and allow_network_once is not True:
        return {
            "success": False,
            "error": (msg("common.message.local_only_enabled", action=action)),
            "error_code": "local_only_confirm",
            "network_action": action,
            "site": normalized_site,
        }
    return None


def renderer_url_allowed(url: str) -> bool:
    """Whether the renderer WebView may issue a request to `url`."""
    if is_local_url(url):
        return True
    if local_only():
        return False
    provider = provider_for_url(url)
    if provider and not site_enabled(provider):
        return False
    return True


@final
class GameRequestGuard(BaseHandler):
    """urllib runs request processors again for every redirect, after pacing."""

    def __init__(self, site: str) -> None:
        self.site = site

    def http_request(self, request: Request) -> Request:
        try:
            assert_network_allowed(site=self.site, url=request.full_url)
        except NetworkPolicyBlockedError as exc:
            raise URLError(exc.message) from exc
        return request

    https_request = http_request


def open_game_request(
    request: Request,
    *,
    timeout: float,
    context: SSLContext | None = None,
    handlers: Iterable[BaseHandler] = (),
) -> object:
    """Keep the initiating provider's restrictions across redirected requests.

    `handlers` adds urllib handlers, such as a stricter redirect handler.
    """
    guard = GameRequestGuard(provider_for_url(request.full_url))
    opener = build_opener(guard, HTTPSHandler(context=context), *handlers)
    return cast(object, opener.open(request, timeout=timeout))
