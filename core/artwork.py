# SPDX-License-Identifier: GPL-3.0-or-later
"""Game artwork: gallery choices, content classes, duplicates and the
controlled image path for store artwork (customize-game-artwork-and-tags).

Gallery sources, by ID: `f95` and `lc` (core catalog thread screenshots),
`stored` (the game's stored screenshot list) and the store galleries of the
optional package, `itch`, `steam`, `dlsite` and `vndb`. Personal screenshot
links always come first and are never part of a source.

- `games.gallery_choice` (portable): `{"mode": "auto" | "provider" | "combine",
  "sources": [...]}`. `auto` keeps the built-in order (F95, LC, stored, then
  the store galleries for a gap); `provider` shows one source; `combine` joins
  the sources in their order. Blank means never written; `{}` is an explicit
  return to automatic, so an older file that lacks the key keeps a choice.
- `artwork_show_mature` and `artwork_show_unclassified` (device-local
  settings, on unless "false"): whether store artwork that the catalog marks
  as mature, or does not classify, shows on this device. Core and personal
  images have no class and always pass.

Store artwork never loads straight into the window: `ArtworkKeys` hands out
`127.0.0.1:8183/artwork/<key>` addresses, and `fetch_artwork` checks the
site, Local only, the content class and every redirect before each request.
"""

from __future__ import annotations

import re
import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    ClassVar,
    NamedTuple,
    NotRequired,
    TypedDict,
    cast,
    override,
)
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request

from core.gallery_choice import (
    CORE_GALLERY_SOURCES,
    STORE_GALLERY_SOURCES,
    GalleryChoice,
)
from core.catalog_format import (
    GALLERY_ART_ROLES,
    GALLERY_HOSTS,
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLE_SCREENSHOT_MATURE,
    GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED,
    VNDB_CONTENT_EXPLICIT,
    VNDB_CONTENT_SUGGESTIVE,
    VNDB_CONTENT_VIOLENT,
    VNDB_CONTENT_SAFE,
    VNDB_CONTENT_UNCLASSIFIED,
    gallery_url_allowed,
)
from core.messages import msg

if TYPE_CHECKING:
    from core.field_evidence import FieldOrigin

SHOW_MATURE_SETTING = "artwork_show_mature"
SHOW_UNCLASSIFIED_SETTING = "artwork_show_unclassified"

# The store artwork roles a cover can follow (Steam's asset names).
COVER_ART_ROLES: tuple[str, ...] = GALLERY_ART_ROLES
STORE_SCREENSHOT_ROLES: tuple[str, ...] = (
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLE_SCREENSHOT_MATURE,
    GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED,
)

# Content classes of store artwork. "" is core or personal media: no class.
CONTENT_ALL_AGES = "all_ages"
CONTENT_MATURE = "mature"
CONTENT_UNCLASSIFIED = "unclassified"

ARTWORK_ADDRESS = "http://127.0.0.1:8183/artwork/"
ARTWORK_KEY_RE = re.compile(r"[0-9a-f]{32}")
# One store image; larger answers are cut off and refused.
MAX_ARTWORK_BYTES = 20 * 1024 * 1024
_REDIRECT_LIMIT = 5


# ---------------------------------------------------------------------------
# Content classes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContentFilter:
    """This device's choice of store artwork classes."""

    show_mature: bool = True
    show_unclassified: bool = True

    def allows(self, content: str) -> bool:
        if content == CONTENT_MATURE:
            return self.show_mature
        if content in ("", CONTENT_ALL_AGES):
            return True
        return self.show_unclassified

    @classmethod
    def from_settings(cls, read: Callable[[str], object]) -> ContentFilter:
        def on(key: str) -> bool:
            return str(read(key) or "").strip().lower() not in {"false", "0", "off"}

        return cls(on(SHOW_MATURE_SETTING), on(SHOW_UNCLASSIFIED_SETTING))


def content_filter() -> ContentFilter:
    from core import database

    return ContentFilter.from_settings(database.get_setting)


