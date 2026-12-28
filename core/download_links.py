# SPDX-License-Identifier: GPL-3.0-or-later
"""Parse ephemeral download mirrors from a signed-in forum thread."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from html import unescape
from html.parser import HTMLParser
from urllib.parse import SplitResult, urlsplit

from core import lewdcorner
from core.f95zone import split_thread_title
from core.game_parts import (
    PartRef,
    heading_parts,
    label_part,
    numbers_in_title,
    part_key,
    part_name,
    part_refs,
)
from core.versions import normalize_version
from typing import TypedDict, cast, final, override


# Hosts with an in-app download adapter. Their domains in HOST_DOMAINS must
# match only what the adapters accept, or the UI would offer downloads that
# cannot start.
IN_APP_HOSTS: frozenset[str] = frozenset(
    {"pixeldrain", "mega", "buzzheavier", "dlsite"}
)

# Host id -> (display name, domains it serves from). Order matters only for readability.
HOST_DOMAINS: dict[str, tuple[str, tuple[str, ...]]] = {
    "pixeldrain": ("Pixeldrain", ("pixeldrain.com", "pixeldrain.net", "pixeldra.in")),
    "mega": ("MEGA", ("mega.nz", "mega.co.nz")),
    "buzzheavier": ("BuzzHeavier", ("buzzheavier.com", "bzzhr.to")),
    "gofile": ("GoFile", ("gofile.io",)),
    "datanodes": ("DataNodes", ("datanodes.to",)),
    "mixdrop": (
        "Mixdrop",
        (
            "mixdrop.ag",
            "mixdrop.co",
            "mixdrop.to",
            "mixdrop.ps",
            "mixdrop.sx",
            "mxdrop.sx",
            "mixdrop.ch",
            "mixdrop.club",
            "mixdrop.gl",
            "mixdrop.is",
            "mixdrop.my",
            "mixdrop.nu",
            "mixdrop.sb",
            "mixdrop.si",
            "mixdrop.vc",
            "mixdrop21.net",
            "mxdrop.to",
        ),
    ),
    "workupload": ("Workupload", ("workupload.com",)),
    "mediafire": ("MediaFire", ("mediafire.com",)),
    "vikingfile": ("VikingFile", ("vikingfile.com", "vik1ngfile.site")),
    "akirabox": ("AkiraBox", ("akirabox.com", "akirabox.to")),
    "1fichier": (
        "1fichier",
        (
            "1fichier.com",
            "alterupload.com",
            "cjoint.net",
            "desfichiers.com",
            "desfichiers.net",
            "dfichiers.com",
            "dl4free.com",
            "megadl.fr",
            "mesfichiers.net",
            "mesfichiers.org",
            "piecejointe.net",
            "pjointe.com",
            "tenvoi.com",
        ),
    ),
    "krakenfiles": ("KrakenFiles", ("krakenfiles.com",)),
    "uploadhaven": ("UploadHaven", ("uploadhaven.com",)),
    "filesfm": ("Files.fm", ("files.fm",)),
    "catbox": ("Catbox", ("catbox.moe",)),
    "dropbox": ("Dropbox", ("dropbox.com", "dropboxusercontent.com")),
    "onedrive": ("OneDrive", ("onedrive.live.com", "1drv.ms")),
    "gdrive": ("Google Drive", ("drive.google.com", "drive.usercontent.google.com")),
    "nopy": ("Nopy", ("nopy.to",)),
    "racaty": ("Racaty", ("racaty.io", "racaty.net")),
    "bowfile": ("Bowfile", ("bowfile.com",)),
}


def _norm_host_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _build_host_words() -> dict[str, str]:
    words: dict[str, str] = {}
    for host_id, (display_name, domains) in HOST_DOMAINS.items():
        for candidate in (host_id, display_name):
            norm = _norm_host_token(candidate)
            if norm:
                _ = words.setdefault(norm, host_id)
        for domain in domains:
            first = _norm_host_token(domain.split(".", 1)[0])
            # Skip generic first labels like "files" (from files.fm); "Files.fm"
            # still matches through the normalized display name "filesfm".
            if first and first not in ("files",):
                _ = words.setdefault(first, host_id)
    return words


# Normalized words a poster uses as link text for a host ("MEGA", "BZZHR", "1fichier").
HOST_WORDS: dict[str, str] = _build_host_words()
DENIED_HOSTS = (
    "f95zone.com",
    "patreon.com",
    "subscribestar.com",
    "subscribestar.adult",
    "boosty.to",
    "ko-fi.com",
    "buymeacoffee.com",
    "itch.io",
    "steampowered.com",
    "steamcommunity.com",
    "gog.com",
    "discord.com",
    "discord.gg",
    "discordapp.com",
    "twitter.com",
    "x.com",
    "bsky.app",
    "facebook.com",
    "instagram.com",
    "reddit.com",
    "youtube.com",
    "youtu.be",
    "twitch.tv",
    "tumblr.com",
    "pixiv.net",
    "deviantart.com",
    "imgur.com",
    "postimg.cc",
    "ibb.co",
    "wikipedia.org",
)
_DOWNLOAD_HEADING = re.compile(r"downloads?\b(?:\s*links?\b)?[\s:]*(.*)", re.I)
_DIVIDER = re.compile(r"(?:extras?|bonus(?:es)?|translations?|mods?)", re.I)
_PART = re.compile(r"part\s*(\d{1,2})\b", re.I)
_SPOILER_PREFIX = re.compile(r"^\s*spoiler\s*:?\s*", re.I)
# A file size ("Win (1.5 GB)") is not a version.
_VERSION_IN_TEXT = re.compile(
    r"\bv(?:er(?:sion)?)?\.?\s*(\d+(?:\.\d+)*[a-z]?)\b|\b(\d+(?:\.\d+)+[a-z]?)\b(?!\s*[KMGT]i?B\b)",
    re.I,
)
_DATE_IN_TEXT = re.compile(
    r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/.-]\d{1,2}[/.-]\d{4}\b"
)
_OLD_WORDS = re.compile(r"\b(?:old|older|previous|prior|legacy|archived?|past)\b", re.I)
# A bare "Pass"/"PW" counts only at the start of a line, so "Season Pass:" or
# "Battle pass -" is not read as a password label.
_PASSWORD_LABEL = re.compile(
    r"(?:"
    + r"\b(?:(?:archive|rar|zip|7z|extract(?:ion)?|file)\s+)?(?:password|passwd|pwd)"
    + r"|\b(?:archive|rar|zip|7z|extract(?:ion)?|file)\s+(?:pass|pw)"
    + r"|^[\W_]*(?:pass|pw)"
    + r"|\bпароль(?:\s+(?:на|от|к|для)\s+(?:архив\w*|файл\w*))?"
    + r")\s*(?:[:=]|[–—]|-\s+|\s+-\s*)(.*)$",
    re.I,
)
# A "Win: MEGA" row after a bare "Password:" line is not its value.
_PASSWORD_ROW_LABEL = re.compile(r"^[^\s:][^:]{0,39}:\s+\S")
_PASSWORD_CHROME = re.compile(
    r"^(?:spoiler\b.*|code\s*:?|click\s+to\s+expand\b.*)$",
    re.I,
)
_PASSWORD_DENY = frozenset(
    {
        "none",
        "no",
        "n/a",
        "na",
        "nil",
        "null",
        "empty",
        "nothing",
        "no password",  # i18n-ignore: words of the pages
        "no pass",  # i18n-ignore: words of the pages
        "no pwd",  # i18n-ignore: words of the pages
        "not required",  # i18n-ignore: words of the pages
        "not needed",  # i18n-ignore: words of the pages
        "unprotected",
        "see below",  # i18n-ignore: words of the pages
        "see above",  # i18n-ignore: words of the pages
        "below",
        "above",
        "in spoiler",  # i18n-ignore: words of the pages
        "spoiler",
        "check spoiler",  # i18n-ignore: words of the pages
        "check below",  # i18n-ignore: words of the pages
        "in thread",  # i18n-ignore: words of the pages
        "in comments",  # i18n-ignore: words of the pages
        "in description",  # i18n-ignore: words of the pages
        "in post",  # i18n-ignore: words of the pages
        "tbd",
        "unknown",
        "нет",
        "не требуется",
        "не нужен",
        "без пароля",
    }
)
_PASSWORD_DENY_PREFIX = re.compile(
    r"^(?:none|no\s+(?:password|pass|pwd)|not\s+(?:required|needed)|n/?a|"
    + r"see\s+(?:below|above)|in\s+(?:the\s+)?(?:spoiler|thread|comments|description|post)|"
    + r"check\s+(?:the\s+)?(?:spoiler|below)|без\s+пароля|не\s+(?:требуется|нужен))\b",
    re.I,
)
_QUOTE_PAIRS = (
    ('"', '"'),
    ("'", "'"),
    ("`", "`"),
    ("“", "”"),
    ("«", "»"),
    ("[", "]"),
    ("(", ")"),
)
_MAX_PASSWORD_LEN = 128


def _clean_password_value(raw: str) -> str:
    text = raw.strip()
    if not text:
        return ""
    if re.match(r"^https?://", text, re.I) or text.lower().startswith("www."):
        return ""
    lowered = " ".join(text.lower().split()).strip(".,;:!?\"'`()[]")
    if not lowered or lowered in _PASSWORD_DENY or _PASSWORD_DENY_PREFIX.match(lowered):
        return ""
    quoted = False
    for opener, closer in _QUOTE_PAIRS:
        if text.startswith(opener):
            end = text.find(closer, len(opener))
            if end > len(opener):
                text = text[len(opener) : end].strip()
                quoted = True
                break
    if not quoted:
        text = text.split(None, 1)[0].rstrip(".,;:)]}'\"")
    if not text or len(text) > _MAX_PASSWORD_LEN:
        return ""
    if re.match(r"^https?://", text, re.I) or text.lower().startswith("www."):
        return ""
    if text.lower() in _PASSWORD_DENY:
        return ""
    return text


def find_archive_password(lines: Sequence[str], start: int | None = None) -> str:
    """Find an archive password in plain-text first-post lines.

    Starts at ``start`` (or at the first DOWNLOAD heading when omitted) and
    wraps to the start of the post.
    """
    if not lines:
        return ""
    if start is None:
        start = next(
            (
                i
                for i, line in enumerate(lines)
                if _DOWNLOAD_HEADING.fullmatch(line.strip(" :\t"))
            ),
            0,
        )
    else:
        start = max(0, min(start, len(lines)))
    order = [*range(start, len(lines)), *range(0, start)]
    for index in order:
        match = _PASSWORD_LABEL.search(lines[index])
        if not match:
            continue
        inline = match.group(1).strip()
        if inline:
            value = _clean_password_value(inline)
            if value:
                return value
            continue
        # The value is the next line that is not spoiler or code chrome; at
        # most three chrome lines are skipped.
        chrome = 0
        for follow in lines[index + 1 :]:
            candidate = follow.strip()
            if not candidate:
                continue
            if _PASSWORD_CHROME.match(candidate):
                chrome += 1
                if chrome > 3:
                    break
                continue
            if not (
                _PASSWORD_LABEL.search(candidate)
                or _PASSWORD_ROW_LABEL.match(candidate)
                or _DOWNLOAD_HEADING.fullmatch(candidate.strip(" :\t"))
            ):
                value = _clean_password_value(candidate)
                if value:
                    return value
            break
    return ""


def _versions_in(text: str) -> set[str]:
    return {
        normalize_version(m.group(1) or m.group(2))
        for m in _VERSION_IN_TEXT.finditer(text)
    }


def spoiler_title_kind(title: str, thread_version: str) -> str:
    """Return how a spoiler title scopes its content: download, part, old or ignore.

    A title names an older version when it has a date, an old word, or a
    version that the thread's version does not have.
    """
    line = title.strip().rstrip(" :")
    if not line:
        return "ignore"
    if _DOWNLOAD_HEADING.fullmatch(line):
        return "download"
    if _PART.fullmatch(line):
        return "part"
    if _DATE_IN_TEXT.search(line) or _OLD_WORDS.search(line):
        return "old"
    versions = _versions_in(line)
    if versions:
        current = _versions_in(thread_version) or {normalize_version(thread_version)}
        if versions - current:
            return "old"
    return "ignore"


# Kind words, checked in this order; the first match wins. "old" is not here:
# it comes from where a build sits (an old spoiler or an old heading line).
_ADDON_PATCH = re.compile(r"\b(?:un|de)censor(?:ed|ing)?\b|\btranslations?\b")
_PATCH = re.compile(
    r"\bpatch(?:es|ed)?\b(?!\s*notes?\b)|\bhot[ -]?fix(?:es)?\b|\bbug[ -]?fix(?:es)?\b"
    + r"|\bcrash[ -]?fix(?:es)?\b|\bincremental\b|\bupdate[ -]?only\b"
)
_ADDON = re.compile(
    r"\b(?:extras?|bonus(?:es)?|mod(?:s|ded)?|cheats?(?:\s+tables?)?|walkthroughs?"
    + r"|guides?|galler(?:y|ies)|unlockers?|save\s*files?|saves|ost|soundtracks?"
    + r"|art\s*books?|dlcs?)\b"
)
# A heading with these words names the game itself ("Modded version").
_NOT_ADDON = re.compile(
    r"\b(?:versions?|builds?|editions?|releases?|ports?|update[ -]?only|incremental)\b"
)
_COMPRESSED = re.compile(r"\b(?:compressed|compression|lite|light\s+version)\b")
_EDITION = re.compile(
    r"\b(?:[248]k|uhd|full\s*hd|hd|720p|1080p|1440p|2160p|editions?|remastered|definitive)\b"
)
_EPISODE_NUMBER = re.compile(
    r"\b(?:season|episode|ep|chapter|ch|part)\.?\s*(\d+)", re.I
)
_EPISODE = re.compile(
    r"\b(?:season|episode|ep|chapter|ch)\.?\s*\d+|\bside[ -]?stor(?:y|ies)\b|\bprologue\b"
)
_KIND_RULES: tuple[tuple[str, Callable[[str], bool]], ...] = (
    ("extra", lambda t: bool(_ADDON_PATCH.search(t) and not _NOT_ADDON.search(t))),
    ("patch", lambda t: bool(_PATCH.search(t))),
    ("extra", lambda t: bool(_ADDON.search(t) and not _NOT_ADDON.search(t))),
    ("compressed", lambda t: bool(_COMPRESSED.search(t))),
    ("edition", lambda t: bool(_EDITION.search(t))),
    ("episode", lambda t: bool(_EPISODE.search(t))),
)


def _is_old_heading(line: str) -> bool:
    """A heading line that names older builds: "Old versions", "Legacy"."""
    text = line.strip(" :-").lower()
    if not text or len(text) > 40:
        return False
    if text == "legacy" or re.fullmatch(r"beta\s+(?:versions|builds|releases)", text):
        return True
    return bool(
        _OLD_WORDS.search(text)
        and re.search(r"\b(?:versions?|builds?|releases?)\b", text)
    )


def classify_build(label: str) -> tuple[str, str]:
    """Return the platform and kind described by a build heading."""
    text = label.lower()

    def has(pattern: str) -> bool:
        return bool(re.search(pattern, text))

    win = has(r"\b(win(?:dows)?|pc)\b")
    linux = has(r"\b(linux|lin)\b")
    if has(r"\b(android|apk)\b"):
        platform = "android"
    elif has(r"\b(ios|iphone|ipad|ipa)\b"):
        platform = "ios"
    elif win and linux:
        platform = "windows/linux"
    elif linux:
        platform = "linux"
    elif win:
        platform = "windows"
    elif has(r"\b(mac(?:os)?|osx)\b"):
        platform = "mac"
    elif has(r"\b(all|multi[ -]?platform)\b"):
        platform = "all"
    else:
        platform = "unknown"
    kind = next((kind for kind, matches in _KIND_RULES if matches(text)), "full")
    return platform, kind


def _host_of_domain(domain: str) -> str:
    domain = domain.lower().removeprefix("www.")
    for name, (_, domains) in HOST_DOMAINS.items():
        if any(domain == d or domain.endswith("." + d) for d in domains):
            return name
    return ""


def _host_of_f95_favicon(style: str) -> str:
    """XenForo's has-favicon style names the destination: ``.../ip3/<host>.ico``."""
    match = re.search(r"ip3/([a-z0-9.-]+?)\.ico", style, re.I)
    if not match:
        return ""
    domain = match.group(1).lower().removeprefix("www.")
    return _host_of_domain(domain) or domain


