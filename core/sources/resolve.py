# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure field resolution, baseline application, and thread-page value storage."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from contextlib import closing
from typing import cast
from urllib.parse import urlsplit, urlunsplit

from core import database, f95zone, lewdcorner
from core.f95_rating import parse_f95_rating_text_count, parse_f95_review_count
from core.metadata_locks import effective_locked_fields
from core.metadata_preferences import field_choices, personal_fields, read_field_orders
from core.source_tags import clean_tags
from core.sources.base import (
    RESOLVED_FIELDS,
    SourceRef,
    SourceValues,
    builtin_provider_order,
    format_rating,
)
from core.sources.evidence import observations_from_values
from core.sources.evidence_storage import FieldOrigin
from core.sources.fields import AcquisitionPath
from core.sources.selection import (
    Candidate,
    FieldDecision,
    FieldEvidence,
    SelectionInputs,
    chosen_values,
    select_fields,
)
from core.thread_details import (
    BASELINE_COLUMN,
    LC_FILL_FIELDS,
    THREAD_DETAIL_FIELDS,
    normalize_detail,
)

# A page refresh publishes evidence and then resolves it for Undo. Other
# batches can still read the catalog, but must not apply that evidence first.
# The refresh itself re-enters this lock when it runs its synchronous batch.
resolution_write_lock = threading.RLock()


_RATING_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
# The tag list a source offers (SourceValues["tags"]); not a chosen field.
TAGS_VALUE = "tags"
_ALL_BASELINE_KEYS = (*THREAD_DETAIL_FIELDS, *LC_FILL_FIELDS)
# Fields the user cannot edit in wLib: they always take the chosen source value
# and are never "set by the user", whatever an older wLib stored.
SOURCE_ONLY_FIELDS: frozenset[str] = frozenset({"rating"})
# Columns that a resolve pass can change and an Undo must put back.
UNDO_FIELDS: tuple[str, ...] = (
    *RESOLVED_FIELDS,
    "rating_count",
    "rating_updated_at",
    # The tag merge of LC, DLsite and VNDB (multi-source-tags).
    "tags",
    "source_tags",
    "user_f95_tags",
)


def normalize_cover_url(value: object) -> str:
    """Normalize a cover URL for equality checks without stripping image paths/queries."""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith("//"):
        text = "https:" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return text
    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        return text
    default_port = (scheme == "http" and port == 80) or (
        scheme == "https" and port == 443
    )
    netloc_host = f"[{host}]" if ":" in host else host
    netloc = netloc_host if port is None or default_port else f"{netloc_host}:{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, parts.fragment))


def values_equal(field: str, left: object, right: object) -> bool:
    """Compare two values for one resolved field."""
    if field == "cover_image_path":
        return normalize_cover_url(left) == normalize_cover_url(right)
    return normalize_detail(field, left) == normalize_detail(field, right)


def _rating_1dp(value: object) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    match = _RATING_NUM_RE.search(text)
    if not match:
        return None
    try:
        return round(float(match.group()), 1)
    except ValueError:
        return None


def _decode_baseline(raw: object) -> dict[str, object]:
    if isinstance(raw, dict):
        return {str(k): v for k, v in cast(dict[object, object], raw).items()}
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = cast(object, json.loads(raw))
        except ValueError:
            return {}
        if isinstance(decoded, dict):
            return {str(k): v for k, v in cast(dict[object, object], decoded).items()}
    return {}


def effective_primary(sources: Sequence[SourceRef], chosen_primary: str = "") -> str:
    """Return the active primary source site for a game, or '' with no sources.

    When the user's chosen primary is not currently among `sources`, falls back
    to the first source in default provider order without erasing the choice.
    """
    if not sources:
        return ""
    ordered = sorted(sources, key=lambda ref: builtin_provider_order(ref.site))
    chosen = database.normalize_primary_source(chosen_primary)
    if chosen and any(ref.site == chosen for ref in ordered):
        return chosen
    return ordered[0].site