def reference_content(provider: str, reference: Mapping[str, object]) -> str:
    """The class of one package reference, by its role and facts."""
    role = str(reference.get("role") or GALLERY_ROLE_SCREENSHOT)
    if provider == "vndb":
        content = str(reference.get("content") or VNDB_CONTENT_UNCLASSIFIED)
        if content == VNDB_CONTENT_SAFE:
            return CONTENT_ALL_AGES
        if (
            content
            in (
                VNDB_CONTENT_EXPLICIT,
                VNDB_CONTENT_SUGGESTIVE,
                VNDB_CONTENT_VIOLENT,
                "sexual",
            )
            or role == GALLERY_ROLE_SCREENSHOT_MATURE
        ):
            return CONTENT_MATURE
        return CONTENT_UNCLASSIFIED
    if role == GALLERY_ROLE_SCREENSHOT_MATURE:
        return CONTENT_MATURE
    if role == GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED or provider != "steam":
        return CONTENT_UNCLASSIFIED
    return CONTENT_ALL_AGES


def vndb_cover_classes(
    games: list[dict[str, object]],
    field_origins: Mapping[int, Mapping[str, FieldOrigin]],
) -> dict[int, str]:
    """Classify applied VNDB covers for display and background downloads."""
    from core import game_lookup
    from core.sources.resolve import values_equal

    classes: dict[int, str] = {}
    applied: dict[int, str] = {}
    for game in games:
        game_id = int(str(game["id"]))
        origin = field_origins.get(game_id, {}).get("cover_image_path")
        if (
            origin is not None
            and origin.site == "vndb"
            and values_equal(
                "cover_image_path", game.get("cover_image_path"), origin.value
            )
        ):
            applied[game_id] = origin.external_id
        elif store_host_provider(str(game.get("cover_image_path") or "")) == "vndb":
            # Origins are device-local and can be absent after sync.
            classes[game_id] = CONTENT_UNCLASSIFIED
    if not applied:
        return classes
    observed = game_lookup.catalog_listing_observations(
        [("vndb", external_id) for external_id in set(applied.values())]
    )
    for game_id, external_id in applied.items():
        cover = observed.get(("vndb", external_id), {}).get("cover")
        facts: Mapping[str, object] = (
            cast(Mapping[str, object], cover) if isinstance(cover, Mapping) else {}
        )
        classes[game_id] = reference_content("vndb", facts)
    return classes


def temporary_artwork_url(url: object) -> bool:
    """Keep expiring access credentials out of portable image lists."""
    if not isinstance(url, str) or "?" not in url:
        return False
    try:
        query = urlsplit(url).query
    except ValueError:
        return True
    return any(
        key.lower()
        in {
            "signature",
            "sig",
            "token",
            "access_token",
            "expires",
            "policy",
            "key-pair-id",
            "auth_key",
            "authkey",
            "hdnea",
            "hdnts",
        }
        or key.lower().startswith(("x-amz-", "x-goog-"))
        for key, _ in parse_qsl(query, keep_blank_values=True)
    )


def store_host_provider(url: str) -> str:
    """The store provider whose image hosts serve ``url``, or ''."""
    for provider in GALLERY_HOSTS:
        if gallery_url_allowed(provider, url):
            return provider
    return ""


# ---------------------------------------------------------------------------
# Duplicates and variants
# ---------------------------------------------------------------------------

_STEAM_SIZE_RE = re.compile(r"\.(\d{2,5})x(\d{2,5})(?=\.[a-z0-9]+$)", re.IGNORECASE)
_VNDB_KIND_RE = re.compile(r"^/(sf|st|cv|cv\.t)/")