def _host_of_lc_favicon(style: str) -> str:
    match = re.search(r"s2/favicons\?domain=([a-z0-9.-]+)", style, re.I)
    if not match:
        return ""
    domain = match.group(1).lower().removeprefix("www.")
    return _host_of_domain(domain) or domain


def _title_text(html: str) -> str:
    title = re.search(
        r"""<h1\b[^>]*class=["'][^"']*p-title-value[^"']*["'][^>]*>(.*?)</h1>""",
        html,
        re.I | re.S,
    )
    if title is None:
        return ""
    # The prefix labels are no part of the title.
    text = re.sub(
        r"""<(a|span)\b[^>]*class=["'][^"']*\b(?:labelLink|label-append)\b.*?</\1>""",
        "",
        title.group(1),
        flags=re.I | re.S,
    )
    return re.sub(r"<[^>]*>", "", text)


def _title_version(html: str) -> str:
    """The version the update check reads in the title, spelled as in its bracket."""
    title = " ".join(unescape(_title_text(html)).split())
    version = split_thread_title(title)[1]
    for bracket in cast(list[str], re.findall(r"\[([^\]]+)\]", title)):
        if version and normalize_version(bracket) == normalize_version(version):
            return bracket.strip()
    return version or "Unknown"  # i18n-ignore: no version, as the update check says it