def candidates_for(
    sources: Sequence[SourceRef],
    values: Mapping[str, SourceValues],
    evidence: Mapping[str, Mapping[str, FieldEvidence]] | None = None,
) -> list[Candidate]:
    """Selector candidates for a game's active sources (one per listing)."""
    found: list[Candidate] = []
    for ref in sources:
        src_vals = values.get(ref.site)
        if not src_vals:
            continue
        found.append(
            Candidate(
                ref.site,
                ref.external_id,
                cast(Mapping[str, object], src_vals),
                (evidence or {}).get(ref.site, {}),
            )
        )
    return found


def explicit_primary(game: Mapping[str, object], primary: str | None = None) -> str:
    """The primary the user saved ('' when none): never a calculated default."""
    return database.normalize_primary_source(
        primary if primary is not None else game.get("primary_source")
    )


def with_cover_asset(
    game: Mapping[str, object],
    sources: Sequence[SourceRef],
    values: Mapping[str, SourceValues],
) -> Mapping[str, SourceValues]:
    """Values where a cover choice with an artwork role
    (`steam:<app>@library_capsule`) gives that asset as the listing's cover.

    The asset comes from the optional gallery package (local data only).
    Without it, the listing gives its own cover."""
    from core.metadata_preferences import choice_role, split_choice

    choice = field_choices(game).get("cover_image_path", "")
    role = choice_role(choice)
    if not role:
        return values
    site, external_id = split_choice(choice)
    if site not in values or not any(
        ref.site == site and ref.external_id == external_id for ref in sources
    ):
        return values
    from core import game_lookup

    refs = game_lookup.store_gallery(site, [external_id], (role,))
    url = next((ref["url"] for items in refs.values() for ref in items), "")
    if not url:
        return values
    return {
        **values,
        site: cast(
            SourceValues, cast(object, {**values[site], "cover_image_path": url})
        ),
    }


def decide(
    game: Mapping[str, object],
    sources: Sequence[SourceRef],
    values: Mapping[str, SourceValues],
    *,
    primary: str | None = None,
    evidence: Mapping[str, Mapping[str, FieldEvidence]] | None = None,
    protected: frozenset[str] | None = None,
    orders: Mapping[str, Sequence[str]] | None = None,
) -> tuple[dict[str, FieldDecision], list[Candidate]]:
    """Run the shared selector for one library game.

    The game's own field choices come from its row; `orders` are the global
    field orders (read from the setting when not given).
    """
    values = with_cover_asset(game, sources, values)
    candidates = candidates_for(sources, values, evidence)
    decisions = select_fields(
        SelectionInputs(
            candidates,
            protected=protected or frozenset(),
            field_choice=field_choices(game),
            explicit_primary=explicit_primary(game, primary),
            field_orders=read_field_orders() if orders is None else orders,
            current=game,
        )
    )
    return decisions, candidates


def choose(
    game: Mapping[str, object],
    sources: Sequence[SourceRef],
    values: Mapping[str, SourceValues],
    primary: str | None = None,
    *,
    orders: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, object]:
    """Field chooser (design D5), through the shared selector.

    Applies rules 2 and 3 of `game-sources`: the game's field choice, the
    explicit primary source, the global field order, then the default order
    (F95, LC, DLsite, VNDB, Ryuugames, ...). Fields where no source has a
    value are omitted. Rating and `rating_count` move together as one field.
    Input order never changes the result.
    """
    if not sources:
        return {}
    decisions, candidates = decide(
        game, sources, values, primary=primary, orders=orders
    )
    return chosen_values(decisions, candidates)


