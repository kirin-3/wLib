# SPDX-License-Identifier: GPL-3.0-or-later
"""Preview what a change of global field orders would do (read-only).

`preview_field_orders()` runs the same selection as a resolve pass with the
current and with the proposed orders and reports the fields that would change.
It writes nothing and sends no request: catalog values come from the local
catalog, read in batches per provider. Protected fields (locks, user edits,
copied values, intentional blanks) are counted as kept, never as changes.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field

from core.sources.base import SourceRef, SourceValues
from core.sources.game_sources import sources_for_games_detailed
from core.sources.registry import get_provider
from core.sources.resolve import apply_choice_detailed, decide, values_equal
from core.sources.selection import chosen_values
from core.sources.service import (
    BATCH_SIZE,
    _catalog_available,  # pyright: ignore[reportPrivateUsage]
    _load_games_with_links,  # pyright: ignore[reportPrivateUsage]
    _load_target_ids,  # pyright: ignore[reportPrivateUsage]
    _owned_dlsite_worknos,  # pyright: ignore[reportPrivateUsage]
    effective_source_state,
)

SAMPLE_LIMIT = 20


@dataclass(frozen=True)
class FieldChange:
    """One field of one game that the proposed orders would change."""

    game_id: int
    title: str
    field: str
    before: str
    after: str
    site: str


@dataclass
class OrderPreview:
    """Counts per field, and a few examples, of what the orders would change."""

    checked: int = 0
    changed: dict[str, int] = field(default_factory=lambda: dict[str, int]())
    kept: dict[str, int] = field(default_factory=lambda: dict[str, int]())
    games: set[int] = field(default_factory=lambda: set[int]())
    samples: list[FieldChange] = field(default_factory=lambda: list[FieldChange]())


def _field_choice(chosen: Mapping[str, object], name: str) -> dict[str, object]:
    """The part of a `choose()` result that belongs to one field."""
    if name not in chosen:
        return {}
    keys = (
        ("rating", "rating_count", "rating_updated_at") if name == "rating" else (name,)
    )
    return {key: chosen[key] for key in keys if key in chosen}


def preview_field_orders(
    proposed: Mapping[str, Sequence[str]],
    current: Mapping[str, Sequence[str]],
    fields: Collection[str],
    *,
    game_ids: Sequence[int] | None = None,
    batch_size: int = BATCH_SIZE,
    sample_limit: int = SAMPLE_LIMIT,
) -> OrderPreview:
    """Compare `current` and `proposed` orders for `fields` over the library."""
    preview = OrderPreview()
    target = _load_target_ids(game_ids)
    catalog_on = _catalog_available()
    owned = _owned_dlsite_worknos()
    step = max(1, int(batch_size))
    for offset in range(0, len(target), step):
        games = _load_games_with_links(target[offset : offset + step])
        details = sources_for_games_detailed(games)
        refs_by_site: dict[str, list[SourceRef]] = {}
        for detail in details.values():
            for ref in detail.sources:
                refs_by_site.setdefault(ref.site, []).append(ref)
        catalog: dict[str, dict[str, SourceValues]] = {}
        if catalog_on:
            for site, refs in refs_by_site.items():
                provider = get_provider(site)
                if provider is not None:
                    catalog[site] = provider.catalog_values(refs)
        for game in games:
            gid = int(str(game["id"]))
            preview.checked += 1
            detail = details.get(gid)
            active = detail.sources if detail is not None else []
            if not active:
                continue
            values, evidence = effective_source_state(
                game, active, catalog=catalog, catalog_on=catalog_on, owned=owned
            )
            if not values:
                continue
            before, candidates = decide(
                game, active, values, evidence=evidence, orders=current
            )
            after, _candidates = decide(
                game, active, values, evidence=evidence, orders=proposed
            )
            chosen = chosen_values(after, candidates)
            for name in fields:
                old, new = before.get(name), after.get(name)
                if old is None or new is None or not new.has_candidate:
                    continue
                if old.site == new.site and values_equal(
                    name, old.candidate, new.candidate
                ):
                    continue
                if name != "rating" and values_equal(
                    name, old.candidate, new.candidate
                ):
                    continue
                updates, _accepted = apply_choice_detailed(
                    game, _field_choice(chosen, name)
                )
                if name in updates or (name == "rating" and "rating_count" in updates):
                    preview.changed[name] = preview.changed.get(name, 0) + 1
                    preview.games.add(gid)
                    if len(preview.samples) < sample_limit:
                        preview.samples.append(
                            FieldChange(
                                gid,
                                str(game.get("title") or ""),
                                name,
                                str(game.get(name) or ""),
                                str(updates.get(name, game.get(name)) or ""),
                                new.site,
                            )
                        )
                elif not values_equal(name, game.get(name), new.candidate):
                    preview.kept[name] = preview.kept.get(name, 0) + 1
    return preview