def _lc_version(html: str) -> str:
    try:
        return lewdcorner.parse_thread_page(html, 200).version or _title_version(html)
    except lewdcorner.LcUpdateError:
        return _title_version(html)


@dataclass(frozen=True)
class _SiteProfile:
    domain: str
    masked: Callable[[SplitResult], bool]
    keep_own_link: Callable[[SplitResult], bool]
    favicon_host: Callable[[str], str]
    version: Callable[[str], str]


def _f95_masked(url: SplitResult) -> bool:
    return bool(re.match(r"/dl/\d+/", url.path))


def _lc_masked(url: SplitResult) -> bool:
    return (
        url.scheme == "https"
        and url.netloc == "lewdcorner.com"
        and url.path == "/masked/out"
        and bool(url.query)
        and not url.fragment
    )


def _f95_attachment(url: SplitResult) -> bool:
    return url.hostname == "attachments.f95zone.to" or url.path.startswith(
        "/attachments/"
    )


_PROFILES = {
    "f95": _SiteProfile(
        "f95zone.to", _f95_masked, _f95_attachment, _host_of_f95_favicon, _title_version
    ),
    "lc": _SiteProfile(
        "lewdcorner.com", _lc_masked, lambda _: False, _host_of_lc_favicon, _lc_version
    ),
}