def stored_rating_site(
    game: Mapping[str, object],
    origins: Mapping[str, FieldOrigin],
    off: frozenset[str] | None = None,
) -> str:
    """The provider the game's stored rating came from, or '' when unknown.

    Read from the applied origin only: two listings with the same score are
    never told apart by equal values. The origin counts while the stored
    rating is still the value it applied, its site is on, and its listing is
    still a source of the game (an own identity in use, or a group partner
    the game does not ignore). `off` is the set of sites turned off in
    Settings; a caller that checks many games reads it once and passes it.
    """
    from core.source_choices import sites_off
    from core.sources.identity import game_identities, listing_choices, source_in_use

    rating = game.get("rating")
    origin = origins.get("rating")
    if not rating or origin is None or not origin.site:
        return ""
    if not values_equal("rating", rating, origin.value):
        return ""
    if off is None:
        off = sites_off()
    if origin.site in off:
        return ""
    own = {ref.site: ref for ref in game_identities(game)}
    ref = own.get(origin.site)
    if ref is not None and ref.external_id == origin.external_id:
        if not source_in_use(game, ref, off=off):
            return ""
    else:
        # A followed catalog listing can provide a rating alongside a
        # different own link. Only the exact chosen ID can do so.
        if (
            ref is not None
            and listing_choices(game).get(origin.site) != origin.external_id
        ):
            return ""
        ignored = set(database.normalize_ignored_sources(game.get("ignored_sources")))
        if f"{origin.site}:{origin.external_id}" in ignored:
            return ""
    return origin.site


def apply_choice(
    row: Mapping[str, object],
    chosen: Mapping[str, object],
    *,
    force_fields: frozenset[str] | None = None,
) -> dict[str, object]:
    """Apply `chosen` field values to `row` using the source baseline rules.

    Returns only the column updates to write (including `thread_details_baseline`),
    or `{}` when nothing needs to change.
    """
    updates, _accepted = apply_choice_detailed(row, chosen, force_fields=force_fields)
    return updates


def apply_choice_detailed(
    row: Mapping[str, object],
    chosen: Mapping[str, object],
    *,
    force_fields: frozenset[str] | None = None,
) -> tuple[dict[str, object], frozenset[str]]:
    """`apply_choice()` plus the fields whose chosen value was accepted.

    A field is accepted when its value now follows the chosen source (written,
    or already equal and recorded in the baseline). Locked fields, user edits
    and intentional blanks (a cleared value with a baseline) are never
    accepted, so their baseline and origin stay as they were.
    """
    accepted: set[str] = set()
    forced_set = force_fields or frozenset()
    locked = effective_locked_fields(row)
    # A copied value stays personal even when it equals the source value: it
    # is never applied over, and never adopted as an automatic baseline.
    copied = personal_fields(row)
    baseline = _decode_baseline(row.get(BASELINE_COLUMN))
    new_baseline: dict[str, object] = {
        key: baseline[key] for key in _ALL_BASELINE_KEYS if key in baseline
    }
    updates: dict[str, object] = {}

    for field in RESOLVED_FIELDS:
        if field not in chosen or field in locked:
            continue
        new_raw = chosen.get(field)
        new_text = str(normalize_detail(field, new_raw))
        if not new_text:
            continue

        stored_text = str(normalize_detail(field, row.get(field)))
        raw_base = baseline.get(field) if field in baseline else None
        base_text = (
            str(normalize_detail(field, raw_base)) if raw_base is not None else ""
        )
        has_baseline = bool(base_text)
        forced = field in forced_set

        should_apply = False
        record_only = False

        if forced or field in SOURCE_ONLY_FIELDS:
            should_apply = True
        elif field in copied:
            pass
        elif has_baseline:
            if values_equal(field, stored_text, base_text):
                should_apply = True
        else:
            if not stored_text:
                should_apply = True
            elif values_equal(field, stored_text, new_text):
                record_only = True

        if should_apply or record_only:
            accepted.add(field)
        if should_apply:
            if field == "rating":
                new_count = database.coerce_rating_count(chosen.get("rating_count"))
                new_at = str(chosen.get("rating_updated_at") or "").strip()
                stored_count = database.coerce_rating_count(row.get("rating_count"))
                stored_at = str(row.get("rating_updated_at") or "").strip()
                same_text = stored_text == new_text
                same_count = stored_count == new_count
                if not same_text or not same_count:
                    updates["rating"] = new_text
                    updates["rating_count"] = new_count
                    if new_at or stored_at:
                        updates["rating_updated_at"] = new_at
                elif new_at and not stored_at:
                    updates["rating_updated_at"] = new_at
                new_baseline["rating"] = new_text
            else:
                if not values_equal(field, stored_text, new_text):
                    updates[field] = new_text
                new_baseline[field] = new_text
        elif record_only:
            new_baseline[field] = new_text
            if field == "rating":
                new_count = database.coerce_rating_count(chosen.get("rating_count"))
                new_at = str(chosen.get("rating_updated_at") or "").strip()
                stored_count = database.coerce_rating_count(row.get("rating_count"))
                stored_at = str(row.get("rating_updated_at") or "").strip()
                if new_count is not None and stored_count != new_count:
                    updates["rating_count"] = new_count
                    if new_at:
                        updates["rating_updated_at"] = new_at
                elif new_at and not stored_at:
                    updates["rating_updated_at"] = new_at

    encoded = json.dumps(new_baseline, ensure_ascii=False) if new_baseline else None
    stored_raw_baseline = row.get(BASELINE_COLUMN)
    baseline_changed = encoded is not None and stored_raw_baseline != encoded
    if updates or baseline_changed:
        updates[BASELINE_COLUMN] = encoded
    return updates, frozenset(accepted)