def asset_key(url: str) -> str:
    """The identity two URLs of one image share; the URL itself when unsure.

    F95 preview and attachment copies, Steam size variants and VNDB
    thumbnails are one image each. Anything else is one image only with the
    exact same URL, so unrelated images never merge.
    """
    text = url.strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    host = (parts.hostname or "").lower()
    path = parts.path
    if host in ("preview.f95zone.to", "attachments.f95zone.to"):
        return "f95:" + path.replace("/thumb/", "/")
    if host == "steamstatic.com" or host.endswith(".steamstatic.com"):
        return "steam:" + _STEAM_SIZE_RE.sub("", path)
    if host == "t.vndb.org":
        match = _VNDB_KIND_RE.match(path)
        if match:
            kind = {"st": "sf", "cv.t": "cv"}.get(match.group(1), match.group(1))
            return f"vndb:/{kind}/" + path[match.end() :]
    return text


def variant_rank(url: str) -> int:
    """Higher for the fuller copy of the same image."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return 0
    host = (parts.hostname or "").lower()
    if host == "attachments.f95zone.to":
        return 2 if "/thumb/" not in parts.path else 1
    if host.endswith("steamstatic.com"):
        match = _STEAM_SIZE_RE.search(parts.path)
        return int(match.group(1)) if match else 100_000
    if host == "t.vndb.org":
        return 1 if parts.path.startswith(("/st/", "/cv.t/")) else 2
    return 0


def thumb_url(url: str) -> str:
    """A smaller copy for the strip, when the host has one."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url
    host = (parts.hostname or "").lower()
    if host in ("preview.f95zone.to", "attachments.f95zone.to"):
        return urlunsplit(parts._replace(netloc="preview.f95zone.to"))
    if host.endswith("steamstatic.com") and _STEAM_SIZE_RE.search(parts.path):
        return urlunsplit(
            parts._replace(path=_STEAM_SIZE_RE.sub(".600x338", parts.path))
        )
    if host == "t.vndb.org" and parts.path.startswith("/sf/"):
        return urlunsplit(parts._replace(path="/st/" + parts.path[4:]))
    return url


def full_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url
    if (parts.hostname or "").lower() in (
        "preview.f95zone.to",
        "attachments.f95zone.to",
    ):
        return urlunsplit(parts._replace(netloc="attachments.f95zone.to"))
    return url


# ---------------------------------------------------------------------------
# Gallery assembly
# ---------------------------------------------------------------------------


class GalleryImage(TypedDict):
    url: str
    # The gallery sources that give this image, in gallery order.
    credits: list[str]
    provider: str
    listing_id: str
    role: str
    content: str
    personal: bool
    width: NotRequired[int]
    height: NotRequired[int]


SourceImages = Mapping[str, Sequence[Mapping[str, object]]]


def _image(source: str, item: Mapping[str, object]) -> GalleryImage:
    url = str(item.get("url") or "")
    provider = str(item.get("provider") or source)
    image: GalleryImage = {
        "url": url,
        "credits": [source],
        "provider": provider,
        "listing_id": str(item.get("listing_id") or ""),
        "role": str(item.get("role") or ""),
        "content": str(item.get("content") or ""),
        "personal": False,
    }
    width, height = item.get("width"), item.get("height")
    if isinstance(width, int) and isinstance(height, int):
        image["width"], image["height"] = width, height
    return image


def merge_images(
    sources: Iterable[tuple[str, Sequence[Mapping[str, object]]]],
) -> list[GalleryImage]:
    """Join galleries in order; one item per image, with its fullest copy and
    the credits of every source that gives it."""
    result: list[GalleryImage] = []
    by_key: dict[str, int] = {}
    for source, items in sources:
        for item in items:
            image = _image(source, item)
            if not image["url"]:
                continue
            key = asset_key(image["url"])
            index = by_key.get(key)
            if index is None:
                by_key[key] = len(result)
                result.append(image)
                continue
            kept = result[index]
            if source not in kept["credits"]:
                kept["credits"].append(source)
            if variant_rank(image["url"]) > variant_rank(kept["url"]):
                kept["url"] = image["url"]
                width, height = image.get("width"), image.get("height")
                if width is not None and height is not None:
                    kept["width"], kept["height"] = width, height
            # The stricter class wins when two copies disagree.
            if image["content"] and (
                not kept["content"]
                or kept["content"] == CONTENT_ALL_AGES
                or image["content"] == CONTENT_MATURE
            ):
                kept["content"] = image["content"]
    return result