def masked_download_site(url: str) -> lewdcorner.Site | None:
    if url.startswith("https://f95zone.to/dl/"):
        return "f95"
    try:
        return "lc" if _lc_masked(urlsplit(url)) else None
    except ValueError:
        return None


def _host_of_label(text: str) -> str:
    for token in re.split(r"[\s/|,+:\-()\[\]]+", text.lower()):
        if not token:
            continue
        norm = _norm_host_token(token)
        if norm in HOST_WORDS:
            return HOST_WORDS[norm]
        if "." in token:
            domain_host = _host_of_domain(token.strip("."))
            if domain_host:
                return domain_host
    return HOST_WORDS.get(_norm_host_token(text), "")


class Mirror(TypedDict):
    url: str
    host: str
    label: str
    part: str
    split: bool


class Build(TypedDict):
    label: str
    section: str
    platform: str
    kind: str
    # The game part the build is ("Season 2"), when the thread has several.
    part: str
    # The build is of the part that has the thread's current release.
    part_current: bool
    mirrors: list[Mirror]


class ThreadDownloads(TypedDict):
    version: str
    signed_in: bool
    builds: list[Build]
    archive_password: str


_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


_LINE_BREAK_START_TAGS = frozenset({"div", "p", "li", "pre"})
_LINE_BREAK_END_TAGS = frozenset({"div", "p", "li", "pre", "code", "button"})