def user_set_fields(
    row: Mapping[str, object], chosen: Mapping[str, object]
) -> dict[str, str]:
    """Map each user-set resolved field whose source value differs to that source value.

    A field copied as a personal value (Copy) is included even when it still
    equals the source value.
    """
    baseline = _decode_baseline(row.get(BASELINE_COLUMN))
    copied = personal_fields(row)
    diffs: dict[str, str] = {}
    for field in RESOLVED_FIELDS:
        if field not in chosen or field in SOURCE_ONLY_FIELDS:
            continue
        source_val = str(normalize_detail(field, chosen.get(field)))
        if not source_val:
            continue
        stored_val = str(normalize_detail(field, row.get(field)))
        if field in copied:
            diffs[field] = source_val
            continue
        if values_equal(field, stored_val, source_val):
            continue
        raw_base = baseline.get(field) if field in baseline else None
        base_val = (
            str(normalize_detail(field, raw_base)) if raw_base is not None else ""
        )
        is_user_set = (
            not values_equal(field, stored_val, base_val)
            if base_val
            else bool(stored_val)
        )
        if is_user_set:
            diffs[field] = source_val
    return diffs


def undo_values(previous: Mapping[str, object]) -> dict[str, object]:
    """The visible field values of a resolve `previous` snapshot, for an Undo.

    Leaves out the baseline and the source choices: after an Undo the old
    value differs from the baseline, so it counts as the user's and stays.
    """
    restored: dict[str, object] = {}
    for key in UNDO_FIELDS:
        if key not in previous:
            continue
        value = previous[key]
        if key == "rating_count":
            restored[key] = database.coerce_rating_count(value)
        elif key == "source_tags":
            # NULL means "no list from any source yet".
            restored[key] = value
        else:
            restored[key] = "" if value is None else value
    return restored


