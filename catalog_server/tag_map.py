# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and check the curated DLsite genre map."""

import logging
from dataclasses import dataclass, field
from pathlib import Path

from .sources.dlsite import normalize_genre_id
from .store import CatalogStore, StateStore

MAP_PATH = Path(__file__).with_name("data") / "dlsite_tag_map.tsv"
_HEADER = "genre_id\taction\ttarget\tnote"
_ACTIONS = frozenset({"tag", "keep", "hint", "drop"})
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TagMapEntry:
    line: int
    genre_id: str
    action: str
    target: str
    note: str


@dataclass(frozen=True)
class TagMapResult:
    rows: int = 0
    changed: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    file_problem: str = ""


def read_tag_map(path: str | Path) -> tuple[list[TagMapEntry], list[str]]:
    """Return valid rows and diagnostics for dropped rows."""
    entries: list[TagMapEntry] = []
    dropped: list[str] = []
    seen: dict[str, str] = {}
    lines = (
        (number, line)
        for number, line in enumerate(
            Path(path).read_text(encoding="utf-8-sig").splitlines(), 1
        )
        if line.strip() and not line.lstrip().startswith("#")
    )
    header = next(lines, None)
    if header is None or header[1].rstrip() != _HEADER:
        raise ValueError("expected the genre_id, action, target and note TSV header")
    for number, line in lines:
        columns = [part.strip() for part in line.split("\t", 3)]
        if len(columns) < 2:
            dropped.append(
                f"Line {number}: expected at least a genre ID and an action."
            )
            continue
        # Editors often trim the trailing tabs of an empty target and note.
        columns += [""] * (4 - len(columns))
        raw_id, action, target, note = columns
        genre_id = normalize_genre_id(raw_id)
        label = f"Line {number} (genre {raw_id or 'missing'})"
        if not genre_id:
            dropped.append(f"{label}: expected a numeric genre ID.")
        elif action not in _ACTIONS:
            dropped.append(f"{label}: unknown action {action!r}.")
        elif action == "hint" and not (
            target.startswith("engine:") and target.removeprefix("engine:").strip()
        ):
            dropped.append(f"{label}: expected an engine:<value> hint.")
        elif genre_id in seen and (seen[genre_id], action) != ("tag", "tag"):
            dropped.append(f"{label}: only tag entries can share a genre ID.")
        else:
            seen[genre_id] = action
            entries.append(TagMapEntry(number, genre_id, action, target, note))
    return entries, dropped


def publish_tag_map(
    catalog: CatalogStore, state: StateStore, path: str | Path = MAP_PATH
) -> TagMapResult:
    """Replace the snapshot's map and report any changes or rejected rows."""
    try:
        entries, dropped = read_tag_map(path)
    except (OSError, ValueError) as exc:
        problem = f"Could not read the DLsite tag map: {exc}"
        log.warning("%s", problem)
        _ = catalog.replace_tag_map([])
        return TagMapResult(file_problem=problem)

    names = state.dlsite_genre_names()
    f95_tags = catalog.f95_tag_names()
    changed: list[str] = []
    rows: list[tuple[str, str, str, str, str]] = []
    for entry in entries:
        name = names.get(entry.genre_id) or entry.note
        action, target = entry.action, entry.target
        if action == "tag":
            canonical = f95_tags.get(target.casefold())
            if canonical is None:
                changed.append(
                    f"Line {entry.line} (genre {entry.genre_id}): "
                    + f"unknown F95 tag {target!r}, kept as {name!r}."
                )
                action, target = "keep", name
            else:
                target = canonical
        elif action == "keep":
            target = target or name
        elif action == "drop":
            target = ""
        rows.append(("dlsite", entry.genre_id, name, action, target))
    return TagMapResult(catalog.replace_tag_map(rows), changed, dropped)