@final
class _Elements(HTMLParser):
    """Emit first-post bold text, links, text and line breaks in document order.

    A link inside a bold is emitted on its own, after the bold text before it,
    so ``<b>Win: <a>MEGA</a></b>`` reads as the heading "Win" followed by a link.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.article = 0
        self.wrapper = 0
        self.seen = False
        self.hidden_tag = ""
        self.hidden_depth = 0
        self.bold = 0
        self.bold_parts: list[str] = []
        self.anchor: dict[str, str] | None = None
        self.anchor_parts: list[str] = []
        self.spoilers: list[int] = []
        self.button = 0
        self.button_parts: list[str] = []
        self.pre = 0
        self._lines: list[str] = []
        self._line_parts: list[str] = []
        self.events: list[tuple[str, str, dict[str, str]]] = []

    def _break_line(self) -> None:
        line = " ".join("".join(self._line_parts).split())
        self._line_parts = []
        if line:
            self._lines.append(line)

    def _break_event(self) -> None:
        # A block tag ends the line for the heading tracker, as <br> does.
        if self.anchor is None and not self.bold:
            self.events.append(("break", "", {}))

    @property
    def lines(self) -> list[str]:
        tail = " ".join("".join(self._line_parts).split())
        return [*self._lines, tail] if tail else list(self._lines)

    def _flush_bold(self) -> None:
        raw = "".join(self.bold_parts)
        text = raw.strip()
        self.bold_parts = []
        if not text:
            if "\n" in raw:
                self.events.append(("break", "", {}))
            return
        # A line break at the edge of a bold ends the line, as one outside it does.
        if raw.lstrip(" \t").startswith("\n"):
            self.events.append(("break", "", {}))
        self.events.append(("b", text, {}))
        if raw.rstrip(" \t").endswith("\n"):
            self.events.append(("break", "", {}))

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {
            k: v or ""
            for k, v in attrs
            if k in ("class", "href", "style", "aria-hidden", "tabindex")
        }
        classes = a.get("class", "").split()
        is_hidden = (
            "u-hidden" in classes or a.get("aria-hidden", "").strip().lower() == "true"
        )
        if (
            tag == "article"
            and not self.seen
            and ("message-threadStarterPost" in classes or "message--post" in classes)
        ):
            self.article = 1
            self.seen = True
        elif self.article and tag == "article":
            self.article += 1
        if self.article and tag == "div":
            if self.wrapper:
                self.wrapper += 1
                # A spoiler inside a hidden region is not read, like the rest of that region.
                if (
                    "bbCodeSpoiler" in classes
                    and not self.hidden_depth
                    and not is_hidden
                ):
                    self.spoilers.append(self.wrapper)
            elif "bbWrapper" in classes:
                self.wrapper = 1
        if not self.wrapper:
            return
        if tag == "button" and (
            self.button
            or (
                "bbCodeSpoiler-button" in classes
                and not self.hidden_depth
                and not is_hidden
            )
        ):
            # The button's own text ("Spoiler: <title>") is not post text.
            if not self.button:
                self.button_parts = []
            self.button += 1
            return
        if self.button:
            return
        if self.hidden_depth:
            if tag == self.hidden_tag:
                self.hidden_depth += 1
            return
        if is_hidden:
            if tag not in _VOID_TAGS:
                self.hidden_tag = tag
                self.hidden_depth = 1
            return
        if tag in _LINE_BREAK_START_TAGS:
            self._break_line()
            self._break_event()
        if tag == "pre":
            self.pre += 1
        if "messageHide--link" in classes:
            self.events.append(("hidden_link", "", {}))
        if tag in ("b", "strong"):
            if self.anchor is None:
                self.bold += 1
        elif tag == "a":
            if self.anchor is None:
                if self.bold:
                    self._flush_bold()
                self.anchor, self.anchor_parts = a, []
        elif tag == "br":
            self._break_line()
            if self.anchor is not None:
                self.anchor_parts.append(" ")
            elif self.bold:
                self.bold_parts.append("\n")
            else:
                self.events.append(("break", "", {}))
        elif tag == "img" and self.anchor is not None:
            self.anchor["_image"] = "1"

    @override
    def handle_endtag(self, tag: str) -> None:
        if self.wrapper and self.button:
            if tag == "button":
                self.button -= 1
                if not self.button:
                    self._break_line()
                    title = _SPOILER_PREFIX.sub(
                        "", " ".join("".join(self.button_parts).split())
                    )
                    self.events.append(("spoiler_open", title, {}))
            return
        if self.wrapper:
            if self.hidden_depth:
                if tag == self.hidden_tag:
                    self.hidden_depth -= 1
                    if not self.hidden_depth:
                        self.hidden_tag = ""
            else:
                if tag == "pre" and self.pre:
                    self.pre -= 1
                if tag in _LINE_BREAK_END_TAGS:
                    self._break_line()
                    self._break_event()
                if tag == "a" and self.anchor is not None:
                    if self.anchor.get("tabindex", "").strip() != "-1":
                        self.events.append(
                            ("a", "".join(self.anchor_parts).strip(), self.anchor)
                        )
                    self.anchor = None
                elif tag in ("b", "strong") and self.bold and self.anchor is None:
                    self.bold -= 1
                    if not self.bold:
                        self._flush_bold()
            if tag == "div":
                if self.spoilers and self.spoilers[-1] == self.wrapper:
                    _ = self.spoilers.pop()
                    if self.bold:
                        self._flush_bold()
                    self.events.append(("spoiler_close", "", {}))
                self.wrapper -= 1
        if tag == "article" and self.article:
            self.article -= 1

    @override
    def handle_data(self, data: str) -> None:
        if self.hidden_depth:
            return
        if self.button:
            self.button_parts.append(data)
            return
        if self.wrapper and (
            self.anchor is None or self.anchor.get("tabindex", "").strip() != "-1"
        ):
            if self.pre:
                for part in data.splitlines(keepends=True):
                    if part.endswith(("\n", "\r")):
                        self._line_parts.append(part.rstrip("\r\n"))
                        self._break_line()
                    else:
                        self._line_parts.append(part)
            else:
                self._line_parts.append(data)
        if self.anchor is not None:
            self.anchor_parts.append(data)
        elif self.bold:
            self.bold_parts.append(data)
        elif self.wrapper and data.strip():
            self.events.append(("text", data.strip(), {}))


def _heading_lines(value: str) -> list[str]:
    lines = (line.strip(" :\t") for line in value.splitlines())
    return [line for line in lines if re.search(r"[A-Za-z0-9]", line)]


@dataclass
class _Heading:
    """What a heading gives the lines below it."""

    section: str = ""
    label: str = ""
    # The kind of the section heading's own words ("episode" for "Season 2").
    section_kind: str = "full"
    # Under an Extras, Bonus, Mods or Translations heading.
    divider: bool = False
    # Under an "Old versions" heading line.
    old_line: bool = False
    # The heading that names the game part of the links below, or "".
    part: str = ""
    # `part` is a plain heading after a part's own links ("Kollege Days").
    part_guess: bool = False
    # The last heading that names a part, and whether links came right below it.
    outer: str = ""
    outer_linked: bool = False
    # Inside a spoiler that belongs to `outer`: every heading there is in it.
    enclosed: bool = False


def _with_part(h: _Heading, line: str) -> _Heading:
    """The heading state with the game part of a new section heading `line`."""
    if heading_parts(line):
        return replace(
            h,
            part=line,
            part_guess=False,
            outer=line,
            outer_linked=False,
            enclosed=False,
        )
    if (
        not h.outer
        # "Compressed" or "Steam version" is another build of the same part.
        or classify_build(line)[1] != "full"
        or _NOT_ADDON.search(line.lower())
    ):
        return replace(h, part=h.outer, part_guess=False)
    if heading_parts(h.outer) > 1:
        return replace(h, part=line, part_guess=False)
    if h.outer_linked:
        return replace(h, part=line, part_guess=True)
    return replace(h, part=h.outer, part_guess=False)


@dataclass
class _BuildNote:
    """Parser-only facts about a build for the post-pass; never returned."""

    # Label, section, platform and kind as the post gives them.
    key: tuple[str, str, str, str]
    old: bool
    # A full build came before this one in the post.
    after_main: bool
    # The kind came from a heading on its own line, not from the build's line.
    from_heading: bool
    heading: str
    # The heading text with the episode word, when the kind is episode.
    episode_text: str
    # The text that names the build's game part, and whether it is a guess.
    part: str = ""
    part_guess: bool = False
    promoted: bool = False


def _episode_numbers(text: str) -> set[int]:
    return {int(m.group(1)) for m in _EPISODE_NUMBER.finditer(text)}


def _names_version(text: str, version: str) -> bool:
    """True when an episode heading names the thread's version."""
    numbers = _episode_numbers(version)
    if numbers & _episode_numbers(text):
        return True
    return bool(_versions_in(version) & _versions_in(text))