def merge_source_values(
    stored: Mapping[str, object],
    stored_at: str,
    incoming: Mapping[str, object],
    incoming_at: str,
    *,
    replace_on_newer: bool = False,
) -> tuple[SourceValues, str]:
    """Combine stored source values with newly read values, preferring the newer timestamp.

    For F95 and LC, page reads and catalog snapshots both feed one source:
    - When `incoming` is newer or has the same timestamp (`incoming_at >= stored_at`),
      incoming fields win over stored fields, while fields omitted by `incoming`
      (such as catalog `overview` when merging a page read) stay from `stored`.
    - When `incoming` is strictly older (`incoming_at < stored_at`), `stored`
      fields win and `incoming` only fills fields missing from `stored`.
    - When `incoming` wins and has the same 1-decimal rating with no review
      count (`None`), an existing positive review count is kept (matching the
      previous `_fill_ratings_from_catalog` rule).
    """
    clean_stored = _clean_source_values(stored)
    clean_incoming = _clean_source_values(incoming)
    clean_stored_at = str(stored_at or "").strip()
    clean_incoming_at = str(incoming_at or "").strip()

    if not clean_stored:
        return clean_incoming, clean_incoming_at
    if not clean_incoming:
        return clean_stored, clean_stored_at

    cmp = database.compare_iso_moments(clean_incoming_at, clean_stored_at)
    incoming_wins = (
        cmp in (0, 1)
        or (cmp is None and bool(clean_incoming_at) and not clean_stored_at)
        or (cmp is None and not clean_incoming_at and not clean_stored_at)
    )
    if replace_on_newer and incoming_wins:
        return clean_incoming, clean_incoming_at or clean_stored_at

    merged: dict[str, object] = dict(clean_stored)
    if incoming_wins:
        for field in RESOLVED_FIELDS:
            if field not in clean_incoming:
                continue
            if field == "rating" and "rating" in merged:
                stored_1dp = _rating_1dp(merged.get("rating"))
                incoming_1dp = _rating_1dp(clean_incoming.get("rating"))
                stored_count = database.coerce_rating_count(merged.get("rating_count"))
                incoming_count = database.coerce_rating_count(
                    clean_incoming.get("rating_count")
                )
                if (
                    stored_1dp is not None
                    and incoming_1dp is not None
                    and stored_1dp == incoming_1dp
                    and incoming_count is None
                    and stored_count is not None
                ):
                    continue
                merged["rating"] = clean_incoming.get("rating", "")
                merged["rating_count"] = incoming_count
            else:
                merged[field] = clean_incoming.get(field, "")
        if TAGS_VALUE in clean_incoming:
            merged[TAGS_VALUE] = clean_incoming.get(TAGS_VALUE)
        return cast(
            SourceValues, cast(object, merged)
        ), clean_incoming_at or clean_stored_at

    # Stored values are newer (or equal): only fill fields absent from stored.
    for field in RESOLVED_FIELDS:
        if field not in merged and field in clean_incoming:
            merged[field] = clean_incoming.get(field, "")
            if field == "rating":
                merged["rating_count"] = database.coerce_rating_count(
                    clean_incoming.get("rating_count")
                )
    if TAGS_VALUE not in merged and TAGS_VALUE in clean_incoming:
        merged[TAGS_VALUE] = clean_incoming.get(TAGS_VALUE)
    return cast(SourceValues, cast(object, merged)), clean_stored_at


def _clean_tag_list(raw: object) -> list[str] | None:
    """A source's tag list, or None when the value is not a list."""
    if not isinstance(raw, list):
        return None
    return clean_tags(item for item in cast(list[object], raw) if isinstance(item, str))


def _clean_source_values(raw: Mapping[str, object]) -> SourceValues:
    cleaned: dict[str, object] = {}
    for field in RESOLVED_FIELDS:
        val = raw.get(field)
        text = str(val or "").strip() if isinstance(val, str) else ""
        if not text:
            continue
        cleaned[field] = text
        if field == "rating":
            cleaned["rating_count"] = database.coerce_rating_count(
                raw.get("rating_count")
            )
    tags = _clean_tag_list(raw.get(TAGS_VALUE))
    if tags is not None:
        cleaned[TAGS_VALUE] = tags
    return cast(SourceValues, cast(object, cleaned))


