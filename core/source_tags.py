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
and "big-tits" are one tag. Letters of every script count, so "любимое 2" and
"другое 2" are two.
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
    """The compare key of a tag. The user's own tags can be in any script, so
    this is `color_key`, not `tag_keys.tag_key`, which keeps Latin letters and
    digits only. "" only for a blank tag."""
    return tag_keys.color_key(tag)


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


# ---------------------------------------------------------------------------
# Contributor policy and explicit personal edits (customize-game-artwork-and-tags)
# ---------------------------------------------------------------------------
#
# Two portable game columns, both JSON; blank means "never written":
#
# - `tag_policy`: which sources contribute tags and which tags are excluded.
#   `{"mode": "all" | "preferred" | "selected", "sources": [site, ...],
#   "exclude": [tag, ...]}`. `{}` is an explicit return to the default (all
#   enabled sources, no exclusions), so an older file that lacks the key never
#   resets a policy.
# - `tag_edits`: the user's own changes, kept apart from the last lists, so
#   that a policy or switch change never looks like a removal.
#   `{"removed": [tag, ...], "added": [tag, ...], "visible": [tag, ...]}`.
#   `visible` is the tag list the last reconcile wrote: a later difference
#   between it and `tags` comes from a writer that did not record its edits
#   (an older wLib on a synced device, a fill), and the next reconcile reads it.
#
# A game whose `tag_edits` was never written infers its edits the old way
# (`merge_source_tags`) from its tags and the last list of every source.

TAG_POLICY_COLUMN = "tag_policy"
TAG_EDITS_COLUMN = "tag_edits"
TAG_POLICY_MODES: tuple[str, ...] = ("all", "preferred", "selected")
# A long removal list is pruned from its oldest entries.
MAX_TAG_EDITS = 500


class TagPolicy(NamedTuple):
    """Which sources contribute tags, and the tags no source may add."""

    mode: str = "all"
    # `preferred`: the order to try; `selected`: the contributing sources.
    sources: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    @property
    def is_default(self) -> bool:
        return self.mode == "all" and not self.exclude


DEFAULT_TAG_POLICY = TagPolicy()


class TagEdits(NamedTuple):
    """The user's explicit tag changes of one game."""

    removed: tuple[str, ...] = ()
    added: tuple[str, ...] = ()
    # None: never reconciled with this model (a legacy row).
    visible: tuple[str, ...] | None = None


def _decode_json(value: object) -> object:
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            return cast(object, json.loads(value))
        except ValueError:
            return None
    return value


def _string_items(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in cast(list[object], value) if isinstance(item, str)]


def _clean_sites(value: object) -> tuple[str, ...]:
    sites: list[str] = []
    for item in _string_items(value):
        site = item.strip().lower()
        if site in SITES and site not in sites:
            sites.append(site)
    return tuple(sites)


