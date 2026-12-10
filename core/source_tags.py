# SPDX-License-Identifier: GPL-3.0-or-later
"""Merge the tags of all sources of a game with the user's own tag changes.

A game's tags are the union of the last tag list of each source (F95, LC,
DLsite and VNDB), minus the tags the user removed, plus the tags the user
added (`multi-source-tags`). Each game keeps the last list of each source:
F95 in `games.f95_tags` (NULL = no list yet), the other sources in
`games.source_tags` (JSON object; a missing key means the source never gave a
list). `games.user_f95_tags` holds the kept user tags: the user-added tags
that a last list of any source has.

- A tag in a last list that the game does not have was removed by the user;
  it stays removed, whatever source lists it.
- A tag of the game that no last list has, or a kept user tag, was added by
  the user; it stays.

Tags compare with `tag_key`: no case, spaces or punctuation, so "big tits"
and "big-tits" are one tag.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple, cast

from core import tag_keys

SITES: tuple[str, ...] = ("f95", "lc", "dlsite", "vndb", "steam", "itch")
# The sources whose last lists live in `games.source_tags`.
OTHER_SITES: tuple[str, ...] = ("lc", "dlsite", "vndb", "steam", "itch")
SOURCE_TAGS_COLUMN = "source_tags"
SETTING = "source_tags_enabled"
MERGED_ONCE_SETTING = "source_tags_merged_once"

TagLists = dict[str, list[str] | None]


def tag_key(tag: object) -> str:
    """The compare key of a tag; text without Latin letters or digits keeps
    its own case-free form, so such a tag is never lost."""
    return tag_keys.tag_key(tag) or " ".join(str(tag or "").casefold().split())


def clean_tags(tags: Iterable[object]) -> list[str]:
    """Strip tags, drop empty ones and keep the first of each key."""
    result: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        value = str(tag or "").strip()
        key = tag_key(value)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def split_tags(value: object) -> list[str] | None:
    """A stored comma list as tags; None stays None ("no list yet")."""
    if value is None:
        return None
    return clean_tags(str(value).split(","))


def join_tags(tags: Iterable[str]) -> str:
    return ", ".join(tags)


def setting_enabled(value: object) -> bool:
    """ "Add tags from LC, DLsite, VNDB, Steam and itch.io" is on unless it was turned off."""
    return str(value or "").strip().lower() not in {"0", "false", "off", "no"}


def parse_source_tags(value: object) -> dict[str, list[str]]:
    """The LC, DLsite and VNDB lists of a stored `source_tags` value.

    A site without a list (never gave one) is not in the result. A value
    that is not a JSON object gives no lists.
    """
    decoded: object = value
    if isinstance(value, str):
        try:
            decoded = cast(object, json.loads(value))
        except ValueError:
            return {}
    if not isinstance(decoded, dict):
        return {}
    raw = cast(dict[object, object], decoded)
    lists: dict[str, list[str]] = {}
    for site in OTHER_SITES:
        items = raw.get(site)
        if isinstance(items, list):
            lists[site] = clean_tags(
                item for item in cast(list[object], items) if isinstance(item, str)
            )
    return lists


def encode_source_tags(lists: Mapping[str, Sequence[str] | None]) -> str | None:
    """The `source_tags` value of the LC, DLsite and VNDB lists; None without any."""
    value = {
        site: clean_tags(items)
        for site in OTHER_SITES
        if (items := lists.get(site)) is not None
    }
    return json.dumps(value, ensure_ascii=False) if value else None


def normalize_source_tags(value: object) -> str | None:
    """A clean `source_tags` value for storage (NULL stays NULL)."""
    if value is None:
        return None
    return encode_source_tags(dict(parse_source_tags(value)))


def only_other_source_tags(
    tags: object, others: Mapping[str, Sequence[str] | None]
) -> bool:
    """True when every tag in the stored comma list ``tags`` is in a last
    list of LC, DLsite or VNDB, so the game has no tags of its own."""
    other_keys = {tag_key(tag) for items in others.values() for tag in items or []}
    return all(tag_key(tag) in other_keys for tag in split_tags(tags) or [])


def last_lists(f95_tags: object, source_tags: object) -> TagLists:
    """The last list of each source from the two stored columns."""
    others = parse_source_tags(source_tags)
    lists: TagLists = {"f95": split_tags(f95_tags)}
    for site in OTHER_SITES:
        lists[site] = others.get(site)
    return lists


class MergeResult(NamedTuple):
    tags: list[str]
    last: TagLists
    kept: list[str]


def merge_source_tags(
    current: Sequence[str],
    last: Mapping[str, Sequence[str] | None],
    new: Mapping[str, Sequence[str]],
    user_edited: bool,
    kept: Sequence[str] = (),
) -> MergeResult:
    """Return the game's new tags, last list of each source and kept user tags.

    ``new`` holds only the sources that gave a list now. A source that gave
    no list counts with its last list. An empty F95 list changes nothing.
    The tags of each source come in the order F95, LC, DLsite, VNDB, each in
    its own order, without the tags the user removed; then the user-added
    tags in their current order.

    With no last F95 list:
    - tags the user never edited count as the F95 list, except the tags that
      another source's last list has;
    - on edited tags, a source that gives its first list only records it.
    """
    current_tags = clean_tags(current)
    kept_tags = clean_tags(kept)
    stored: TagLists = {}
    for site in SITES:
        items = last.get(site)
        stored[site] = None if items is None else clean_tags(items)
    answers = {site: clean_tags(new[site]) for site in SITES if site in new}
    if "f95" in answers and not answers["f95"]:
        del answers["f95"]
    if not answers:
        return MergeResult(current_tags, stored, kept_tags)

    after: TagLists = {**stored, **answers}
    base: TagLists = dict(stored)
    virtual_f95 = False
    kept_keys: set[str] = {tag_key(tag) for tag in kept_tags}
    if stored["f95"] is None:
        if user_edited:
            first = [site for site in answers if stored[site] is None]
            if len(first) == len(answers):
                return MergeResult(current_tags, after, kept_tags)
            # A first list on edited tags adds nothing: its tags that the
            # game does not have count as removed.
            for site in first:
                base[site] = answers[site]
        else:
            other_keys = {
                tag_key(tag) for site in OTHER_SITES for tag in stored[site] or []
            }
            base["f95"] = [
                tag for tag in current_tags if tag_key(tag) not in other_keys
            ]
            virtual_f95 = True
            kept_keys = set[str]()

    union_keys = {tag_key(tag) for site in SITES for tag in base[site] or []}
    current_keys = {tag_key(tag) for tag in current_tags}
    removed = union_keys - current_keys
    added = (current_keys - union_keys) | (kept_keys & current_keys)

    output: TagLists = dict(after)
    if virtual_f95 and "f95" not in answers:
        output["f95"] = base["f95"]
    merged: list[str] = []
    seen: set[str] = set()
    for site in SITES:
        for tag in output[site] or []:
            key = tag_key(tag)
            if key in removed or key in seen:
                continue
            seen.add(key)
            merged.append(tag)
    for tag in current_tags:
        key = tag_key(tag)
        if key in added and key not in seen:
            seen.add(key)
            merged.append(tag)
    listed = {tag_key(tag) for site in SITES for tag in after[site] or []}
    new_kept = [
        tag for tag in current_tags if tag_key(tag) in added and tag_key(tag) in listed
    ]
    return MergeResult(merged, after, new_kept)
