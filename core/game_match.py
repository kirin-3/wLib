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
from collections.abc import Collection, Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from core.catalog_discover import META_BUILT_AT
from core.catalog_format import RELATION_ALTERNATIVE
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
# One trailing version token: "Game 4.5 v1.0" -> "Game 4.5".
# A trailing version needs a "v"/"ver" mark or a dot: a bare number such as
# "Title 2" is usually a sequel, not a version.
_TRAILING_VERSION_RE = re.compile(
    r"[\s._-]+(?:v(?:er)?\.?\s?\d+(?:\.\d+)*|\d+(?:\.\d+)+)[a-z]?\s*$",
    re.IGNORECASE,
)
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
    # The `(site, id)` identity that found this group (a DLsite code in the
    # name, or a catalog partner of the game's own identity), if any. The
    # preview selects it by default.
    supplied: tuple[str, str] | None = None


ReviewReason = Literal[
    "tie",
    "close_score",
    "low_score",
    "short_name",
    "conflict",
    "several_ids",
    "truncated",
    "more_candidates",
    "edition",
]
"""Why a match needs review: `tie` (equal best names or scores), `close_score`
(a runner-up within the margin), `low_score` (best fuzzy score under the sure
score), `short_name` (fewer than four normalized characters), `conflict` (an
exact ID disagrees with the match), `several_ids` (exact IDs name several
groups), `truncated` (the capped fuzzy search may have missed a competitor),
`more_candidates` (more candidates than the three shown) and `edition`
(another candidate is a related edition of the same work, `alt_ids`)."""


@dataclass(frozen=True)
class Decision:
    status: Literal["sure", "unsure", "none"]
    match: ScoredCandidate | None
    candidates: tuple[ScoredCandidate, ...]
    reasons: tuple[ReviewReason, ...] = ()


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


def _ordered(candidates: Sequence[ScoredCandidate]) -> list[ScoredCandidate]:
    return sorted(
        candidates,
        key=lambda c: (-c.score, not c.exact, c.title.casefold(), c.key),
    )


def _review(ordered: Sequence[ScoredCandidate], *reasons: ReviewReason) -> Decision:
    found: list[ReviewReason] = list(reasons)
    if len(ordered) > MAX_CANDIDATES:
        found.append("more_candidates")
    return Decision(
        status="unsure",
        match=None,
        candidates=tuple(ordered[:MAX_CANDIDATES]),
        reasons=tuple(dict.fromkeys(found)),
    )


def decide(
    candidates: Sequence[ScoredCandidate],
    *,
    query_length: int = MIN_SURE_LENGTH,
    truncated: bool = False,
) -> Decision:
    """Apply the sure rule to scored candidates, one candidate per group.

    `truncated` says the fuzzy search stopped at its cap, so a fuzzy best
    cannot be shown to be unique. No site or provider ever breaks a tie.
    """
    if not candidates:
        return Decision(status="none", match=None, candidates=())

    ordered = _ordered(candidates)
    top = tuple(ordered[:MAX_CANDIDATES])

    # A DLsite work code match is sure when unique, regardless of title length.
    dlsite_hits = [c for c in ordered if c.dlsite]
    if dlsite_hits:
        if len(dlsite_hits) == 1:
            return Decision(
                status="sure", match=dlsite_hits[0], candidates=(dlsite_hits[0],)
            )
        return _review(dlsite_hits, "several_ids")

    if query_length < MIN_SURE_LENGTH:
        return _review(ordered, "short_name")

    exact_hits = [c for c in ordered if c.exact]
    if exact_hits:
        if len(exact_hits) == 1:
            return Decision(status="sure", match=exact_hits[0], candidates=top)
        return _review(ordered, "tie")

    best = ordered[0]
    second = ordered[1] if len(ordered) > 1 else None
    reason: ReviewReason | None = None
    if best.score < SURE_FUZZY_SCORE - _EPSILON:
        reason = "low_score"
    elif second is not None and abs(best.score - second.score) <= _EPSILON:
        reason = "tie"
    elif (
        second is not None and best.score - second.score < SURE_FUZZY_MARGIN - _EPSILON
    ):
        reason = "close_score"
    if reason is None and not truncated:
        return Decision(status="sure", match=best, candidates=top)
    reasons: list[ReviewReason] = [reason] if reason else []
    if truncated:
        reasons.append("truncated")
    return _review(ordered, *reasons)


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
    """Every eligible title and alias mapped to its distinct catalog groups."""

    exact: dict[str, frozenset[str]]


