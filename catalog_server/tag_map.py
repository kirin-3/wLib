# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and check the curated tag maps (DLsite genres, Steam, itch.io and VNDB tags)."""

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from .sources.dlsite import normalize_genre_id
from .sources.vndb import TAGS_DUMP_KEY
from .store import CatalogStore, StateStore, VndbTag

DATA_DIR = Path(__file__).with_name("data")
_ACTIONS = frozenset({"tag", "keep", "hint", "drop"})
# The tag ID of each site's default row: the action for IDs the map does not list.
DEFAULT_ID = "*"
_VNDB_TAG_ID_RE = re.compile(r"g?([0-9]+)")
log = logging.getLogger(__name__)


def normalize_vndb_tag_id(value: object) -> str:
    """`g` and the number of a VNDB tag ID (`g133`, `G0133` and `133` give
    `g133`); empty when the value is not a tag ID."""
    match = _VNDB_TAG_ID_RE.fullmatch(str(value).strip().casefold())
    return f"g{int(match.group(1))}" if match else ""


def normalize_numeric_tag_id(value: object) -> str:
    """A numeric tag ID without leading zeros (Steam); empty when it is not one."""
    text = str(value).strip()
    return str(int(text)) if text.isdecimal() and len(text) <= 12 else ""


_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]*")


def normalize_tag_slug(value: object) -> str:
    """An itch.io tag slug in lower case; empty when it is not one."""
    text = str(value).strip().casefold()
    return text if _SLUG_RE.fullmatch(text) else ""


def _vndb_names(state: StateStore) -> dict[str, str]:
    return {tag_id: tag.name for tag_id, tag in state.vndb_tags().items()}


@dataclass(frozen=True)
class SiteMap:
    """One site's map file and rules."""

    site: str
    title: str
    path: Path
    # Name of the first column and the word for an ID in messages.
    id_column: str
    id_label: str
    id_hint: str
    normalize: Callable[[str], str]
    # The action for IDs that the map does not list (the `*` row).
    default: str
    names: Callable[[StateStore], Mapping[str, str]]
    # Rows also reach the tags below them in this site's tag tree.
    has_tree: bool = False


SITES: dict[str, SiteMap] = {
    "dlsite": SiteMap(
        site="dlsite",
        title="DLsite",
        path=DATA_DIR / "dlsite_tag_map.tsv",
        id_column="genre_id",
        id_label="genre",
        id_hint="a numeric genre ID",
        normalize=normalize_genre_id,
        default="keep",
        names=lambda state: state.dlsite_genre_names(),
    ),
    "steam": SiteMap(
        site="steam",
        title="Steam",
        path=DATA_DIR / "steam_tag_map.tsv",
        id_column="tag_id",
        id_label="tag",
        id_hint="a numeric Steam tag ID",
        normalize=normalize_numeric_tag_id,
        default="drop",
        names=lambda state: state.steam_tag_names(),
    ),
    "itch": SiteMap(
        site="itch",
        title="itch.io",
        path=DATA_DIR / "itch_tag_map.tsv",
        id_column="tag_slug",
        id_label="tag",
        id_hint="an itch.io tag slug such as visual-novel",
        normalize=normalize_tag_slug,
        default="drop",
        # itch.io tags are slugs; the map's note column names them.
        names=lambda _state: {},
    ),
    "vndb": SiteMap(
        site="vndb",
        title="VNDB",
        path=DATA_DIR / "vndb_tag_map.tsv",
        id_column="tag_id",
        id_label="tag",
        id_hint="a VNDB tag ID such as g133",
        normalize=normalize_vndb_tag_id,
        default="drop",
        names=_vndb_names,
        has_tree=True,
    ),
}
MAP_PATH = SITES["dlsite"].path
MAP_PATHS: dict[str, Path] = {name: site.path for name, site in SITES.items()}


@dataclass(frozen=True)
class TagMapEntry:
    line: int
    tag_id: str
    action: str
    target: str
    note: str


@dataclass(frozen=True)
class TagMapResult:
    rows: int = 0
    changed: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    # One line for each site whose map file could not be read.
    file_problem: str = ""
    # Problems with the VNDB tag tree (missing, or kept after a failed download).
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Reached:
    """The map rows that apply to one tag of the tree."""

    entries: tuple[TagMapEntry, ...]
    # The mapped tags above whose rows apply; empty for the tag's own rows.
    sources: tuple[str, ...] = ()


