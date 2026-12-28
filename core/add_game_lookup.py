# SPDX-License-Identifier: GPL-3.0-or-later
"""Local lookup for the shared Add game input.

One input takes a title, a game URL, a supported work code or a paste of
several links. This module decides which of those the text is, in a fixed
order, and answers from local data only: URL and identity helpers, the
library database and the read-only Discover index. It never sends a web
request and never writes.

Priority, highest first:

1. Several lines (or several URLs on one line): a ``multi`` reply with one
   row per line, for the paste preview.
2. A web address: a known game page gives ``identity``; an unfamiliar host
   gives ``bookmark`` (a personal bookmark needs the user's confirmation);
   a known site's other pages give ``unsupported``; a bad address gives
   ``invalid``.
3. An exact work code (DLsite ``RJ``/``VJ``/``BJ`` plus digits, VNDB
   ``v`` plus digits): ``identity``. Title guesses never come first, so a
   code never turns into an unrelated game.
4. Any other text: ``text`` with at most ``MAX_RESULTS`` local Discover
   results. With the catalog off or still loading the reply is ``text``
   with no results and the form stays usable.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Collection, Iterable
from typing import Literal, TypedDict, cast

from core import catalog_discover, game_match, match_selection
from core.messages import msg
from core.personal_bookmarks import classify_manual_link_url
from core.store_links import KNOWN_SITE_LABELS, StoreLink, link_from_id

LookupKind = Literal[
    "empty", "text", "identity", "bookmark", "invalid", "unsupported", "multi"
]
CatalogState = Literal["ready", "off", "not_ready"]

MAX_QUERY_CHARS = 4000
MAX_LINES = 50
MAX_RESULTS = 8
MIN_TEXT_CHARS = 2
# Rows read from the index before ranking; the best MAX_RESULTS are shown.
_SEARCH_POOL = 60

_WORK_CODE_RE = re.compile(r"(?:(?:RJ|VJ|BJ)\d{6}(?:\d{2})?|v[1-9]\d{0,6})", re.I)
# A web address with or without its scheme: "https://…" or "host.tld/path".
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)
_BARE_HOST_RE = re.compile(r"^(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+/", re.I)


class LookupIdentity(TypedDict):
    key: str
    site: str
    id: str
    url: str
    label: str
    # False when the site is turned off on this device: the identity is
    # still recognized (and checked for duplicates) but cannot be added.
    enabled: bool


class LookupOwner(TypedDict):
    id: object
    title: str


class LookupBookmark(TypedDict):
    url: str
    host: str


Resolver = Callable[[str], StoreLink | None]


def split_lines(text: str) -> list[str]:
    """Non-empty input lines; one line of several URLs splits at whitespace."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) == 1:
        tokens = lines[0].split()
        if len(tokens) > 1 and all(input_kind(t) == "url" for t in tokens):
            return tokens
    return lines


def input_kind(text: str) -> Literal["empty", "url", "code", "text"]:
    """How one line is read: a web address, an exact work code or a title."""
    stripped = text.strip()
    if not stripped:
        return "empty"
    if (
        _SCHEME_RE.match(stripped)
        or _BARE_HOST_RE.match(stripped)
        or stripped.lower().startswith("www.")
    ):
        return "url"
    if _WORK_CODE_RE.fullmatch(stripped):
        return "code"
    return "text"


def rank_cards(text: str, cards: list[dict[str, object]]) -> list[dict[str, object]]:
    """Exact titles first, then titles that start with the text, then the rest.

    The index returns matches by rating; within each group that order stays.
    """
    wanted = game_match.squash(text)

    def rank(card: dict[str, object]) -> int:
        title = game_match.squash(str(card.get("title") or ""))
        if title == wanted:
            return 0
        if title.startswith(wanted):
            return 1
        return 2

    return sorted(cards, key=rank)


def _with_scheme(text: str) -> str:
    stripped = text.strip()
    return stripped if _SCHEME_RE.match(stripped) else f"https://{stripped}"


def work_code_link(code: str) -> StoreLink | None:
    """The store link of an exact DLsite or VNDB work code."""
    stripped = code.strip()
    if not _WORK_CODE_RE.fullmatch(stripped):
        return None
    if stripped[0].lower() == "v" and stripped[1].isdigit():
        return link_from_id("vndb", stripped.lower())
    return link_from_id("dlsite", stripped.upper())


def _identity(
    site: str, external_id: str, url: str, off: Collection[str]
) -> LookupIdentity:
    return {
        "key": f"{site}:{external_id}",
        "site": site,
        "id": external_id,
        "url": url,
        "label": KNOWN_SITE_LABELS.get(site, site),
        "enabled": site not in off,
    }


