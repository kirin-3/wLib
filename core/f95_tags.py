# SPDX-License-Identifier: GPL-3.0-or-later
"""Merge a thread's current F95 tags with the user's own tag changes.

Each game keeps its last F95 tag list (`games.f95_tags`) as a baseline, and
its kept user tags (`games.user_f95_tags`): the user-added tags that a last
list of any source also has. The F95 merge is the F95 case of the merge of
all sources in `core.source_tags`: the other sources (LC, DLsite, VNDB) count
with their last lists, so their tags are source tags, not user-added tags.

Refresh and empty-list fills share the same merge, which preserves baseline
tag removals. A kept user tag counts only while it is also a current tag, so
a stale entry is harmless as long as no other writer adds a tag to `tags` on
the user's behalf.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from core.source_tags import OTHER_SITES, merge_source_tags, split_tags

__all__ = ["fill_empty_f95_tags", "merge_f95_tags", "split_tags"]

OtherLists = Mapping[str, Sequence[str] | None]


def merge_f95_tags(
    current: Sequence[str],
    baseline: Sequence[str] | None,
    f95: Sequence[str],
    user_edited: bool,
    kept: Sequence[str] = (),
    others: OtherLists | None = None,
) -> tuple[list[str], list[str] | None, list[str]]:
    """Return the game's new tags, last F95 tag list and kept user tags.

    The thread's F95 tags come first in the thread's order, minus the ones
    the user removed, then the tags of the other sources (``others``: their
    last lists), then the user-added tags in their current order. The new
    kept user tags are the user-added tags that the thread or another source
    lists. An empty F95 list changes nothing. With no baseline yet, unedited
    tags count as the baseline; edited tags stay as they are and only the
    baseline is recorded, so a tag the user removed never comes back.
    """
    last: dict[str, Sequence[str] | None] = {"f95": baseline}
    for site in OTHER_SITES:
        last[site] = (others or {}).get(site)
    tags, lists, new_kept = merge_source_tags(
        current, last, {"f95": f95}, user_edited, kept
    )
    return tags, lists["f95"], new_kept


def fill_empty_f95_tags(
    current: Sequence[str],
    baseline: Sequence[str] | None,
    f95: Sequence[str],
    kept: Sequence[str] = (),
    others: OtherLists | None = None,
) -> tuple[list[str], list[str], list[str]] | None:
    """Give a game its first thread tags when its recorded list is empty."""
    if baseline is None or baseline:
        return None
    tags, new_baseline, new_kept = merge_f95_tags(
        current, baseline, f95, False, kept, others
    )
    if not new_baseline:
        return None
    return tags, new_baseline, new_kept