def extract_f95_page_values(metadata: Mapping[str, object]) -> SourceValues:
    """Extract `SourceValues` from an F95 thread page read (scraper or extension)."""
    values: SourceValues = {}
    raw_title = str(metadata.get("title") or "").strip()
    if raw_title:
        title, _ver, heading_dev = f95zone.split_thread_title(raw_title)
        if title:
            values["title"] = title
        dev = str(metadata.get("developer") or "").strip() or heading_dev
        if dev:
            values["developer"] = dev
    else:
        dev = str(metadata.get("developer") or "").strip()
        if dev:
            values["developer"] = dev

    cover = str(metadata.get("cover_image") or metadata.get("coverImage") or "").strip()
    if cover:
        values["cover_image_path"] = cover

    engine = str(metadata.get("engine") or "").strip()
    if (
        engine
        and f95zone.normalize_prefix_label(engine) not in f95zone.NON_ENGINE_PREFIXES
    ):
        values["engine"] = engine

    raw_rating = metadata.get("rating")
    if (
        not isinstance(raw_rating, bool)
        and isinstance(raw_rating, int | float)
        and 0 < raw_rating <= 5
    ):
        count_text = str(metadata.get("rating_count") or "").strip()
        parsed_count = parse_f95_review_count(count_text)
        rating_count = (
            parsed_count if parsed_count is not None and parsed_count > 0 else None
        )
        values["rating"] = (
            f"{raw_rating:.1f}/5 ({count_text})"
            if rating_count is not None and count_text
            else format_rating(float(raw_rating), rating_count)
        )
        values["rating_count"] = rating_count
    elif isinstance(raw_rating, str) and raw_rating.strip():
        rating_str = raw_rating.strip()
        parsed_1dp = _rating_1dp(rating_str)
        if parsed_1dp is not None and 0 < parsed_1dp <= 5:
            values["rating"] = rating_str
            values["rating_count"] = database.coerce_rating_count(
                metadata.get("rating_count")
            ) or parse_f95_rating_text_count(rating_str)

    overview = str(metadata.get("overview") or "").strip()
    if overview:
        values["overview"] = overview
    original_title = str(metadata.get("original_title") or "").strip()
    if original_title:
        values["original_title"] = original_title
    language = str(metadata.get("language") or "").strip()
    if language:
        values["language"] = language
    return values


def extract_lc_page_values(metadata: Mapping[str, object]) -> SourceValues:
    """Extract `SourceValues` from a LewdCorner thread page read or extension payload."""
    values: SourceValues = {}
    raw_title = str(metadata.get("title") or "").strip()
    if raw_title:
        title, heading_dev = lewdcorner.split_title(raw_title)
        values["title"] = title or raw_title
        dev = str(metadata.get("developer") or "").strip() or (heading_dev or "")
        if dev:
            values["developer"] = dev
    else:
        dev = str(metadata.get("developer") or "").strip()
        if dev:
            values["developer"] = dev

    cover = str(metadata.get("cover_image") or metadata.get("coverImage") or "").strip()
    if cover:
        values["cover_image_path"] = cover

    engine = str(metadata.get("engine") or "").strip()
    if engine:
        values["engine"] = (
            "Others" if engine == "Other" else engine
        )  # i18n-ignore: saved name of an engine

    raw_rating = metadata.get("rating")
    if (
        not isinstance(raw_rating, bool)
        and isinstance(raw_rating, int | float)
        and 0 < raw_rating <= 5
    ):
        values["rating"] = format_rating(float(raw_rating), None)
        values["rating_count"] = None
    elif isinstance(raw_rating, str) and raw_rating.strip():
        parsed_1dp = _rating_1dp(raw_rating)
        if parsed_1dp is not None and 0 < parsed_1dp <= 5:
            values["rating"] = raw_rating.strip()
            values["rating_count"] = None

    overview = str(metadata.get("overview") or "").strip()
    if overview:
        values["overview"] = overview
    language = str(metadata.get("language") or "").strip()
    if language:
        values["language"] = language
    raw_tags = metadata.get("tags")
    if isinstance(raw_tags, str):
        raw_tags = raw_tags.split(",")
    if isinstance(raw_tags, list):
        from core.game_lookup import lc_tag_names

        tags = lc_tag_names(cast(list[object], raw_tags))
        if tags:
            values["tags"] = tags
    return values


def _record_read_evidence(
    game_id: int,
    site: str,
    external_id: str,
    values: Mapping[str, object],
    path: AcquisitionPath,
    read_at: str,
    connection: sqlite3.Connection,
) -> None:
    """Keep a direct read as per-field evidence (missing fields erase nothing)."""
    _ = database.record_field_evidence(
        game_id,
        observations_from_values(site, external_id, values, path, observed_at=read_at),
        connection=connection,
    )


