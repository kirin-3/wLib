# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline matching of local game folder names and titles to the Discover index.

Reads only the device-local `discover-index.db` and never accesses the network.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import unicodedata
from collections import Counter
from collections.abc import Collection, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from core.catalog_discover import META_BUILT_AT
from core.game_scan import guess_title_and_version
from core.tag_keys import normalize_text

MIN_SURE_LENGTH = 4
SURE_FUZZY_SCORE = 0.92
SURE_FUZZY_MARGIN = 0.1
PREFIX_SCORE_FLOOR = 0.85
MIN_CANDIDATE_SCORE = 0.55
MAX_CANDIDATES = 3
FUZZY_PREFILTER_LIMIT = 200
FUZZY_PREFILTER_MAX_WORDS = 3
FUZZY_PREFILTER_MIN_WORD_LEN = 3

GENERIC_FOLDER_NAMES: frozenset[str] = frozenset(
    {"game", "bin", "x64", "x86", "windows", "linux", "www", "data"}
)

_EPSILON = 1e-9
_BRACKETED_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】")
_DLSITE_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])((?:RJ|RE|VJ|BJ)\d{6}(?:\d{2})?)(?!\d)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ScoredCandidate:
    key: str
    title: str
    score: float
    exact: bool = False
    dlsite: bool = False


@dataclass(frozen=True)
class Decision:
    status: Literal["sure", "unsure", "none"]
    match: ScoredCandidate | None
    candidates: tuple[ScoredCandidate, ...]