def _site_off_error(identity: LookupIdentity) -> dict[str, str]:
    return {
        "error": msg("add.lookup.site_off", site=identity["label"]),
        "error_code": "site_off",
    }


def _card_key_for(conn: sqlite3.Connection, site: str, external_id: str) -> str:
    kind, value = catalog_discover.identity_form(site, external_id)
    row = cast(
        tuple[str] | None,
        conn.execute(
            "SELECT key FROM entry_ids WHERE kind = ? AND value = ? LIMIT 1",
            (kind, value),
        ).fetchone(),
    )
    return row[0] if row else ""


def _eligible(candidate: dict[str, object], off: Collection[str]) -> dict[str, object]:
    """Leave out identities of sites turned off; keep the default selection valid."""
    raw = cast(list[dict[str, str]], candidate.get("identities") or [])
    identities = [item for item in raw if item["site"] not in off]
    selected = str(candidate.get("selected") or "")
    if selected not in {item["key"] for item in identities}:
        selected = identities[0]["key"] if identities else ""
    return {
        **candidate,
        "identities": identities,
        "selected": selected,
        "sites": [
            site for site in cast(list[str], candidate["sites"]) if site not in off
        ],
    }


def _candidate(
    conn: sqlite3.Connection,
    key: str,
    title: str,
    off: Collection[str],
    supplied: tuple[str, str] | None = None,
) -> dict[str, object] | None:
    built = match_selection.build_match_candidate(
        conn,
        game_match.ScoredCandidate(
            key=key, title=title, score=1.0, exact=True, supplied=supplied
        ),
    )
    if built is None:
        return None
    candidate = _eligible(built, off)
    if supplied and candidate["selected"] != f"{supplied[0]}:{supplied[1]}":
        # A direct URL can be valid without being selectable as a catalog
        # partner (e.g. LC discovery is off). Never substitute another site.
        return None
    return candidate if candidate["identities"] else None