def chosen_sources(
    choice: GalleryChoice, available: Mapping[str, Sequence[object]]
) -> list[str]:
    """The sources a gallery shows, in order (`available` maps a source to
    its images; a missing or empty source has none)."""
    if choice.mode == "combine":
        picked = [site for site in choice.sources if available.get(site)]
    elif choice.mode == "provider":
        picked = [site for site in choice.sources[:1] if available.get(site)]
    else:
        picked = []
        for site in ("f95", "lc", "stored", *STORE_GALLERY_SOURCES):
            if available.get(site):
                picked = [site]
                break
    if picked:
        return picked
    # Nothing usable from the choice: the core images stay reachable.
    none: list[str] = []
    return next(([site] for site in CORE_GALLERY_SOURCES if available.get(site)), none)


def build_gallery(choice: GalleryChoice, available: SourceImages) -> list[GalleryImage]:
    """The saved-selection gallery (before device content filters)."""
    return merge_images(
        (site, available.get(site, ())) for site in chosen_sources(choice, available)
    )


def classify_urls(
    images: Iterable[GalleryImage], known: Mapping[str, str]
) -> list[GalleryImage]:
    """Give stored images on store hosts their class.

    ``known`` maps an asset key to the class the package gives it. A store
    host image the package does not know is unclassified, never all-ages.
    """
    result: list[GalleryImage] = []
    for image in images:
        if not image["content"]:
            provider = store_host_provider(image["url"])
            if provider:
                image = image.copy()
                image["content"] = known.get(
                    asset_key(image["url"]), CONTENT_UNCLASSIFIED
                )
        result.append(image)
    return result


# ---------------------------------------------------------------------------
# Controlled image path
# ---------------------------------------------------------------------------


class ArtworkRef(NamedTuple):
    url: str
    provider: str
    content: str


class ArtworkKeys:
    """Bounded in-memory ``key -> store image`` map for local addresses.

    Only bridge answers fill it, so another local program cannot make wLib
    fetch a URL of its choice. Keys are random for each app session."""

    LIMIT: int = 2000

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._refs: OrderedDict[str, ArtworkRef] = OrderedDict()
        self._keys: dict[ArtworkRef, str] = {}

    def add(self, url: str, provider: str, content: str) -> str:
        ref = ArtworkRef(url, provider, content)
        with self._lock:
            key = self._keys.get(ref)
            if key is None:
                key = secrets.token_hex(16)
                self._keys[ref] = key
            self._refs[key] = ref
            self._refs.move_to_end(key)
            while len(self._refs) > self.LIMIT:
                _, old = self._refs.popitem(last=False)
                _ = self._keys.pop(old, None)
        return key

    def get(self, key: str) -> ArtworkRef | None:
        with self._lock:
            return self._refs.get(key) if ARTWORK_KEY_RE.fullmatch(key) else None

    def address(self, url: str, provider: str, content: str) -> str:
        return ARTWORK_ADDRESS + self.add(url, provider, content)

    def url_for(self, address: str) -> str:
        """The store URL behind a local address; the text itself otherwise."""
        if not address.startswith(ARTWORK_ADDRESS):
            return address
        ref = self.get(address.removeprefix(ARTWORK_ADDRESS))
        return ref.url if ref is not None else address


class ArtworkCache:
    """Small in-memory copy of recently served store images (never on disk)."""

    LIMIT_BYTES: int = 48 * 1024 * 1024

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._items: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
        self._size: int = 0

    def get(self, url: str) -> tuple[bytes, str] | None:
        with self._lock:
            item = self._items.get(url)
            if item is not None:
                self._items.move_to_end(url)
            return item

    def put(self, url: str, data: bytes, content_type: str) -> None:
        if len(data) > self.LIMIT_BYTES // 4:
            return
        with self._lock:
            old = self._items.pop(url, None)
            if old is not None:
                self._size -= len(old[0])
            self._items[url] = (data, content_type)
            self._size += len(data)
            while self._size > self.LIMIT_BYTES and self._items:
                _, (dropped, _type) = self._items.popitem(last=False)
                self._size -= len(dropped)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._size = 0