def squash(text: str) -> str:
    """NFKD + casefold, keeping letters and digits of every script."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text).casefold() if ch.isalnum()
    )


def dlsite_codes(text: str) -> list[str]:
    """DLsite work codes found in `text`, uppercased and deduplicated in order."""
    if not text:
        return []
    return list(
        dict.fromkeys(
            match.group(1).upper() for match in _DLSITE_CODE_RE.finditer(text)
        )
    )


def query_name(raw: str) -> tuple[str, str]:
    """Clean game name and parsed version from a folder name or title.

    Uses `guess_title_and_version()` for version/platform stripping, then
    removes `[...]`, `(...)` and `【...】` text.
    """
    text = raw.strip()
    if not text:
        return "", ""
    title, version = guess_title_and_version(text)
    cleaned = _BRACKETED_RE.sub(" ", title)
    if cleaned != title:
        stripped = cleaned.strip()
        if stripped:
            title2, version2 = guess_title_and_version(stripped)
            title = title2
            version = version or version2
        else:
            title = ""
    title = " ".join(title.split()).strip(" -._")
    return title, version


def _similarity_squashed(sa: str, sb: str) -> float:
    if not sa or not sb:
        return 0.0
    if sa == sb:
        return 1.0
    if len(sa) < 2 or len(sb) < 2:
        return 0.0
    pairs_a = Counter(sa[i : i + 2] for i in range(len(sa) - 1))
    pairs_b = Counter(sb[i : i + 2] for i in range(len(sb) - 1))
    overlap = sum((pairs_a & pairs_b).values())
    dice = (2.0 * overlap) / ((len(sa) - 1) + (len(sb) - 1))
    if sa.startswith(sb) or sb.startswith(sa):
        return max(dice, PREFIX_SCORE_FLOOR)
    return dice


def similarity(a: str, b: str) -> float:
    """Dice coefficient on squashed character pairs, with 0.85 prefix floor."""
    return _similarity_squashed(squash(a), squash(b))


def decide(
    candidates: Sequence[ScoredCandidate],
    *,
    query_length: int = MIN_SURE_LENGTH,
) -> Decision:
    """Apply the sure rule to scored candidates."""
    if not candidates:
        return Decision(status="none", match=None, candidates=())

    ordered = sorted(
        candidates,
        key=lambda c: (-c.score, not c.exact, c.title.casefold(), c.key),
    )
    top = tuple(ordered[:MAX_CANDIDATES])

    # A DLsite work code match is sure when unique, regardless of title length.
    dlsite_hits = [c for c in ordered if c.dlsite]
    if dlsite_hits:
        if len(dlsite_hits) == 1:
            return Decision(
                status="sure", match=dlsite_hits[0], candidates=(dlsite_hits[0],)
            )
        return Decision(
            status="unsure", match=None, candidates=tuple(dlsite_hits[:MAX_CANDIDATES])
        )

    if query_length < MIN_SURE_LENGTH:
        return Decision(status="unsure", match=None, candidates=top)

    exact_hits = [c for c in ordered if c.exact]
    if exact_hits:
        if len(exact_hits) == 1:
            return Decision(status="sure", match=exact_hits[0], candidates=top)
        return Decision(status="unsure", match=None, candidates=top)

    best = ordered[0]
    second = ordered[1] if len(ordered) > 1 else None
    if best.score >= SURE_FUZZY_SCORE - _EPSILON and (
        second is None or best.score - second.score >= SURE_FUZZY_MARGIN - _EPSILON
    ):
        return Decision(status="sure", match=best, candidates=top)
    return Decision(status="unsure", match=None, candidates=top)


def folder_name_for_exe(exe_path: str) -> str:
    """Folder name holding `exe_path`, walking past generic subfolders like `x64/`."""
    raw = (exe_path or "").strip()
    if not raw:
        return ""
    current = os.path.dirname(raw)
    for _ in range(4):
        name = os.path.basename(current)
        if not name:
            return ""
        if name.casefold() not in GENERIC_FOLDER_NAMES:
            return name
        parent = os.path.dirname(current)
        if parent == current:
            return ""
        current = parent
    return os.path.basename(current)


def _like(word: str) -> str:
    escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


@dataclass(frozen=True)
class NameIndex:
    """Exact squashed names of threaded rows, and the squashed developer names.

    `search_text` holds every title and every developer of a game group, in no
    marked order. A line whose squashed form is a developer name (and not the
    row's own title) is not a title, so it must not match a folder name.
    """

    exact: dict[str, frozenset[str]]
    developers: frozenset[str]

    def title_lines(self, title: str, search_text: str) -> list[str]:
        """Squashed title and alternate titles of one row, developers left out."""
        own = squash(title)
        names = [own] if own else []
        for line in search_text.splitlines():
            sq = squash(line)
            if sq and (sq == own or sq not in self.developers):
                names.append(sq)
        return names


_EMPTY_INDEX = NameIndex(exact={}, developers=frozenset())


class ExactNameCache:
    """Thread-safe cache of the `NameIndex` of one Discover index build."""

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._path: str = ""
        self._built_at: str = ""
        self._map: NameIndex = _EMPTY_INDEX

    def get(
        self, conn: sqlite3.Connection, index_path: str | os.PathLike[str]
    ) -> NameIndex:
        path_key = str(Path(index_path))
        row = cast(
            tuple[object] | None,
            conn.execute(
                "SELECT value FROM meta WHERE key = ?", (META_BUILT_AT,)
            ).fetchone(),
        )
        built_at = str(row[0]) if row else ""
        with self._lock:
            if (
                self._map is not _EMPTY_INDEX
                and self._path == path_key
                and self._built_at == built_at
            ):
                return self._map
        built = _build_exact_map(conn)
        with self._lock:
            self._path = path_key
            self._built_at = built_at
            self._map = built
            return self._map

    def clear(self) -> None:
        with self._lock:
            self._path = ""
            self._built_at = ""
            self._map = _EMPTY_INDEX


def _build_exact_map(conn: sqlite3.Connection) -> NameIndex:
    developers = frozenset(
        sq
        for (developer,) in cast(
            list[tuple[str | None]],
            conn.execute("SELECT DISTINCT developer FROM games").fetchall(),
        )
        if developer and (sq := squash(developer))
    )
    names = NameIndex(exact={}, developers=developers)
    buckets: dict[str, set[str]] = {}
    rows = cast(
        list[tuple[str, str, str]],
        conn.execute(
            "SELECT key, title, search_text FROM games "
            + "WHERE f95_id IS NOT NULL OR lc_id IS NOT NULL"
        ).fetchall(),
    )
    for key, title, search_text in rows:
        for sq in names.title_lines(title, search_text):
            buckets.setdefault(sq, set()).add(key)
    return NameIndex(
        exact={sq: frozenset(keys) for sq, keys in buckets.items()},
        developers=developers,
    )


def open_index(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """Open `discover-index.db` read-only."""
    return sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)


def _titles_for_keys(conn: sqlite3.Connection, keys: Sequence[str]) -> dict[str, str]:
    if not keys:
        return {}
    placeholders = ", ".join("?" * len(keys))
    rows = cast(
        list[tuple[str, str]],
        conn.execute(
            f"SELECT key, title FROM games WHERE key IN ({placeholders})",
            list(keys),
        ).fetchall(),
    )
    return dict(rows)


def _lookup_dlsite(
    conn: sqlite3.Connection,
    codes: Sequence[str],
    *,
    exclude_keys: Collection[str] = (),
) -> Decision | None:
    if not codes:
        return None
    placeholders = ", ".join("?" * len(codes))
    rows = cast(
        list[tuple[str]],
        conn.execute(
            f"SELECT DISTINCT key FROM entry_ids WHERE kind = 'dlsite' AND value IN ({placeholders})",
            list(codes),
        ).fetchall(),
    )
    keys = [key for (key,) in rows if key not in exclude_keys]
    if not keys:
        return None
    titles = _titles_for_keys(conn, keys)
    candidates = [
        ScoredCandidate(key=key, title=titles[key], score=1.0, exact=True, dlsite=True)
        for key in keys
        if key in titles
    ]
    if not candidates:
        return None
    return decide(candidates)


def _fuzzy_rows(
    conn: sqlite3.Connection, clean_name: str
) -> list[tuple[str, str, str]]:
    normalized = normalize_text(clean_name)
    if not normalized:
        return []
    words = [
        word
        for word in dict.fromkeys(normalized.split())
        if len(word) >= FUZZY_PREFILTER_MIN_WORD_LEN
    ]
    longest = sorted(words, key=len, reverse=True)[:FUZZY_PREFILTER_MAX_WORDS]
    if not longest:
        longest = [normalized]

    def run(joiner: str) -> list[tuple[str, str, str]]:
        clauses = joiner.join("search_text LIKE ? ESCAPE '\\'" for _ in longest)
        args: list[object] = [_like(word) for word in longest]
        args.append(FUZZY_PREFILTER_LIMIT)
        return cast(
            list[tuple[str, str, str]],
            conn.execute(
                "SELECT key, title, search_text FROM games "
                + f"WHERE (f95_id IS NOT NULL OR lc_id IS NOT NULL) AND ({clauses}) "
                + "LIMIT ?",
                args,
            ).fetchall(),
        )

    rows = run(" AND ")
    if not rows and len(longest) > 1:
        rows = run(" OR ")
    return rows


def _lookup_name(
    conn: sqlite3.Connection,
    names: NameIndex,
    raw_name: str,
    *,
    exclude_keys: Collection[str] = (),
) -> Decision:
    # Strip any unmatched DLsite code so the rest of the name can match.
    without_codes = _DLSITE_CODE_RE.sub(" ", raw_name)
    clean_name, _version = query_name(without_codes)
    sq = squash(clean_name)
    if not sq:
        return Decision(status="none", match=None, candidates=())

    exact_keys = names.exact.get(sq)
    if exact_keys:
        ordered_keys = sorted(key for key in exact_keys if key not in exclude_keys)
        titles = _titles_for_keys(conn, ordered_keys)
        exact_candidates = [
            ScoredCandidate(key=key, title=titles[key], score=1.0, exact=True)
            for key in ordered_keys
            if key in titles
        ]
        if exact_candidates:
            return decide(exact_candidates, query_length=len(sq))

    if len(sq) < 2:
        return Decision(status="none", match=None, candidates=())

    scored: list[ScoredCandidate] = []
    for key, title, search_text in _fuzzy_rows(conn, clean_name):
        if key in exclude_keys:
            continue
        best = max(
            (
                _similarity_squashed(sq, line)
                for line in names.title_lines(title, search_text)
            ),
            default=0.0,
        )
        if best >= MIN_CANDIDATE_SCORE:
            scored.append(ScoredCandidate(key=key, title=title, score=best))
    return decide(scored, query_length=len(sq))


def match_against_conn(
    conn: sqlite3.Connection,
    index_path: str | os.PathLike[str],
    cache: ExactNameCache,
    *,
    name: str = "",
    folder: str = "",
    path: str = "",
    exclude_keys: Collection[str] = (),
) -> tuple[Decision, str]:
    """Match one item against an open Discover index; returns `(decision, version)`."""
    _folder_clean, folder_version = query_name(folder) if folder else ("", "")
    _name_clean, name_version = query_name(name) if name else ("", "")
    version = folder_version or name_version

    codes = list(
        dict.fromkeys((*dlsite_codes(name), *dlsite_codes(folder), *dlsite_codes(path)))
    )
    if codes:
        if hit := _lookup_dlsite(conn, codes, exclude_keys=exclude_keys):
            return hit, version

    names = cache.get(conn, index_path)
    primary = (
        _lookup_name(conn, names, name, exclude_keys=exclude_keys)
        if name
        else Decision("none", None, ())
    )
    if primary.status == "sure":
        return primary, version

    if folder:
        name_sq = squash(_DLSITE_CODE_RE.sub(" ", query_name(name)[0])) if name else ""
        folder_sq = squash(_DLSITE_CODE_RE.sub(" ", query_name(folder)[0]))
        if folder_sq and folder_sq != name_sq:
            secondary = _lookup_name(conn, names, folder, exclude_keys=exclude_keys)
            if secondary.status == "sure":
                return secondary, version
            if secondary.candidates:
                merged: dict[str, ScoredCandidate] = {
                    c.key: c for c in primary.candidates
                }
                for c in secondary.candidates:
                    existing = merged.get(c.key)
                    if existing is None or c.score > existing.score:
                        merged[c.key] = c
                ordered = sorted(
                    merged.values(),
                    key=lambda c: (-c.score, not c.exact, c.title.casefold(), c.key),
                )
                return (
                    Decision(
                        status="unsure",
                        match=None,
                        candidates=tuple(ordered[:MAX_CANDIDATES]),
                    ),
                    version,
                )

    return primary, version


def match_name(
    index_path: str | os.PathLike[str],
    *,
    name: str = "",
    folder: str = "",
    path: str = "",
    cache: ExactNameCache | None = None,
) -> tuple[Decision, str]:
    """Convenience wrapper that opens `index_path` read-only and matches one item."""
    active_cache = cache if cache is not None else ExactNameCache()
    with closing(open_index(index_path)) as conn:
        return match_against_conn(
            conn, index_path, active_cache, name=name, folder=folder, path=path
        )
