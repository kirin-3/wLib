# SPDX-License-Identifier: GPL-3.0-or-later
import re
from collections.abc import Iterable
from typing import NamedTuple
from urllib.parse import urlparse, urlunparse


# Only the canonical stored form can skip URL parsing on library reads
# and schema upgrades. Other slugs, hosts and paths use the full parser.
_STORED_THREAD_URL = re.compile(
    r"https://f95zone\.to/threads/(?:[a-zA-Z0-9_-]+\.)?([0-9]+)/"
)
THREAD_PATH_RE = re.compile(
    r"^/threads/(?:(?P<slug>.+)\.)?(?P<thread_id>\d+)(?:/.*)?$", re.IGNORECASE
)
F95_HOSTS = frozenset({"f95zone.to", "www.f95zone.to"})
# Thread prefixes that are not an engine (F95's games forum prefix filter);
# every other prefix, including "Others", names the engine. Keep in sync with
# extension/content.js. Compared after lowercasing and stripping spaces,
# hyphens and underscores, so "On Hold", "on-hold" and "onhold" all match.
NON_ENGINE_PREFIXES = frozenset(
    {"completed", "abandoned", "onhold", "vn", "collection", "siterip", "readme"}
)


def normalize_prefix_label(label: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(label or "").casefold())


class ThreadPrefixFlags(NamedTuple):
    """The developer states a thread's status prefixes name."""

    completed: bool = False
    onhold: bool = False
    abandoned: bool = False


def thread_prefix_flags(labels: Iterable[object]) -> ThreadPrefixFlags:
    """Read Completed, On Hold and Abandoned from F95 or LC prefix labels.

    Labels compare without case, spaces or punctuation, so F95 "Onhold" and
    LC "On Hold" match, and the LC page label "Complete" counts as Completed.
    """
    normalized = {normalize_prefix_label(label) for label in labels}
    return ThreadPrefixFlags(
        completed=bool(normalized & {"completed", "complete"}),
        onhold="onhold" in normalized,
        abandoned="abandoned" in normalized,
    )


def _coerce_url(value: object) -> str:
    if not isinstance(value, str):
        return ""

    normalized = value.strip()
    if not normalized:
        return ""

    if normalized.startswith(("f95zone.to/", "www.f95zone.to/")):
        normalized = f"https://{normalized}"

    return normalized


def _normalize_path(path: str) -> str:
    collapsed = re.sub(r"/+", "/", path or "/")
    if not collapsed.startswith("/"):
        collapsed = f"/{collapsed}"
    return collapsed


def extract_thread_id(url: object) -> str:
    if isinstance(url, str) and (match := _STORED_THREAD_URL.fullmatch(url)):
        return match[1]
    normalized = _coerce_url(url)
    if not normalized:
        return ""

    try:
        parsed = urlparse(normalized)
    except ValueError:  # e.g. malformed IPv6 netloc
        return ""
    # Thread IDs are only meaningful on F95Zone; another site's /threads/<id>/
    # must not be matched or scraped as an F95 thread.
    if parsed.netloc and parsed.hostname not in F95_HOSTS:
        return ""
    path = _normalize_path(parsed.path or normalized)
    match = THREAD_PATH_RE.match(path)
    return match.group("thread_id") if match else ""


def normalize_thread_url(url: object) -> str:
    if isinstance(url, str) and _STORED_THREAD_URL.fullmatch(url):
        return url
    normalized = _coerce_url(url)
    if not normalized:
        return ""

    try:
        parsed = urlparse(normalized)
    except ValueError:  # e.g. malformed IPv6 netloc
        return ""
    if not parsed.netloc:
        return normalized

    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc == "www.f95zone.to":
        netloc = "f95zone.to"
    if netloc == "f95zone.to":
        scheme = "https"

    path = _normalize_path(parsed.path)
    match = THREAD_PATH_RE.match(path)
    if match:
        slug = (match.group("slug") or "").strip("./")
        thread_id = match.group("thread_id")
        if slug:
            path = f"/threads/{slug}.{thread_id}/"
        else:
            path = f"/threads/{thread_id}/"
    elif path != "/" and not path.endswith("/"):
        path = f"{path}/"

    return urlunparse((scheme, netloc, path, "", "", ""))


def is_thread_url(url: object) -> bool:
    """True for an http(s) F95Zone thread URL; False for other sites and plain text."""
    normalized = normalize_thread_url(url)
    try:
        parsed = urlparse(normalized)
    except ValueError:
        return False
    return (
        parsed.scheme in ("http", "https")
        and parsed.hostname in F95_HOSTS
        and bool(extract_thread_id(normalized))
    )