def _listing_unavailable(site: str, external_id: str) -> bool:
    """A late response for a site turned off since the request gives nothing."""
    from core import game_lookup
    from core.source_choices import sites_off

    return site in sites_off() or bool(
        game_lookup.unavailable_metadata_sources([(site, external_id)])
    )


def store_page_values_for_game(
    game_id: int,
    site: str,
    external_id: str,
    values: Mapping[str, object],
    *,
    read_at: str = "",
    path: AcquisitionPath = AcquisitionPath.PAGE,
) -> bool:
    """Merge direct read values into `game_source_state` for one game.

    `path` says how they were read: a thread page, the browser extension or a
    live API read. Each field is also kept as evidence with the read time.
    Nothing is stored when the site is turned off by the time the answer
    arrives.
    """
    clean = _clean_source_values(values)
    if not clean or not external_id:
        return False
    timestamp = read_at.strip() or database.utc_now_iso()
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        if _listing_unavailable(site, external_id):
            return False
        existing = (
            database.get_game_source_states([game_id], connection=conn)
            .get(game_id, {})
            .get(site)
        )
        if existing is not None and existing.get("external_id") == external_id:
            merged, merged_at = merge_source_values(
                cast(Mapping[str, object], existing.get("field_values") or {}),
                str(existing.get("values_at") or ""),
                clean,
                timestamp,
            )
            origin = str(existing.get("origin") or "own")
        else:
            merged, merged_at = clean, timestamp
            origin = "own"
        database.upsert_game_source_state(
            game_id,
            site,
            external_id,
            origin,
            field_values=merged,
            values_at=merged_at,
            connection=conn,
        )
        _record_read_evidence(game_id, site, external_id, clean, path, timestamp, conn)
    return True


def _page_external_id(site: str, url: str) -> str:
    if site == "f95":
        normalized = f95zone.normalize_thread_url(url)
        if not normalized.startswith("https://f95zone.to/threads/"):
            return ""
        return f95zone.extract_thread_id(normalized)
    if site == "lc":
        return lewdcorner.extract_thread_id(url)
    return ""


def store_page_values_for_url(
    site: str,
    url: str,
    values: Mapping[str, object],
    *,
    read_at: str = "",
    path: AcquisitionPath = AcquisitionPath.PAGE,
) -> list[int]:
    """Merge live page-read values into `game_source_state` for games matching `url`.

    Also keeps each field as evidence; nothing is stored for a site turned off.
    """
    clean = _clean_source_values(values)
    column = "f95_url" if site == "f95" else "lc_url" if site == "lc" else ""
    if not clean or not column:
        return []
    external_id = _page_external_id(site, url)
    if not external_id:
        return []
    timestamp = read_at.strip() or database.utc_now_iso()
    updated_ids: list[int] = []
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        if _listing_unavailable(site, external_id):
            return []
        rows = cast(
            list[tuple[int, str]],
            conn.execute(
                f"SELECT id, {column} FROM games WHERE {column} IS NOT NULL AND {column} != ''"
            ).fetchall(),
        )
        matched_ids = [
            gid
            for gid, stored_url in rows
            if _page_external_id(site, stored_url) == external_id
        ]
        if not matched_ids:
            return []
        states = database.get_game_source_states(matched_ids, connection=conn)
        for gid in matched_ids:
            existing = states.get(gid, {}).get(site)
            if existing is not None and existing.get("external_id") == external_id:
                merged, merged_at = merge_source_values(
                    cast(Mapping[str, object], existing.get("field_values") or {}),
                    str(existing.get("values_at") or ""),
                    clean,
                    timestamp,
                )
                origin = str(existing.get("origin") or "own")
            else:
                merged, merged_at = clean, timestamp
                origin = "own"
            database.upsert_game_source_state(
                gid,
                site,
                external_id,
                origin,
                field_values=merged,
                values_at=merged_at,
                connection=conn,
            )
            _record_read_evidence(gid, site, external_id, clean, path, timestamp, conn)
            updated_ids.append(gid)
    return updated_ids