_EMPTY_INDEX = NameIndex(exact={})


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
    buckets: dict[str, set[str]] = {}
    for key, titles in cast(
        Iterable[tuple[str, str]],
        conn.execute("SELECT key, match_titles FROM games"),
    ):
        for line in titles.splitlines():
            if sq := squash(line):
                buckets.setdefault(sq, set()).add(key)
    return NameIndex(exact={sq: frozenset(keys) for sq, keys in buckets.items()})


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
        list[tuple[str, str]],
        conn.execute(
            "SELECT key, value FROM entry_ids WHERE kind = 'dlsite' "
            + f"AND value IN ({placeholders}) ORDER BY key, value",
            list(codes),
        ).fetchall(),
    )
    code_by_key: dict[str, str] = {}
    for key, value in rows:
        if key not in exclude_keys:
            _ = code_by_key.setdefault(key, value)
    if not code_by_key:
        return None
    titles = _titles_for_keys(conn, list(code_by_key))
    candidates = [
        ScoredCandidate(
            key=key,
            title=titles[key],
            score=1.0,
            exact=True,
            dlsite=True,
            supplied=("dlsite", code),
        )
        for key, code in code_by_key.items()
        if key in titles
    ]
    if not candidates:
        return None
    return decide(candidates)


def _fuzzy_rows(
    conn: sqlite3.Connection, clean_name: str
) -> tuple[list[tuple[str, str, str]], bool]:
    """Rows whose search text holds the name's longest words; `(rows, truncated)`.

    At most `FUZZY_PREFILTER_LIMIT` rows are read. `truncated` is true when
    the cap was reached, so a row past it may score as well as the best one.
    """
    normalized = normalize_text(clean_name)
    if not normalized:
        return [], False
    words = [
        word
        for word in dict.fromkeys(normalized.split())
        if len(word) >= FUZZY_PREFILTER_MIN_WORD_LEN
    ]
    longest = sorted(words, key=len, reverse=True)[:FUZZY_PREFILTER_MAX_WORDS]
    if not longest:
        longest = [normalized]

    # A close runner-up may have a typo in one word even if the best
    # contains every word. Include it before checking the winning margin.
    clauses = " OR ".join("match_titles LIKE ? ESCAPE '\\'" for _ in longest)
    args: list[object] = [_like(word) for word in longest]
    args.append(FUZZY_PREFILTER_LIMIT + 1)
    rows = cast(
        list[tuple[str, str, str]],
        conn.execute(
            "SELECT key, title, match_titles FROM games "
            + f"WHERE {clauses} ORDER BY key LIMIT ?",
            args,
        ).fetchall(),
    )
    truncated = len(rows) > FUZZY_PREFILTER_LIMIT
    return rows[:FUZZY_PREFILTER_LIMIT], truncated


def _exact_variants(text: str, cleaned: str) -> list[str]:
    """Squashed names to look up exactly, most specific first.

    The text as it is, then without only its trailing version, then the
    guessed title with its brackets kept, then the fully cleaned name
    (`cleaned`, squashed).
    """
    plain = " ".join(text.split()).strip(" -._")
    without_version = _TRAILING_VERSION_RE.sub("", plain).strip(" -._")
    bracketed = " ".join(guess_title_and_version(plain)[0].split())
    return list(
        dict.fromkeys(
            name
            for name in (
                squash(plain),
                squash(without_version),
                squash(bracketed),
                cleaned,
            )
            if name
        )
    )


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

    # The most specific name with an exact match wins: an edition label such
    # as "(Mac版)" or "(Demo)" names that edition, not the base work.
    for variant in _exact_variants(without_codes, sq):
        exact_keys = names.exact.get(variant)
        if not exact_keys:
            continue
        ordered_keys = sorted(key for key in exact_keys if key not in exclude_keys)
        titles = _titles_for_keys(conn, ordered_keys)
        exact_candidates = [
            ScoredCandidate(key=key, title=titles[key], score=1.0, exact=True)
            for key in ordered_keys
            if key in titles
        ]
        if exact_candidates:
            return decide(exact_candidates, query_length=len(variant))

    if len(sq) < 2:
        return Decision(status="none", match=None, candidates=())

    scored: list[ScoredCandidate] = []
    rows, truncated = _fuzzy_rows(conn, clean_name)
    for key, title, titles in rows:
        if key in exclude_keys:
            continue
        best = max(
            (
                _similarity_squashed(sq, line)
                for line in map(squash, titles.splitlines())
            ),
            default=0.0,
        )
        if best >= MIN_CANDIDATE_SCORE:
            scored.append(ScoredCandidate(key=key, title=title, score=best))
    return decide(scored, query_length=len(sq), truncated=truncated)


