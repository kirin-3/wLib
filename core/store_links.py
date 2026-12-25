# SPDX-License-Identifier: GPL-3.0-or-later
"""Normalize store URLs into stable identities shared with the extension."""

import functools
import re
from collections.abc import Mapping, Sequence
from typing import TypedDict, cast
from urllib.parse import parse_qs, parse_qsl, urlsplit, urlunsplit


from core import lewdcorner
from core.f95zone import thread_urls_match


class StoreLink(TypedDict):
    source: str
    id: str
    url: str


MATCHABLE_SOURCES = frozenset(
    {"dlsite", "steam", "itch", "fanza", "vndb", "ryuugames", "animesharing"}
)
LINK_ORIGINS = frozenset({"f95_post", "page", "user", "backup"})

KNOWN_SITE_LABELS: dict[str, str] = {
    "f95": "F95Zone",
    "lc": "LewdCorner",
    "dlsite": "DLsite",
    "steam": "Steam",
    "itch": "itch.io",
    "fanza": "FANZA / DMM",
    "vndb": "VNDB",
    "ryuugames": "Ryuugames",
    "animesharing": "Anime-Sharing",
    "patreon": "Patreon",
    "subscribestar": "SubscribeStar",
    "gumroad": "Gumroad",
}


def known_site_for_host(host: str) -> str | None:
    """Return the site ID when `host` belongs to a known work or creator site."""
    normalized = host.strip().lower()
    if not normalized:
        return None
    if normalized in {"f95zone.to", "www.f95zone.to"}:
        return "f95"
    if normalized in {"lewdcorner.com", "www.lewdcorner.com"}:
        return "lc"
    if normalized in {"dlsite.com", "www.dlsite.com"}:
        return "dlsite"
    if normalized == "store.steampowered.com":
        return "steam"
    if normalized in {"itch.io", "www.itch.io"} or normalized.endswith(".itch.io"):
        return "itch"
    if any(
        normalized == domain or normalized.endswith("." + domain)
        for domain in ("dmm.co.jp", "dmm.com", "fanza.com")
    ):
        return "fanza"
    if normalized in {"vndb.org", "www.vndb.org"}:
        return "vndb"
    if normalized in {"ryuugames.com", "www.ryuugames.com"}:
        return "ryuugames"
    if normalized in {"anime-sharing.com", "www.anime-sharing.com"}:
        return "animesharing"
    if normalized in {"patreon.com", "www.patreon.com"}:
        return "patreon"
    if normalized in {
        "subscribestar.com",
        "www.subscribestar.com",
        "subscribestar.adult",
        "www.subscribestar.adult",
    }:
        return "subscribestar"
    if normalized in {"gumroad.com", "www.gumroad.com"} or normalized.endswith(
        ".gumroad.com"
    ):
        return "gumroad"
    return None


def link_from_id(source: str, identity: str) -> StoreLink | None:
    """Build navigable links from exact IDs supplied by pages or the catalog."""
    if source == "itch" and re.fullmatch(r"[a-z0-9_-]+/[^/?#]+", identity):
        creator, game = identity.split("/", 1)
        return parse_store_link(f"https://{creator}.itch.io/{game}")
    templates = {
        "fanza": (r"[a-z_0-9]+", "https://www.dmm.co.jp/dc/doujin/-/detail/=/cid={}/"),
        "dlsite": (
            r"(?:RJ|VJ|BJ)\d+",
            "https://www.dlsite.com/maniax/work/=/product_id/{}.html",
        ),
        "steam": (r"\d+", "https://store.steampowered.com/app/{}/"),
        "vndb": (r"v\d+", "https://vndb.org/{}"),
        "ryuugames": (r"[1-9]\d*", "https://www.ryuugames.com/?p={}"),
        "animesharing": (r"[1-9]\d*", "https://www.anime-sharing.com/threads/{}/"),
    }
    rule = templates.get(source)
    if rule is None or not re.fullmatch(rule[0], identity, re.I):
        return None
    return parse_store_link(rule[1].format(identity))