def thread_match_key(url: object) -> str:
    """Key that is equal for two URLs exactly when thread_urls_match is true.

    Lets callers index many URLs once instead of comparing every pair.
    """
    normalized = normalize_thread_url(url)
    if not normalized:
        return ""
    thread_id = extract_thread_id(normalized)
    return f"id:{thread_id}" if thread_id else f"url:{normalized}"


def thread_urls_match(left: object, right: object) -> bool:
    left_normalized = normalize_thread_url(left)
    right_normalized = normalize_thread_url(right)
    if not left_normalized or not right_normalized:
        return False

    left_thread_id = extract_thread_id(left_normalized)
    right_thread_id = extract_thread_id(right_normalized)
    if left_thread_id and right_thread_id:
        return left_thread_id == right_thread_id

    return left_normalized == right_normalized


# Mirrored in extension/content.js extractGameInfo (h1 title parsing).
_TITLE_VERSION_RE = re.compile(
    r"^v?(?:er(?:sion)?\.?\s*)?(\d+[\d.]*[a-zA-Z]?(?:\s*(?:beta|alpha|final|fix|hotfix)(?:\s*\d+(?:\.\d+)*)?)?)$",
    re.IGNORECASE,
)
_TITLE_CHAPTER_RE = re.compile(
    r"^(Ch(?:apter|\.)?\s*\d+(?:\.\d+)?(?:\s*v[\d.]+[a-zA-Z]?)?|Ep(?:isode|\.)?\s*\d+(?:\.\d+)?|S\d+\s*E\d+|Part\s*\d+)",
    re.IGNORECASE,
)
_BARE_VERSION_RE = re.compile(r"\bv(\d+[\d.]*[a-zA-Z]?)(?:\s|$|\[)", re.IGNORECASE)


def bare_title_version(title: str) -> tuple[str, str] | None:
    """The version at the first "v" number of a title, and the title without it.

    Inside brackets, the version is the whole bracket: "v0.6 Part 1" and "v0.6
    Part 2" are two releases.
    """
    match = _BARE_VERSION_RE.search(title)
    if match is None:
        return None
    for bracket in re.finditer(r"\[([^\]]*)\]", title):
        if bracket.start() < match.start() < bracket.end():
            version = re.sub(r"^v(?=\d)", "", bracket[1].strip(), flags=re.I)
            return version, title[: bracket.start()] + title[bracket.end() :]
    after = "[" if match[0].endswith("[") else " "
    return match[1], title[: match.start()] + after + title[match.end() :]


def short_f95_version(version: object) -> str:
    """What wLib 2.0.0 and older read for a version that is number and words.

    They stored "0.6" for the thread version "0.6 Part 1". "" when they read
    the same text.
    """
    text = str(version or "").strip()
    match = _BARE_VERSION_RE.search(f"[v{text}]" if text[:1].isdigit() else f"[{text}]")
    return match[1] if match else ""


# The title patterns get much slower as the text grows. Real titles stay far
# below this, so a longer one is cut before the patterns read it.
MAX_THREAD_TITLE_CHARS = 500


def split_thread_title(h1_text: str) -> tuple[str, str, str]:
    """Split the thread heading into title, version and developer."""
    heading = h1_text.strip()[:MAX_THREAD_TITLE_CHARS]
    text = re.sub(r"^(?:xLibrary|wLib)\s*-\s*", "", heading, flags=re.I)
    while match := re.match(r"^\[([^\]]+)\]\s*", text):
        inner = match[1].strip()
        if _TITLE_VERSION_RE.match(inner) or _TITLE_CHAPTER_RE.match(inner):
            break
        text = text[match.end() :]
    brackets = list(re.finditer(r"\[([^\]]*)\]", text))
    version = ""
    for match in brackets:
        inner = match[1].strip()
        if _TITLE_VERSION_RE.match(inner):
            version = re.sub(r"^v(?:er(?:sion)?\.?\s*)?", "", inner, flags=re.I).strip()
        elif _TITLE_CHAPTER_RE.match(inner):
            version = inner
        if version:
            text = text.replace(match[0], "", 1)
            break
    if not version:
        bare = bare_title_version(text)
        if bare:
            version, text = bare
    if not version and len(brackets) >= 2:
        version = brackets[0][1].strip()
        text = text.replace(brackets[0][0], "", 1)
    developer = ""
    match = re.search(r"\[([^\]]+)\]$", text)
    if match:
        developer = match[1].strip()
        text = text[: match.start()]
    return re.sub(r"\[.*?\]", "", text).strip(), version, developer