class ArtworkBlocked(Exception):
    """The image may not load now; the reason is a short code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code: str = code


def check_artwork_allowed(
    ref: ArtworkRef, filters: ContentFilter | None = None
) -> None:
    """Raise `ArtworkBlocked` unless the image may load now.

    Read at every request, cache hits included: a site turned off, Local only
    or a content choice made after the address was handed out wins."""
    from core.network_policy import request_allowed

    if not gallery_url_allowed(ref.provider, ref.url):
        raise ArtworkBlocked("blocked_destination")
    if not (filters or content_filter()).allows(ref.content):
        raise ArtworkBlocked("content_hidden")
    allowed, code, _message = request_allowed(site=ref.provider, url=ref.url)
    if not allowed:
        raise ArtworkBlocked(code or "network_blocked")


def _other_host(address: str) -> URLError:
    return URLError(
        msg("internal.artwork.redirect_to_image_host_of_another", address=address)
    )


class _CheckedRedirects(HTTPRedirectHandler):
    """Follow a redirect only to the provider's own image hosts."""

    max_redirections: ClassVar[int] = _REDIRECT_LIMIT

    def __init__(self, provider: str, content: str = CONTENT_UNCLASSIFIED) -> None:
        super().__init__()
        self.provider: str = provider
        self.content: str = content

    @override
    def redirect_request(
        self,
        req: Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> Request | None:
        if not gallery_url_allowed(self.provider, newurl):
            raise _other_host(newurl)
        check_artwork_allowed(ArtworkRef(newurl, self.provider, self.content))
        return super().redirect_request(req, fp, code, msg, headers, newurl)  # pyright: ignore[reportArgumentType]


def _open(request: Request, provider: str, content: str) -> object:
    """One guarded request (`network_policy` checks every redirect hop too)."""
    from core.network_policy import open_game_request

    return open_game_request(
        request, timeout=30, handlers=(_CheckedRedirects(provider, content),)
    )


def fetch_artwork(
    ref: ArtworkRef, *, opener: Callable[[Request, str], object] | None = None
) -> tuple[bytes, str]:
    """Download one store image after the checks; `(bytes, content type)`.

    Raises `ArtworkBlocked` when a rule refuses it (before any request, or
    when it changed while the request ran) and OSError / ValueError when the
    answer is not a usable image."""
    from core.app_version import APP_VERSION
    from core.image_validation import COVER_TYPES, validate_image_bytes

    check_artwork_allowed(ref)
    request = Request(
        ref.url,
        headers={
            "User-Agent": f"wLib/{APP_VERSION} (+https://github.com/kirin-3/wLib)",
            "Accept": "image/avif,image/webp,image/png,image/jpeg,image/gif;q=0.8",
        },
    )
    try:
        response = (
            opener(request, ref.provider)
            if opener
            else _open(request, ref.provider, ref.content)
        )
    except HTTPError as exc:
        raise OSError(f"HTTP {exc.code}") from exc
    except URLError as exc:
        raise OSError(str(exc.reason)) from exc
    read = cast(Callable[[int], bytes], getattr(response, "read"))
    close = getattr(response, "close", None)
    try:
        final = str(getattr(response, "geturl", lambda: ref.url)() or ref.url)
        if not gallery_url_allowed(ref.provider, final):
            raise ArtworkBlocked("blocked_destination")
        data = read(MAX_ARTWORK_BYTES + 1)
    finally:
        if callable(close):
            _ = close()
    if len(data) > MAX_ARTWORK_BYTES:
        raise ValueError(msg("game.message.image_too_large"))
    extension = validate_image_bytes(data)
    # A rule that changed while the request ran suppresses the answer.
    check_artwork_allowed(ref)
    return data, COVER_TYPES[extension]