def _group_ids(conn: sqlite3.Connection, key: str) -> dict[str, set[str]]:
    """Every identity of one group, by kind, casefolded."""
    found: dict[str, set[str]] = {}
    for kind, value in cast(
        list[tuple[str, str]],
        conn.execute(
            "SELECT kind, value FROM entry_ids WHERE key = ?", (key,)
        ).fetchall(),
    ):
        found.setdefault(kind, set()).add(value.casefold())
    return found


def group_identity_keys(conn: sqlite3.Connection, key: str) -> dict[str, str]:
    """Every `kind:id` identity of one group, shown or from a site turned off.

    Maps the casefolded key to the key as the index stores it.
    """
    found: dict[str, str] = {}
    for table in ("entry_ids", "hidden_ids"):
        for kind, value in cast(
            list[tuple[str, str]],
            conn.execute(
                f"SELECT kind, value FROM {table} WHERE key = ?", (key,)
            ).fetchall(),
        ):
            identity = f"{kind.strip().lower()}:{value.strip()}"
            _ = found.setdefault(identity.casefold(), identity)
    return found


def _alternative_ids(conn: sqlite3.Connection, key: str) -> dict[str, set[str]]:
    """The exact alternative listings of one group's work, by kind, casefolded."""
    found: dict[str, set[str]] = {}
    for kind, value in cast(
        list[tuple[str, str]],
        conn.execute(
            "SELECT kind, value FROM alt_ids WHERE key = ? AND relation = ?",
            (key, RELATION_ALTERNATIVE),
        ).fetchall(),
    ):
        found.setdefault(kind, set()).add(value.casefold())
    return found


def _conflicts(
    conn: sqlite3.Connection,
    key: str,
    known_ids: Collection[tuple[str, str]],
) -> bool:
    """True when the group holds IDs of a known kind but not the known one.

    A known ID that is an exact alternative listing of the group's work (an
    older thread or a translation of the same code) is the same work, not a
    conflict. An ambiguous listing is not evidence either way.
    """
    if not known_ids:
        return False
    group = _group_ids(conn, key)
    wanted: dict[str, set[str]] = {}
    for kind, value in known_ids:
        if value:
            wanted.setdefault(kind, set()).add(value.casefold())
    alternatives = _alternative_ids(conn, key) if wanted.keys() & group.keys() else {}
    return any(
        kind in group
        and not (values & group[kind])
        and not (values & alternatives.get(kind, set()))
        for kind, values in wanted.items()
    )


def edition_rivals(conn: sqlite3.Connection, key: str) -> set[str]:
    """Groups that hold another listing of the same work as `key`.

    The works `key` is a listing of (its own group, and each group whose
    `alt_ids` hold one of its identities), and every group holding an
    alternative or ambiguous listing of one of those works.
    """
    return {
        str(other)
        for (other,) in cast(
            list[tuple[str]],
            conn.execute(
                "WITH mine(kind, value) AS "
                + "(SELECT kind, value FROM entry_ids WHERE key = :key), "
                + "works(key) AS (SELECT :key UNION SELECT a.key FROM alt_ids a "
                + "JOIN mine m ON a.kind = m.kind AND a.value = m.value) "
                + "SELECT key FROM works WHERE key != :key "
                + "UNION SELECT e.key FROM alt_ids a JOIN works w ON a.key = w.key "
                + "JOIN entry_ids e ON e.kind = a.kind AND e.value = a.value "
                + "WHERE e.key != :key",
                {"key": key},
            ).fetchall(),
        )
    }