def tag_policy_written(value: object) -> bool:
    """Whether a stored policy value was ever written (`{}` included)."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, Mapping)


def normalize_tag_policy(value: object) -> TagPolicy:
    """The policy of a stored or imported value; unusable parts are dropped."""
    decoded = _decode_json(value)
    if not isinstance(decoded, Mapping):
        return DEFAULT_TAG_POLICY
    raw = cast(Mapping[object, object], decoded)
    mode = raw.get("mode")
    mode_text = mode.strip().lower() if isinstance(mode, str) else ""
    if mode_text not in TAG_POLICY_MODES:
        mode_text = "all"
    sources = _clean_sites(raw.get("sources")) if mode_text != "all" else ()
    exclude = tuple(clean_tags(_string_items(raw.get("exclude")))[:MAX_TAG_EDITS])
    return TagPolicy(mode_text, sources, exclude)


def tag_policy_payload(policy: TagPolicy) -> dict[str, object]:
    return {
        "mode": policy.mode,
        "sources": list(policy.sources),
        "exclude": list(policy.exclude),
    }


def encode_tag_policy(policy: TagPolicy) -> str:
    """The stored form; `{}` for the default (an explicit reset)."""
    if policy.is_default:
        return "{}"
    value: dict[str, object] = {"mode": policy.mode}
    if policy.mode != "all":
        value["sources"] = list(policy.sources)
    if policy.exclude:
        value["exclude"] = list(policy.exclude)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def tag_edits_written(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, Mapping)


def normalize_tag_edits(value: object) -> TagEdits:
    decoded = _decode_json(value)
    if not isinstance(decoded, Mapping):
        return TagEdits()
    raw = cast(Mapping[object, object], decoded)
    visible_raw = raw.get("visible")
    visible = (
        tuple(clean_tags(_string_items(cast(list[object], visible_raw))))
        if isinstance(visible_raw, list)
        else None
    )
    return TagEdits(
        tuple(clean_tags(_string_items(raw.get("removed")))[-MAX_TAG_EDITS:]),
        tuple(clean_tags(_string_items(raw.get("added")))[-MAX_TAG_EDITS:]),
        visible,
    )


def tag_edits_payload(edits: TagEdits) -> dict[str, object]:
    value: dict[str, object] = {
        "removed": list(edits.removed),
        "added": list(edits.added),
    }
    if edits.visible is not None:
        value["visible"] = list(edits.visible)
    return value


def encode_tag_edits(edits: TagEdits) -> str:
    value: dict[str, object] = {
        "removed": list(edits.removed[-MAX_TAG_EDITS:]),
        "added": list(edits.added[-MAX_TAG_EDITS:]),
    }
    if edits.visible is not None:
        value["visible"] = list(edits.visible)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def contributors(
    policy: TagPolicy,
    lists: Mapping[str, Sequence[str] | None],
    others_enabled: bool,
) -> list[str]:
    """The sources whose last lists make the automatic tags, in `SITES` order.

    The global switch is a gate: with it off only F95 can contribute,
    whatever the policy. `preferred` takes the first source in its order (the
    user's sources, then the others built-in) that has a non-empty list.
    """
    gated = [site for site in SITES if site == "f95" or others_enabled]
    if policy.mode == "selected":
        return [site for site in gated if site in policy.sources]
    if policy.mode == "preferred":
        order = [
            *(site for site in policy.sources if site in gated),
            *(site for site in gated if site not in policy.sources),
        ]
        none: list[str] = []
        return next(([site] for site in order if lists.get(site)), none)
    return gated


def tag_origins(
    tags: Sequence[str],
    lists: Mapping[str, Sequence[str] | None],
    contributing: Sequence[str],
) -> dict[str, list[str]]:
    """`{tag key: [site, ...]}`: the contributing sources that list each tag."""
    wanted = {tag_key(tag) for tag in tags}
    origins: dict[str, list[str]] = {}
    for site in SITES:
        if site not in contributing:
            continue
        for tag in lists.get(site) or []:
            key = tag_key(tag)
            if key in wanted and site not in origins.setdefault(key, []):
                origins[key].append(site)
    return origins


class ReconcileResult(NamedTuple):
    tags: list[str]
    last: TagLists
    kept: list[str]
    edits: TagEdits


def _keyed(tags: Iterable[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for tag in tags:
        key = tag_key(tag)
        if key and key not in result:
            result[key] = tag
    return result


def record_user_edit(
    previous: Sequence[str],
    edited: Sequence[str],
    edits: TagEdits,
    automatic: Iterable[str],
) -> TagEdits:
    """The edits after the user changed the tags from `previous` to `edited`.

    A removed tag that a contributing source lists (`automatic`) becomes a
    personal removal; a removed personal addition just stops being one. An
    added tag is no longer removed; when no contributing source gives it, or
    the policy excludes it, it becomes a personal addition.
    """
    removed = _keyed(edits.removed)
    added = _keyed(edits.added)
    auto_keys = {tag_key(tag) for tag in automatic}
    before = _keyed(previous)
    after = _keyed(edited)
    for key, tag in before.items():
        if key in after:
            continue
        _ = added.pop(key, None)
        if key in auto_keys:
            removed[key] = tag
    for key, tag in after.items():
        if key in before:
            continue
        _ = removed.pop(key, None)
        if key not in auto_keys:
            added[key] = tag
    return TagEdits(
        tuple(removed.values()), tuple(added.values()), tuple(clean_tags(edited))
    )


def automatic_tags(
    lists: Mapping[str, Sequence[str] | None],
    policy: TagPolicy,
    others_enabled: bool,
) -> list[str]:
    """The tags the contributing sources give now, before personal edits."""
    contributing = contributors(policy, lists, others_enabled)
    excluded = {tag_key(tag) for tag in policy.exclude}
    result: list[str] = []
    seen: set[str] = set()
    for site in SITES:
        if site not in contributing:
            continue
        for tag in lists.get(site) or []:
            key = tag_key(tag)
            if not key or key in excluded or key in seen:
                continue
            seen.add(key)
            result.append(tag)
    return result


def reconcile_tags(
    current: Sequence[str],
    last: Mapping[str, Sequence[str] | None],
    new: Mapping[str, Sequence[str]],
    *,
    user_edited: bool,
    kept: Sequence[str] = (),
    policy: TagPolicy = DEFAULT_TAG_POLICY,
    edits: TagEdits | None = None,
    others_enabled: bool = True,
) -> ReconcileResult:
    """The game's tags under its contributor policy and its personal edits.

    ``new`` holds the sources that gave a list now (an empty F95 list changes
    nothing). The tags are the lists of the contributing sources in source
    order, minus excluded and personally removed tags, then the personal
    additions in their current order. A source left out by the policy or the
    switch keeps its last list, so its tags come back when it contributes
    again, unless the user removed them.

    With no answer and the same set of tags, the current order is kept.
    """
    current_tags = clean_tags(current)
    stored: TagLists = {}
    for site in SITES:
        items = last.get(site)
        stored[site] = None if items is None else clean_tags(items)
    answers = {site: clean_tags(new[site]) for site in SITES if site in new}
    if "f95" in answers and not answers["f95"]:
        del answers["f95"]
    after: TagLists = {**stored, **answers}
    edits = edits or TagEdits()
    current_keys = {tag_key(tag) for tag in current_tags}
    # The lists the automatic tags come from (`after`, plus a legacy row's
    # implied F95 list).
    effective: TagLists = dict(after)
    virtual_f95: list[str] | None = None

    if edits.visible is None:
        # A legacy row: infer the edits the way `merge_source_tags` does.
        base: TagLists = dict(stored)
        kept_keys = {tag_key(tag) for tag in clean_tags(kept)}
        if stored["f95"] is None:
            if user_edited:
                for site in answers:
                    if stored[site] is None:
                        base[site] = answers[site]
            else:
                other_keys = {
                    tag_key(tag) for site in OTHER_SITES for tag in stored[site] or []
                }
                base["f95"] = [
                    tag for tag in current_tags if tag_key(tag) not in other_keys
                ]
                if "f95" not in answers:
                    # Unedited tags count as the F95 list; it is stored once
                    # a source gives a list or the tags change.
                    effective["f95"] = virtual_f95 = base["f95"]
                kept_keys = set[str]()
        union = _keyed(tag for site in SITES for tag in base[site] or [])
        removed = {key: tag for key, tag in union.items() if key not in current_keys}
        added = {
            tag_key(tag): tag
            for tag in current_tags
            if tag_key(tag) not in union or tag_key(tag) in kept_keys
        }
    else:
        removed = _keyed(edits.removed)
        added = _keyed(edits.added)
        listed = {
            tag_key(tag)
            for lists in (stored, after)
            for site in SITES
            for tag in lists[site] or []
        }
        previous = _keyed(edits.visible)
        # Changes a writer made without recording them: a tag a source lists
        # is a source tag; another tag is the user's.
        for key, tag in previous.items():
            if key in current_keys:
                continue
            _ = added.pop(key, None)
            if key in listed:
                removed[key] = tag
        for tag in current_tags:
            key = tag_key(tag)
            if key in previous:
                continue
            _ = removed.pop(key, None)
            if key not in listed:
                added[key] = tag
        if stored["f95"] is None and user_edited:
            # A first list on edited tags with no F95 list adds nothing.
            for site in answers:
                if stored[site] is None:
                    for tag in answers[site]:
                        key = tag_key(tag)
                        if key not in current_keys and key not in added:
                            _ = removed.setdefault(key, tag)

    merged: list[str] = []
    seen: set[str] = set()
    for tag in automatic_tags(effective, policy, others_enabled):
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
    for key, tag in added.items():
        if key not in seen:
            seen.add(key)
            merged.append(tag)
    if virtual_f95 is not None and (answers or seen != current_keys):
        after["f95"] = virtual_f95
    if not answers and seen == current_keys:
        merged = current_tags

    listed_after = {tag_key(tag) for site in SITES for tag in after[site] or []}
    new_kept = [
        tag for tag in merged if tag_key(tag) in added and tag_key(tag) in listed_after
    ]
    new_edits = TagEdits(tuple(removed.values()), tuple(added.values()), tuple(merged))
    # An old backup can omit both the F95 list and the kept-tag field.
    # A background pass with no new lists must leave the local marker
    # alone. The first actual list still follows the legacy edit rules.
    if (
        not answers
        and seen == current_keys
        and stored["f95"] is None
        and edits.visible is None
    ):
        new_kept = clean_tags(kept)
    return ReconcileResult(merged, after, new_kept, new_edits)


def reconcile_row(
    row: Mapping[str, object],
    answers: Mapping[str, Sequence[str]],
    *,
    others_enabled: bool,
    policy: TagPolicy | None = None,
    edits: TagEdits | None = None,
    force_edits: bool = False,
    last: TagLists | None = None,
) -> dict[str, object]:
    """Column updates that reconcile one game row's tags; {} when none change.

    The row needs `tags`, `f95_tags`, `source_tags`, `user_f95_tags`,
    `tags_user_edited`, `tag_policy` and `tag_edits`; ``policy`` and ``edits``
    replace the stored ones. Lock checks are the caller's. A legacy row gets
    its `tag_edits` only when its tags change (or with ``force_edits`` or
    ``edits``), so a pass that changes nothing writes nothing.
    """
    if last is None:
        last = last_lists(row.get("f95_tags"), row.get(SOURCE_TAGS_COLUMN))
    stored_tags = split_tags(row.get("tags")) or []
    stored_kept = split_tags(row.get("user_f95_tags")) or []
    stored_edits = normalize_tag_edits(row.get(TAG_EDITS_COLUMN))
    result = reconcile_tags(
        stored_tags,
        last,
        answers,
        user_edited=bool(row.get("tags_user_edited")),
        kept=stored_kept,
        policy=policy
        if policy is not None
        else normalize_tag_policy(row.get(TAG_POLICY_COLUMN)),
        edits=edits if edits is not None else stored_edits,
        others_enabled=others_enabled,
    )
    updates: dict[str, object] = {}
    tags_changed = join_tags(result.tags) != join_tags(stored_tags)
    if tags_changed:
        updates["tags"] = join_tags(result.tags)
    f95_after = result.last["f95"]
    f95_stored = last["f95"]
    if (f95_after is None) != (f95_stored is None) or (
        f95_after is not None and join_tags(f95_after) != join_tags(f95_stored or [])
    ):
        updates["f95_tags"] = None if f95_after is None else join_tags(f95_after)
    lists = encode_source_tags({site: result.last[site] for site in OTHER_SITES})
    if lists != normalize_source_tags(row.get(SOURCE_TAGS_COLUMN)):
        updates[SOURCE_TAGS_COLUMN] = lists
    if join_tags(result.kept) != join_tags(stored_kept):
        updates["user_f95_tags"] = join_tags(result.kept)
    written = tag_edits_written(row.get(TAG_EDITS_COLUMN))
    if (
        written or tags_changed or force_edits or edits is not None
    ) and encode_tag_edits(result.edits) != (
        encode_tag_edits(stored_edits) if written else ""
    ):
        updates[TAG_EDITS_COLUMN] = encode_tag_edits(result.edits)
    return updates


def explicit_edits(
    row: Mapping[str, object], *, others_enabled: bool
) -> tuple[TagEdits, TagLists]:
    """The game's edits as explicit lists, and the lists its tags come from.

    A legacy row's edits are inferred as a merge would infer them; a tag that
    no source lists becomes a personal addition, so that the edits stand on
    their own once written.
    """
    last = last_lists(row.get("f95_tags"), row.get(SOURCE_TAGS_COLUMN))
    current = split_tags(row.get("tags")) or []
    stored = normalize_tag_edits(row.get(TAG_EDITS_COLUMN))
    result = reconcile_tags(
        current,
        last,
        {},
        user_edited=bool(row.get("tags_user_edited")),
        kept=split_tags(row.get("user_f95_tags")) or [],
        policy=normalize_tag_policy(row.get(TAG_POLICY_COLUMN)),
        edits=stored,
        others_enabled=others_enabled,
    )
    edits = result.edits
    if stored.visible is None:
        listed = {tag_key(tag) for site in SITES for tag in last[site] or []}
        added = _keyed(edits.added)
        for tag in current:
            key = tag_key(tag)
            if key not in listed and key not in added:
                added[key] = tag
        edits = TagEdits(edits.removed, tuple(added.values()), edits.visible)
    return edits, result.last


def user_edit_record(
    row: Mapping[str, object], edited: Sequence[str], *, others_enabled: bool
) -> str:
    """The `tag_edits` value after the user set the game's tags to ``edited``."""
    edits, lists = explicit_edits(row, others_enabled=others_enabled)
    automatic = automatic_tags(
        lists, normalize_tag_policy(row.get(TAG_POLICY_COLUMN)), others_enabled
    )
    previous = split_tags(row.get("tags")) or []
    return encode_tag_edits(
        record_user_edit(previous, clean_tags(edited), edits, automatic)
    )