class Lookup:
    """One lookup context: catalog state, sites off and the open index."""

    def __init__(
        self,
        *,
        catalog: CatalogState,
        index_path: str | None,
        off: Collection[str],
        library_identities: Iterable[catalog_discover.LibraryIdentity] = (),
        resolve_ryuu: Resolver | None = None,
        find_owner: Callable[[str, str, list[dict[str, str]]], dict[str, object] | None]
        | None = None,
    ) -> None:
        self.catalog: CatalogState = catalog
        self.index_path: str | None = index_path if catalog == "ready" else None
        self.off: frozenset[str] = frozenset(off)
        self.library_identities: list[catalog_discover.LibraryIdentity] = list(
            library_identities
        )
        self.resolve_ryuu: Resolver | None = resolve_ryuu
        self.find_owner: Callable[
            [str, str, list[dict[str, str]]], dict[str, object] | None
        ] = find_owner or match_selection.find_match_conflict

    # -- one line -----------------------------------------------------------

    def _owner(self, identity: LookupIdentity) -> LookupOwner | None:
        site, url = identity["site"], identity["url"]
        if site == "f95":
            owner = self.find_owner(url, "", [])
        elif site == "lc":
            owner = self.find_owner("", url, [])
        else:
            owner = self.find_owner(
                "", "", [{"source": site, "id": identity["id"], "url": url}]
            )
        if not owner:
            return None
        return {"id": owner.get("id"), "title": str(owner.get("title") or "")}

    def _identity_reply(
        self, conn: sqlite3.Connection | None, identity: LookupIdentity
    ) -> dict[str, object]:
        reply: dict[str, object] = {
            "kind": "identity",
            "identity": identity,
            "existing": self._owner(identity),
            "candidate": None,
        }
        if not identity["enabled"]:
            reply.update(_site_off_error(identity))
            return reply
        if conn is not None:
            key = _card_key_for(conn, identity["site"], identity["id"])
            if key:
                reply["candidate"] = _candidate(
                    conn, key, "", self.off, (identity["site"], identity["id"])
                )
        return reply

    def _url_reply(
        self, conn: sqlite3.Connection | None, text: str
    ) -> dict[str, object]:
        result = classify_manual_link_url(
            _with_scheme(text), resolve_ryuu=self.resolve_ryuu
        )
        kind = result.get("kind")
        if kind in ("thread", "store_link"):
            identity = _identity(
                str(result.get("site") or ""),
                str(result.get("id") or ""),
                str(result.get("url") or ""),
                self.off,
            )
            return self._identity_reply(conn, identity)
        if kind == "unknown_host":
            return {
                "kind": "bookmark",
                "bookmark": {
                    "url": str(result.get("url") or ""),
                    "host": str(result.get("host") or ""),
                },
            }
        return {
            "kind": "unsupported" if kind == "malformed_known_site" else "invalid",
            "error": str(
                result.get("error") or msg("add.lookup.enter_valid_web_address")
            ),
            "error_code": str(result.get("error_code") or "invalid_site_url"),
        }

    def _code_reply(
        self, conn: sqlite3.Connection | None, text: str
    ) -> dict[str, object]:
        link = work_code_link(text)
        if link is None:
            return {
                "kind": "invalid",
                "error": msg("add.lookup.not_supported_game_code"),
                "error_code": "invalid_code",
            }
        return self._identity_reply(
            conn, _identity(link["source"], link["id"], link["url"], self.off)
        )

    def _text_reply(
        self, conn: sqlite3.Connection | None, text: str
    ) -> dict[str, object]:
        reply: dict[str, object] = {"kind": "text", "results": []}
        if conn is None or self.index_path is None:
            return reply
        if len(text.strip()) < MIN_TEXT_CHARS:
            return reply
        query = catalog_discover.DiscoverQuery(
            search=text.strip()[:200],
            exclude_sites=sorted(self.off),
            sort="rating",
            limit=_SEARCH_POOL,
        )
        found = catalog_discover.search(
            self.index_path, query, self.library_identities, prioritize_title=True
        )
        results: list[dict[str, object]] = []
        for card in rank_cards(text, cast(list[dict[str, object]], found["games"])):
            if len(results) >= MAX_RESULTS:
                break
            candidate = _candidate(
                conn, str(card["key"]), str(card.get("title") or ""), self.off
            )
            if candidate is None:
                continue
            candidate["library"] = card.get("library")
            results.append(candidate)
        reply["results"] = results
        reply["total"] = found["total"]
        return reply

    def _line(self, conn: sqlite3.Connection | None, text: str) -> dict[str, object]:
        kind = input_kind(text)
        if kind == "url":
            return self._url_reply(conn, text)
        if kind == "code":
            return self._code_reply(conn, text)
        if kind == "text":
            return self._text_reply(conn, text)
        return {"kind": "empty"}

    # -- the whole input ----------------------------------------------------

    def _rows(
        self, conn: sqlite3.Connection | None, lines: list[str]
    ) -> list[dict[str, object]]:
        rows: list[dict[str, object]] = []
        seen: dict[str, int] = {}
        for index, line in enumerate(lines[:MAX_LINES]):
            kind = input_kind(line)
            if kind == "url":
                reply = self._url_reply(conn, line)
            elif kind == "code":
                reply = self._code_reply(conn, line)
            else:
                reply = {
                    "kind": "invalid",
                    "error": msg("add.lookup.each_line_must_game_page_address"),
                    "error_code": "not_a_link",
                }
            row: dict[str, object] = {"index": index, "text": line, **reply}
            identity = cast(LookupIdentity | None, reply.get("identity"))
            bookmark = cast(LookupBookmark | None, reply.get("bookmark"))
            repeat_key = (
                identity["key"] if identity else bookmark["url"] if bookmark else ""
            )
            if repeat_key:
                if repeat_key in seen:
                    row = {
                        "index": index,
                        "text": line,
                        "kind": "repeat",
                        "repeat_of": seen[repeat_key],
                        "error": msg("add.paste.this_link_is_already"),
                        "error_code": "repeated_link",
                    }
                else:
                    seen[repeat_key] = index
            rows.append(row)
        return rows

    def run(self, text: str) -> dict[str, object]:
        reply: dict[str, object] = {"success": True, "catalog": self.catalog}
        lines = split_lines(text[:MAX_QUERY_CHARS])
        conn: sqlite3.Connection | None = None
        try:
            if self.index_path is not None:
                conn = game_match.open_index(self.index_path)
            if not lines:
                reply["kind"] = "empty"
            elif len(lines) > 1:
                reply["kind"] = "multi"
                reply["rows"] = self._rows(conn, lines)
                reply["truncated"] = len(lines) > MAX_LINES
            else:
                reply.update(self._line(conn, lines[0]))
        finally:
            if conn is not None:
                conn.close()
        return reply


def lookup_input(
    text: object,
    *,
    catalog: CatalogState,
    index_path: str | None,
    off: Collection[str],
    library_identities: Iterable[catalog_discover.LibraryIdentity] = (),
    resolve_ryuu: Resolver | None = None,
) -> dict[str, object]:
    """Answer one Add game lookup; see the module docstring for the order."""
    if not isinstance(text, str):
        return {
            "success": False,
            "error": msg("add.lookup.enter_title_game_address_or_game"),
            "error_code": "invalid_query",
        }
    return Lookup(
        catalog=catalog,
        index_path=index_path,
        off=off,
        library_identities=library_identities,
        resolve_ryuu=resolve_ryuu,
    ).run(text)