def _checked(
    conn: sqlite3.Connection,
    decision: Decision,
    known_ids: Collection[tuple[str, str]],
    *,
    name: str = "",
    exclude_keys: Collection[str] = (),
) -> Decision:
    """Turn a sure decision into review when exact evidence disagrees with it.

    With `name` (a match found by its title, not by an exact ID) a sure match
    also needs review when the catalog holds another edition of its work
    (`edition_rivals()`): the rivals join the candidates, so the review shows
    each edition and nothing is linked automatically.
    """
    if decision.status != "sure" or decision.match is None:
        return decision
    candidates = decision.candidates or (decision.match,)
    if _conflicts(conn, decision.match.key, known_ids):
        return Decision(
            status="unsure",
            match=None,
            candidates=candidates,
            reasons=("conflict",),
        )
    if not name:
        return decision
    rivals = edition_rivals(conn, decision.match.key).difference(exclude_keys)
    if not rivals:
        return decision
    shown = {c.key for c in candidates}
    titles = _titles_for_keys(conn, sorted(rivals - shown))
    added = [
        ScoredCandidate(key=key, title=title, score=similarity(name, title))
        for key, title in titles.items()
    ]
    if not added and not shown & rivals:
        return decision
    ordered = _ordered([*candidates, *added])
    return Decision(
        status="unsure",
        match=None,
        candidates=tuple(ordered[:MAX_CANDIDATES]),
        reasons=("edition",),
    )


def decide_partners(
    conn: sqlite3.Connection,
    partners: Sequence[ScoredCandidate],
    *,
    known_ids: Collection[tuple[str, str]],
    name: str,
    path: str,
) -> Decision:
    """A group partner outranks a title guess, but never a conflicting identity."""
    codes = [*dlsite_codes(name), *dlsite_codes(path)]
    alternatives = _lookup_dlsite(conn, codes, exclude_keys={p.key for p in partners})
    if alternatives:
        return _review(_ordered([*partners, *alternatives.candidates]), "conflict")
    if len(partners) > 1:
        return _review(_ordered(partners), "conflict")
    return _checked(
        conn, decide(partners), [*known_ids, *(("dlsite", code) for code in codes)]
    )


def match_against_conn(
    conn: sqlite3.Connection,
    index_path: str | os.PathLike[str],
    cache: ExactNameCache,
    *,
    name: str = "",
    folder: str = "",
    path: str = "",
    exclude_keys: Collection[str] = (),
    known_ids: Collection[tuple[str, str]] = (),
) -> tuple[Decision, str]:
    """Match one item against an open Discover index; returns `(decision, version)`.

    `known_ids` are `(kind, value)` store identities the item already has
    (for example its DLsite link). A match whose group has other IDs of the
    same kind is a conflict and needs review. DLsite codes in the name, folder
    or path that the catalog does not know count the same way against a name
    match.
    """
    _folder_clean, folder_version = query_name(folder) if folder else ("", "")
    _name_clean, name_version = query_name(name) if name else ("", "")
    version = folder_version or name_version

    codes = list(
        dict.fromkeys((*dlsite_codes(name), *dlsite_codes(folder), *dlsite_codes(path)))
    )
    if codes:
        if hit := _lookup_dlsite(conn, codes, exclude_keys=exclude_keys):
            return _checked(conn, hit, known_ids), version

    # A code the catalog does not know is still exact evidence against a
    # group that lists another DLsite work.
    name_known = [*known_ids, *(("dlsite", code) for code in codes)]
    names = cache.get(conn, index_path)
    primary = (
        _lookup_name(conn, names, name, exclude_keys=exclude_keys)
        if name
        else Decision("none", None, ())
    )
    primary = _checked(conn, primary, name_known, name=name, exclude_keys=exclude_keys)
    if not folder or squash(folder) == squash(name):
        return primary, version

    secondary = _checked(
        conn,
        _lookup_name(conn, names, folder, exclude_keys=exclude_keys),
        name_known,
        name=folder,
        exclude_keys=exclude_keys,
    )
    if not secondary.candidates:
        return primary, version
    if not primary.candidates:
        return secondary, version
    # Neither an exact disagreement nor a known conflict can be resolved by
    # simply taking whichever input was searched first.
    first = primary.match
    second = secondary.match
    conflict = "conflict" in primary.reasons or "conflict" in secondary.reasons
    if first and second:
        if first.key == second.key:
            return primary, version
        conflict = True
    elif not conflict:
        if first and not any(c.exact for c in secondary.candidates):
            return primary, version
        if second and not any(c.exact for c in primary.candidates):
            return secondary, version

    merged: dict[str, ScoredCandidate] = {c.key: c for c in primary.candidates}
    for c in secondary.candidates:
        existing = merged.get(c.key)
        if existing is None or c.score > existing.score:
            merged[c.key] = c
    reasons: list[ReviewReason] = [*primary.reasons, *secondary.reasons]
    if conflict:
        reasons.append("conflict")
    return _review(_ordered(list(merged.values())), *reasons), version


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