def read_tag_map(
    path: str | Path, site: str | SiteMap
) -> tuple[list[TagMapEntry], list[str]]:
    """Return valid rows and diagnostics for dropped rows."""
    rules = SITES[site] if isinstance(site, str) else site
    header_text = f"{rules.id_column}\taction\ttarget\tnote"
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
    if header is None or header[1].rstrip() != header_text:
        raise ValueError(
            f"expected the {rules.id_column}, action, target and note TSV header"
        )
    for number, line in lines:
        columns = [part.strip() for part in line.split("\t", 3)]
        if len(columns) < 2:
            dropped.append(
                f"Line {number}: expected at least a {rules.id_label} ID and an action."
            )
            continue
        # Editors often trim the trailing tabs of an empty target and note.
        columns += [""] * (4 - len(columns))
        raw_id, action, target, note = columns
        tag_id = rules.normalize(raw_id)
        label = f"Line {number} ({rules.id_label} {raw_id or 'missing'})"
        if not tag_id:
            dropped.append(f"{label}: expected {rules.id_hint}.")
        elif action not in _ACTIONS:
            dropped.append(f"{label}: unknown action {action!r}.")
        elif action == "hint" and not (
            target.startswith("engine:") and target.removeprefix("engine:").strip()
        ):
            dropped.append(f"{label}: expected an engine:<value> hint.")
        elif tag_id in seen and (seen[tag_id], action) != ("tag", "tag"):
            dropped.append(
                f"{label}: only tag entries can share a {rules.id_label} ID."
            )
        else:
            seen[tag_id] = action
            entries.append(TagMapEntry(number, tag_id, action, target, note))
    return entries, dropped


def expand_tree(
    entries: Sequence[TagMapEntry], tree: Mapping[str, VndbTag]
) -> dict[str, Reached]:
    """The rows that apply to each tag: its own rows, or else the rows of its
    closest mapped tags above it in the tree.

    When mapped tags at the same distance give rows, all their rows apply,
    except that `drop` rows lose against any other action. Every tag in the
    tree is walked, grouping tags too; the caller decides what to publish.
    The walk keeps a seen set, so a loop in the tree cannot hang it."""
    by_id: dict[str, list[TagMapEntry]] = defaultdict(list)
    for entry in entries:
        by_id[entry.tag_id].append(entry)
    reached: dict[str, Reached] = {
        tag_id: Reached(tuple(rows)) for tag_id, rows in by_id.items()
    }
    for tag_id in tree:
        if tag_id in by_id:
            continue
        seen = {tag_id}
        level = [tag_id]
        while level:
            parents = [
                parent
                for child in level
                for parent in (tree[child].parents if child in tree else ())
            ]
            level = list(dict.fromkeys(p for p in parents if p not in seen))
            seen.update(level)
            mapped = [parent for parent in level if parent in by_id]
            if mapped:
                rows = [row for parent in mapped for row in by_id[parent]]
                if any(row.action != "drop" for row in rows):
                    rows = [row for row in rows if row.action != "drop"]
                reached[tag_id] = Reached(tuple(rows), tuple(sorted(mapped)))
                break
    return reached


def split_unpublishable(
    entries: Sequence[TagMapEntry], tree: Mapping[str, VndbTag], site: str = "vndb"
) -> tuple[list[TagMapEntry], list[str]]:
    """Rows on grouping tags (`meta`) are not published; returns the other
    rows and a message for each such row. A tag that VNDB marks as not
    applicable is not a grouping tag: visual novels still have such tags."""
    usable: list[TagMapEntry] = []
    dropped: list[str] = []
    for entry in entries:
        tag = tree.get(entry.tag_id)
        if tag is not None and tag.meta:
            dropped.append(
                f"{site} line {entry.line} (tag {entry.tag_id}): "
                + f"{tag.name!r} is a grouping tag; the row is not published."
            )
        else:
            usable.append(entry)
    return usable, dropped