def parse_store_link(url: str) -> StoreLink | None:
    """Return a URL-derived identity, rejecting non-work pages on known stores.

    Ryuugames numeric shortlinks identify WordPress posts. Slug URLs need a
    page-provided post ID or a catalog URL lookup; a slug alone is not an ID.

    Each call returns a new dict, so a caller may change it; the parse itself
    is cached (`_parse_store_link`).
    """
    parsed = _parse_store_link(url)
    if parsed is None:
        return None
    return {"source": parsed[0], "id": parsed[1], "url": parsed[2]}


@functools.lru_cache(maxsize=16384)
def _parse_store_link(url: str) -> tuple[str, str, str] | None:
    link = _parse_store_link_uncached(url)
    return None if link is None else (link["source"], link["id"], link["url"])


def _parse_store_link_uncached(url: str) -> StoreLink | None:
    stripped = url.strip()
    if (
        not stripped
        or "\\" in stripped
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in stripped)
    ):
        return None
    if lewdcorner.extract_thread_id(stripped):
        return None
    try:
        parts = urlsplit(stripped)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            return None
        if parts.username is not None or parts.password is not None:
            return None
        host = parts.hostname.lower()
        scheme = parts.scheme.lower()
        port = parts.port
        default_port = (scheme == "http" and port == 80) or (
            scheme == "https" and port == 443
        )
        # An IPv6 literal needs its brackets in the rebuilt URL; without them
        # the stored 'other' URL is not a valid address and cannot be opened.
        netloc_host = f"[{host}]" if ":" in host else host
        netloc = (
            netloc_host if port is None or default_port else f"{netloc_host}:{port}"
        )
    except ValueError:
        return None
    path = parts.path or "/"
    clean_url = urlunsplit((scheme, netloc, path, "", ""))
    source = "other"
    identity = clean_url
    match: re.Match[str] | None
    if host in {"dlsite.com", "www.dlsite.com"}:
        match = re.search(
            r"/product_id/((?:RJ|VJ|BJ)\d+)(?:\.html)?(?:/|$)", path, re.I
        )
        if not match:
            return None
        source, identity = "dlsite", match[1].upper()
    elif host == "store.steampowered.com":
        match = re.match(r"/app/(\d+)(?:/|$)", path)
        if not match:
            return None
        source, identity = "steam", match[1]
    elif host in {"itch.io", "www.itch.io"}:
        return None
    elif host.endswith(".itch.io"):
        creator = host[: -len(".itch.io")]
        match = re.match(r"/([^/]+)(?:/|$)", path)
        if not match or "." in creator:
            return None
        # itch.io slugs are case-insensitive, like the creator subdomain.
        source, identity = "itch", f"{creator}/{match[1].lower()}"
    elif any(
        host == domain or host.endswith("." + domain)
        for domain in ("dmm.co.jp", "dmm.com", "fanza.com")
    ):
        # Only work pages live under /detail/; a search or list page may
        # carry a cid query or path segment without identifying a work.
        if not re.search(r"/detail(?:/|$)", path, re.I):
            return None
        match = re.search(r"/cid=([a-z_0-9]+)(?:/|$)", path, re.I | re.ASCII)
        if not match:
            for key, value in parse_qsl(parts.query):
                if key.lower() == "cid" and re.fullmatch(
                    r"[a-z_0-9]+", value, re.I | re.ASCII
                ):
                    identity = value.lower()
                    # Query-form product links need their cid to remain navigable.
                    clean_url = urlunsplit(
                        (scheme, netloc, path, f"cid={identity}", "")
                    )
                    return {"source": "fanza", "id": identity, "url": clean_url}
            match = re.search(r"/detail/([a-z_0-9]+)(?:/|$)", path, re.I)
        if not match:
            return None
        source, identity = "fanza", match[1].lower()
    elif host in {"vndb.org", "www.vndb.org"}:
        match = re.fullmatch(r"/(v\d+)/?", path, re.I)
        if not match:
            return None
        source, identity = "vndb", match[1].lower()
    elif host in {"ryuugames.com", "www.ryuugames.com"}:
        post_id = parse_qs(parts.query).get("p", [""])[0]
        if not re.fullmatch(r"[1-9]\d*", post_id):
            return None
        source, identity = "ryuugames", post_id
        clean_url = f"https://www.ryuugames.com/?p={post_id}"
    elif host in {"anime-sharing.com", "www.anime-sharing.com"}:
        # A thread page, with or without its title slug: `/threads/<slug>.<id>/`
        # or `/threads/<id>/`. Forum, member and other pages stay `other`.
        match = re.match(r"/threads/(?:[^/]*\.)?([1-9]\d*)(?:/|$)", path)
        if match:
            source, identity = "animesharing", match[1]
            clean_url = f"https://www.anime-sharing.com/threads/{identity}/"
    elif host in {
        "patreon.com",
        "www.patreon.com",
        "subscribestar.com",
        "www.subscribestar.com",
        "subscribestar.adult",
        "www.subscribestar.adult",
        "gumroad.com",
        "www.gumroad.com",
    }:
        source = host.removeprefix("www.").split(".")[0]
        post = re.match(r"/(posts|l)/([^/]+)/?$", path, re.I)
        user_id = parse_qs(parts.query).get("u", [""])[0]
        if post and (post[1].lower() == "posts") == (source != "gumroad"):
            # A post or product page names no creator; it is its own identity,
            # so two creators' posts never collapse into one link.
            identity = f"{post[1].lower()}/{post[2].lower()}"
        elif source == "patreon" and re.fullmatch(r"/user(?:/posts)?/?", path, re.I):
            # Profiles without a vanity name are only addressable by user id.
            if not re.fullmatch(r"[1-9]\d*", user_id):
                return None
            identity = f"u:{user_id}"
            clean_url = urlunsplit((scheme, netloc, path, f"u={user_id}", ""))
        else:
            match = re.match(r"/(?:c/|cw/|join/)?([^/]+)(?:/|$)", path)
            if not match or match[1].lower() in {"posts", "user", "l"}:
                return None
            identity = match[1].lower()
    elif host.endswith(".gumroad.com"):
        source, identity = "gumroad", host[: -len(".gumroad.com")]
    elif host in {"f95zone.to", "www.f95zone.to"}:
        return None
    return {"source": source, "id": identity, "url": clean_url}


def normalize_store_links(links: Sequence[Mapping[str, object]]) -> list[StoreLink]:
    """Derive identities from URLs, dropping invalid entries and duplicate IDs."""
    result: dict[tuple[str, str], StoreLink] = {}
    for raw in links:
        url = raw.get("url")
        link = parse_store_link(url) if isinstance(url, str) else None
        if link is not None:
            _ = result.setdefault((link["source"], link["id"]), link)
    return list(result.values())


def coerce_store_links(value: object) -> list[StoreLink]:
    """Accept JSON input without trusting caller-supplied site identities."""
    if not isinstance(value, list):
        return []
    rows = [
        cast(Mapping[str, object], row)
        for row in cast(list[object], value)
        if isinstance(row, dict)
    ]
    return normalize_store_links(rows)


def link_match_allowed(
    local_game: Mapping[str, object], f95_url: str, lc_url: str
) -> bool:
    """A store link cannot identify two different threads on the same site."""
    local_f95 = local_game.get("f95_url")
    local_lc = local_game.get("lc_url")
    return (not f95_url or not local_f95 or thread_urls_match(local_f95, f95_url)) and (
        not lc_url or not local_lc or lewdcorner.thread_urls_match(local_lc, lc_url)
    )