def _episode_key(text: str) -> str:
    numbers = sorted(_episode_numbers(text))
    return ",".join(map(str, numbers)) if numbers else text.strip().lower()


def _settle_kinds(builds: list[Build], notes: list[_BuildNote], version: str) -> None:
    """Keep the main download from hiding behind a heading guess."""
    pairs = list(zip(builds, notes, strict=True))
    # 1. An edition or episode before the first full build is the main game.
    for build, note in pairs:
        if not (note.old or note.after_main) and build["kind"] in (
            "edition",
            "episode",
        ):
            build["kind"], note.promoted = "full", True
    # 2. A first extra or patch block that only its heading named, with links
    # to file hosts, is the game ("Bonus content included" above "Win:").
    first = next((pair for pair in pairs if not pair[1].old), None)
    if (
        first is not None
        and first[1].from_heading
        and not first[1].after_main
        and first[0]["kind"] in ("extra", "patch")
    ):
        for build, note in pairs:
            if (
                note.from_heading
                and not (note.old or note.after_main)
                and note.heading == first[1].heading
                and build["kind"] in ("extra", "patch")
                and any(m["host"] in HOST_DOMAINS for m in build["mirrors"])
            ):
                build["kind"] = "full"
    # 3. Among the episodes that step 1 made the main build, the one that
    # names the thread's version stays it, else the first. Episodes after a
    # full build stay episodes: that build is the main one ("Ch. 1-4" in the
    # title does not make an older "Chapter 1" block the main build).
    episodes = [(build, note) for build, note in pairs if note.episode_text]
    leading = [note for _, note in episodes if note.promoted]
    if not leading:
        return
    main = next(
        (
            _episode_key(note.episode_text)
            for note in leading
            if _names_version(note.episode_text, version)
        ),
        _episode_key(leading[0].episode_text),
    )
    for build, note in episodes:
        build["kind"] = "full" if _episode_key(note.episode_text) == main else "episode"


_PART_KINDS = frozenset({"full", "compressed", "edition", "episode"})


def _current_part(
    texts: Sequence[str], title: str, version: str, main_first: bool
) -> tuple[str, int | str] | None:
    """The key of the part that has the current release; `texts` are in post order.

    `main_first` says that a full build without a part comes before them: that
    build is the current release, so only a number in the title beats it.
    """
    in_brackets = " ".join(re.findall(r"\[([^\]]*)\]", title))
    for source in (in_brackets, title, version):
        named = numbers_in_title(source)
        exact: list[tuple[int, int, str]] = []
        for text in texts:
            refs = set[PartRef](part_refs(part_name(text)))
            if refs and refs <= set(named):
                exact.append((-len(refs), min(map(named.index, refs)), text))
        if exact:
            return part_key(part_name(min(exact, key=lambda item: item[:2])[2]))
        for text in texts:
            if set(named) & set(part_refs(part_name(text))):
                return part_key(part_name(text))
    versions = _versions_in(version)
    for text in texts:
        if versions & _versions_in(text):
            return part_key(part_name(text))
    return None if main_first else part_key(part_name(texts[0]))


def _join_same_builds(builds: list[Build], notes: list[_BuildNote]) -> None:
    """Without parts, builds that only their part heading kept apart are one."""
    kept: dict[tuple[str, str, str, str], Build] = {}
    for build, note in zip(list(builds), list(notes), strict=True):
        first = kept.setdefault(note.key, build)
        if first is not build:
            first["mirrors"].extend(build["mirrors"])
            index = next(i for i, item in enumerate(builds) if item is build)
            del builds[index], notes[index]