def _site_message(site: str, message: str) -> str:
    """`Line 12 (tag g7): …` becomes `vndb line 12 (tag g7): …`."""
    return f"{site} {message[:1].lower()}{message[1:]}"


def _tree_warnings(state: StateStore, tree: Mapping[str, VndbTag]) -> list[str]:
    record = state.get("vndb", TAGS_DUMP_KEY)
    info = cast(dict[str, object], record) if isinstance(record, dict) else {}
    error = info.get("error")
    checked_at = info.get("checked_at")
    warnings: list[str] = []
    if isinstance(error, str) and error:
        kept = "the tag tree stored before" if tree else "no tag tree"
        warnings.append(
            f"vndb: the VNDB tags dump download on {checked_at} failed ({error}); "
            + f"the map used {kept}."
        )
    if not tree:
        warnings.append(
            "vndb: no VNDB tag tree is stored yet; only the map's own rows were "
            + "published, and grouping tags were not checked."
        )
    return warnings


def _publish_site(
    rules: SiteMap,
    entries: list[TagMapEntry],
    state: StateStore,
    f95_tags: Mapping[str, str],
    changed: list[str],
    dropped: list[str],
    warnings: list[str],
) -> list[tuple[str, str, str, str, str]]:
    site = rules.site
    names = rules.names(state)
    tree: Mapping[str, VndbTag] = state.vndb_tags() if rules.has_tree else {}
    if rules.has_tree:
        warnings.extend(_tree_warnings(state, tree))
        entries, unpublishable = split_unpublishable(entries, tree, site)
        dropped.extend(unpublishable)

    # Check each row once; `None` as the target means "the reached tag's name".
    checked: dict[TagMapEntry, tuple[str, str | None]] = {}
    for entry in entries:
        name = names.get(entry.tag_id) or entry.note
        action, target = entry.action, entry.target
        resolved: str | None = target
        if action == "tag":
            canonical = f95_tags.get(target.casefold())
            if canonical is None:
                changed.append(
                    f"{site} line {entry.line} ({rules.id_label} {entry.tag_id}): "
                    + f"unknown F95 tag {target!r}, kept as {name!r}."
                )
                action, resolved = "keep", None
            else:
                resolved = canonical
        elif action == "keep":
            resolved = target or None
        elif action == "drop":
            resolved = ""
        checked[entry] = (action, resolved)

    reached = (
        expand_tree(entries, tree)
        if tree
        else {entry.tag_id: Reached((entry,)) for entry in entries}
    )
    rows: dict[tuple[str, str, str, str, str], None] = {}
    for tag_id, found in reached.items():
        own_note = found.entries[0].note if not found.sources else ""
        name = names.get(tag_id) or own_note
        for entry in found.entries:
            action, target = checked[entry]
            row = (site, tag_id, name, action, name if target is None else target)
            rows[row] = None
    rows[(site, DEFAULT_ID, "", rules.default, "")] = None
    return list(rows)


def publish_tag_map(
    catalog: CatalogStore,
    state: StateStore,
    paths: Mapping[str, str | Path] | None = None,
) -> TagMapResult:
    """Replace the snapshot's map with every site's checked rows and its `*`
    row, and report changed or rejected rows. `paths` replaces map files by
    site. A site whose file cannot be read publishes only its `*` row."""
    f95_tags = catalog.f95_tag_names()
    changed: list[str] = []
    dropped: list[str] = []
    warnings: list[str] = []
    problems: list[str] = []
    rows: list[tuple[str, str, str, str, str]] = []
    for name, rules in SITES.items():
        path = (paths or {}).get(name, rules.path)
        try:
            entries, site_dropped = read_tag_map(path, rules)
        except (OSError, ValueError) as exc:
            problem = f"Could not read the {rules.title} tag map: {exc}"
            log.warning("%s", problem)
            problems.append(problem)
            entries, site_dropped = [], []
        dropped.extend(_site_message(name, message) for message in site_dropped)
        rows.extend(
            _publish_site(rules, entries, state, f95_tags, changed, dropped, warnings)
        )
    for warning in warnings:
        log.warning("%s", warning)
    return TagMapResult(
        catalog.replace_tag_map(rows),
        changed,
        dropped,
        "\n".join(problems),
        warnings,
    )