def _name_parts(
    builds: list[Build], notes: list[_BuildNote], title: str, version: str
) -> None:
    """Name the game part of each current build when the post has several parts."""
    pairs = [
        (build, note)
        for build, note in zip(builds, notes, strict=True)
        if not note.old and build["kind"] in _PART_KINDS
    ]
    for build, note in pairs:
        note.part = note.part or label_part(build["label"])
    sure = [note.part for _, note in pairs if note.part and not note.part_guess]
    if len({part_key(part_name(text)) for text in sure}) < 2:
        _join_same_builds(builds, notes)
        return
    first = pairs[0]
    main_first = not first[1].part and any(
        build["kind"] == "full"
        for build, _ in pairs[: next(i for i, p in enumerate(pairs) if p[1].part)]
    )
    current = _current_part(sure, title, version, main_first)
    names: dict[tuple[str, int | str], str] = {}
    for build, note in pairs:
        if not note.part:
            continue
        name = part_name(note.part)
        key = part_key(name)
        build["part"] = names.setdefault(key, name)
        build["part_current"] = key == current
        if build["kind"] == "full" and key != current:
            build["kind"] = "episode"
        elif build["kind"] == "episode" and key == current:
            build["kind"] = "full"


def parse_download_links(
    html: str,
    site: lewdcorner.Site = "f95",
    *,
    page_version: str | None = None,
) -> ThreadDownloads:
    """Return first-post builds and ephemeral URLs; callers must not persist them.

    ``page_version`` is the version an earlier parse of the same page read, so
    the page is not parsed again for it; an empty one falls back to the title.
    """
    profile = _PROFILES[site]
    parser = _Elements()
    parser.feed(html)
    events = parser.events
    signed = re.search(r'\bdata-logged-in=["\'](true|false)["\']', html[:4096], re.I)
    signed_in = bool(signed and signed.group(1).lower() == "true")
    version = (
        profile.version(html)
        if page_version is None
        else page_version or _title_version(html)
    )
    spoiler_kinds = {
        i: spoiler_title_kind(s, version)
        for i, (t, s, _) in enumerate(events)
        if t == "spoiler_open"
    }
    heading_present = (
        any(
            t == "b"
            and any(_DOWNLOAD_HEADING.fullmatch(line) for line in _heading_lines(s))
            for t, s, _ in events
        )
        or "download" in spoiler_kinds.values()
    )
    active = not heading_present
    started = False
    h = _Heading()
    pending_part = ""
    # A part line that already labelled links is a fragment marker, not a build.
    part_linked = False
    glue = False
    # Builds inside a spoiler that names an older version are kind "old".
    old = False
    # A section heading on a line with links applies to that line only: at the
    # line's end the heading state goes back to `line_start`.
    line_start = replace(h)
    line_section = False
    line_scoped = False
    # A spoiler under an episode, edition or compressed heading belongs to it:
    # a plain heading inside ("Sandbox" under "Chapter 2") keeps that kind.
    scope_kind = "full"
    saved: list[tuple[_Heading, str, bool, bool, bool, str]] = []
    builds: list[Build] = []
    notes: list[_BuildNote] = []

    def hold_part(line: str) -> None:
        nonlocal pending_part, part_linked, glue
        pending_part, part_linked, glue = line, False, False

    def end_line() -> None:
        nonlocal h, line_start, line_section, line_scoped
        if line_scoped:
            h = replace(line_start)
        line_start, line_section, line_scoped = replace(h), False, False

    for index, (typ, value, attrs) in enumerate(events):
        if typ == "hidden_link" and active and site == "lc":
            return {
                "version": "Unknown",  # i18n-ignore: no version, as the update check says it
                "signed_in": False,
                "builds": [],
                "archive_password": "",
            }
        if typ == "spoiler_open":
            # A spoiler is its own scope: what it sets ends where it ends.
            end_line()
            saved.append((replace(h), pending_part, glue, old, active, scope_kind))
            glue = False
            spoiler_kind = spoiler_kinds[index]
            if spoiler_kind == "ignore" and heading_parts(value):
                h = _with_part(h, value.strip())
            h.outer_linked, h.enclosed = False, bool(h.outer)
            if h.section_kind in ("compressed", "edition", "episode"):
                scope_kind = h.section_kind
            if spoiler_kind != "download":
                # A spoiler right under an "Old versions" line holds old
                # builds, whatever headings it has.
                old = old or h.old_line
            if spoiler_kind == "download":
                active, started, scope_kind = True, True, "full"
                h, pending_part = _Heading(), ""
            elif spoiler_kind == "part":
                hold_part(value.strip().rstrip(" :"))
            elif spoiler_kind == "old":
                h = _Heading(section=value.strip().rstrip(" :"))
                pending_part, old = "", True
            line_start = replace(h)
        elif typ == "spoiler_close":
            end_line()
            if saved:
                # In a headingless post, a known mirror can start the fallback
                # download list even when that mirror was inside a spoiler.
                h, pending_part, glue, old, active, scope_kind = saved.pop()
                line_start = replace(h)
        elif typ == "break":
            glue = False
            end_line()
        elif typ == "text":
            line = value.rstrip(" :")
            if _PART.fullmatch(line):
                hold_part(line)
            elif (
                value.endswith(":")
                and len(value) <= 60
                and (
                    classify_build(line) != ("unknown", "full")
                    or (h.old_line and bool(_versions_in(line)))
                )
            ):
                # A plain "Win:" or "Compressed:" row label works like a bold
                # build heading, so its links do not join the row above.
                h.label, pending_part, glue = line, "", False
            else:
                glue = bool(re.fullmatch(r"\s*[/&+|\-:,]\s*", value)) and glue
        elif typ == "b":
            for line_index, line in enumerate(_heading_lines(value)):
                if line_index:
                    # A line break inside the bold.
                    end_line()
                heading = _DOWNLOAD_HEADING.fullmatch(line)
                if heading:
                    active, started, glue = True, True, False
                    h, pending_part = _Heading(), ""
                    line = heading.group(1).strip(" :")
                    if not line:
                        continue
                if _DIVIDER.fullmatch(line):
                    h = _Heading(section=line, divider=True)
                    pending_part, glue = "", False
                    continue
                if _PART.fullmatch(line):
                    hold_part(line)
                    continue
                if _is_old_heading(line):
                    h = _Heading(section=line, old_line=True)
                    pending_part, glue, line_section = "", False, True
                    continue
                platform, kind = classify_build(line)
                if h.old_line and not (
                    platform != "unknown"
                    or kind in ("compressed", "edition", "patch")
                    or _versions_in(line)
                    or _DATE_IN_TEXT.search(line)
                ):
                    # A heading that names no build ends the old section.
                    h.old_line = False
                if platform != "unknown" or h.old_line:
                    # A platform right after an unused part line makes that part a build name.
                    if pending_part:
                        if not part_linked:
                            h = _with_part(h, pending_part)
                            h.section, h.section_kind = pending_part, scope_kind
                        pending_part = ""
                    h.label = (
                        f"{h.label}/{line}" if glue and h.label else line
                    )  # i18n-ignore: names of the page
                else:
                    pending_part = ""
                    h = replace(
                        _with_part(h, line),
                        section=line,
                        label="",
                        section_kind=kind if kind != "full" else scope_kind,
                        # An episode, edition or compressed heading ends an
                        # Extras heading: it names builds of the game.
                        divider=h.divider
                        and kind not in ("compressed", "edition", "episode"),
                    )
                    line_section = True
                glue = True
        elif typ == "a" and active:
            url = attrs.get("href", "")
            try:
                parsed = urlsplit(url)
                domain = (parsed.hostname or "").lower()
            except ValueError:
                continue
            if (
                parsed.scheme not in ("http", "https")
                or not domain
                or attrs.get("_image")
            ):
                continue
            own = domain == profile.domain or domain.endswith("." + profile.domain)
            masked = own and profile.masked(parsed)
            if (own and not masked and not profile.keep_own_link(parsed)) or any(
                domain == d or domain.endswith("." + d) for d in DENIED_HOSTS
            ):
                continue
            known = _host_of_domain(domain)
            if not started:
                if not masked and not known:
                    continue
                started = True
            if masked:
                host = (
                    profile.favicon_host(attrs.get("style", ""))
                    or _host_of_label(value)
                    or "unknown"
                )
            else:
                host = known or domain.removeprefix("www.")
            line_scoped = line_scoped or line_section
            if h.section == h.outer and not h.enclosed:
                h.outer_linked = True
            platform, own_kind = classify_build(h.label)
            # The build's own words win over the words of the heading above it.
            kind = own_kind if own_kind != "full" else h.section_kind
            if h.divider and kind != "patch":
                kind = "extra"
            from_heading = own_kind == "full" and kind != "full" and not line_scoped
            in_old = old or h.old_line
            episode_text = ""
            if kind == "episode" and not in_old:
                episode_text = h.label if own_kind == "episode" else h.section
            if in_old:
                kind = "old"
            anchor_part = _PART.search(value)
            if re.search(r"\b(full|complete|single)\b", value, re.I):
                part = ""
            elif pending_part:
                part = pending_part
                part_linked = True
            elif anchor_part:
                part = f"Part {int(anchor_part.group(1))}"  # i18n-ignore: saved as the part of the game
            else:
                part = ""
            build_label = (
                h.label or h.section or "Unknown"
            )  # i18n-ignore: saved with the download
            key = (build_label, h.section, platform, kind)
            # "Compressed" below "Part 4" and below "Part 3" are two builds.
            build = next(
                (
                    b
                    for b, note in zip(builds, notes, strict=True)
                    if note.key == key and note.part == h.part
                ),
                None,
            )
            if build is None:
                notes.append(
                    _BuildNote(
                        key=key,
                        old=in_old,
                        after_main=any(b["kind"] == "full" for b in builds),
                        from_heading=from_heading,
                        heading=h.section,
                        episode_text=episode_text,
                        part=h.part,
                        part_guess=h.part_guess,
                    )
                )
                build = Build(
                    label=build_label,
                    section=h.section,
                    platform=platform,
                    kind=kind,
                    part="",
                    part_current=False,
                    mirrors=[],
                )
                builds.append(build)
            build["mirrors"].append(
                {
                    "url": url,
                    "host": host,
                    "label": value,
                    "part": part,
                    "split": bool(part),
                }
            )
            glue = False
    _settle_kinds(builds, notes, version)
    _name_parts(builds, notes, _title_text(html), version)
    return {
        "version": version,
        "signed_in": signed_in,
        "builds": builds,
        "archive_password": find_archive_password(parser.lines),
    }


def host_of_label(text: str) -> str:
    """Host id named by link text ("MegaNZ" -> "mega"), or ''."""
    return _host_of_label(text)


def host_of_domain(domain: str) -> str:
    """Host id of a domain ("pixeldrain.com" -> "pixeldrain"), or ''."""
    return _host_of_domain(domain)
