# SPDX-License-Identifier: GPL-3.0-or-later
"""The effective tracked version and status of a game (configure-independent-game-tracking).

`derive_tracking()` reads what each source reported (the device-local
`game_source_state` rows, else the legacy per-site columns) and the game's
version and status policies, and returns the result current wLib uses for
the library, Updates, skips, notifications and downloads.

It never writes. The legacy columns (`latest_version`, `latest_site`, the
thread flags) keep the automatic projection of `core.sources.state` for older
wLib, backups and sync. Under automatic policies the effective result is
exactly those columns; an explicit policy only changes what current wLib
shows and acts on. A policy change therefore sends no request and is no
release: it recomputes from stored evidence.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import cast

from core import database
from core.source_choices import normalize_ignored_sources, sites_off
from core.sources.base import THREAD_COLUMNS
from core.sources.identity import sources_in_use
from core.sources.legacy_state import (
    StateRow,
    coerce_dev_status,
    status_from_flags,
    text,
    thread_id,
)
from core.tracking_policy import (
    AUTOMATIC,
    TRACKING_POLICY_COLUMN,
    TRACKING_POLICY_SETTING,
    TRACKING_ROLES,
    RolePolicy,
    TrackingPolicy,
    effective_role_policy,
    normalize_tracking_policy,
)
from core.versions import actionable_remote_version, compare_versions

# The payload columns an explicit result replaces.
STATUS_FLAG_COLUMNS = ("thread_completed", "thread_onhold", "thread_abandoned")


@dataclass(frozen=True)
class Observation:
    """What one source last reported for one role."""

    site: str
    value: str
    at: str
    # The source is in use on this device now (not turned off in Settings or
    # for the game, and still the game's current identity).
    available: bool

    def payload(self) -> dict[str, object]:
        return {
            "site": self.site,
            "value": self.value,
            "at": self.at,
            "available": self.available,
        }


@dataclass(frozen=True)
class RoleResult:
    """The effective version or status of one game."""

    role: str
    policy: RolePolicy
    # Where the policy comes from: "game", "global" or "default".
    policy_from: str
    value: str
    site: str
    at: str = ""
    # A later source of the list supplied the value.
    fallback: bool = False
    # No listed source is in use; the value is what one reported before.
    stale: bool = False
    # Other sources disagree and cannot be ordered against the value
    # (versions), or report another status.
    conflicts: tuple[Observation, ...] = ()
    observations: tuple[Observation, ...] = field(default=())
    # The legacy (automatic) value and site, kept for older wLib.
    automatic_value: str = ""
    automatic_site: str = ""

    @property
    def explicit(self) -> bool:
        return not self.policy.automatic

    def payload(self) -> dict[str, object]:
        return {
            "mode": self.policy.mode,
            "sources": list(self.policy.sources),
            "from": self.policy_from,
            "value": self.value,
            "site": self.site,
            "at": self.at,
            "fallback": self.fallback,
            "stale": self.stale,
            "conflicts": [item.payload() for item in self.conflicts],
            "automatic_value": self.automatic_value,
            "automatic_site": self.automatic_site,
        }


@dataclass(frozen=True)
class Tracking:
    version: RoleResult
    status: RoleResult

    @property
    def explicit(self) -> bool:
        return self.version.explicit or self.status.explicit

    def payload(self) -> dict[str, object]:
        return {"version": self.version.payload(), "status": self.status.payload()}


# ---------------------------------------------------------------------------
# Policies
# ---------------------------------------------------------------------------


def read_global_policy(connection: sqlite3.Connection | None = None) -> TrackingPolicy:
    """The global policy (`game_tracking_policy`); {} when never set."""
    if connection is None:
        try:
            stored = database.get_setting(TRACKING_POLICY_SETTING)
        except sqlite3.Error:
            # No settings table yet (a fresh or test database): automatic.
            return {}
        return normalize_tracking_policy(stored)
    row = cast(
        tuple[object] | None,
        connection.execute(
            "SELECT value FROM settings WHERE key = ?", (TRACKING_POLICY_SETTING,)
        ).fetchone(),
    )
    return normalize_tracking_policy(row[0] if row else None)


def game_policy(game: Mapping[str, object]) -> TrackingPolicy:
    return normalize_tracking_policy(game.get(TRACKING_POLICY_COLUMN))


def role_policies(
    game: Mapping[str, object], global_policy: Mapping[str, RolePolicy]
) -> dict[str, tuple[RolePolicy, str]]:
    own = game_policy(game)
    return {
        role: effective_role_policy(role, own, global_policy) for role in TRACKING_ROLES
    }


def needs_rows(
    game: Mapping[str, object], global_policy: Mapping[str, RolePolicy]
) -> bool:
    """Whether an explicit policy applies to the game in any role."""
    return any(
        not policy.automatic
        for policy, _ in role_policies(game, global_policy).values()
    )


# ---------------------------------------------------------------------------
# Observations
# ---------------------------------------------------------------------------


def _own_row(
    rows: Mapping[str, StateRow], site: str, external_id: str
) -> StateRow | None:
    row = rows.get(site)
    if not external_id or row is None:
        return None
    return row if text(row.get("external_id")) == external_id else None


def _in_use(game: Mapping[str, object], off: Collection[str]) -> dict[str, str]:
    """`{site: external id}` of the game's own identities in use (first per site)."""
    used: dict[str, str] = {}
    for ref in sources_in_use(game, off=off):
        if ref.origin == "own" and ref.site not in used:
            used[ref.site] = ref.external_id
    return used


def version_observations(
    game: Mapping[str, object],
    rows: Mapping[str, StateRow],
    off: Collection[str],
) -> dict[str, Observation]:
    """The latest version each version source reported."""
    used = _in_use(game, off)
    found: dict[str, Observation] = {}
    for site in THREAD_COLUMNS:
        external_id = thread_id(game, site)
        if not external_id:
            continue
        row = _own_row(rows, site, external_id)
        version = (
            text(row.get("latest_version"))
            if row is not None
            else text(game.get(f"{site}_latest_version"))
        )
        at = (
            text(row.get("latest_at"))
            if row is not None
            else text(game.get(f"{site}_latest_at"))
        )
        found[site] = Observation(site, version, at, used.get(site) == external_id)
    row = rows.get("ryuugames")
    if row is not None:
        external_id = text(row.get("external_id"))
        found["ryuugames"] = Observation(
            "ryuugames",
            text(row.get("latest_version")),
            text(row.get("latest_at")),
            bool(external_id) and used.get("ryuugames") == external_id,
        )
    return found


def _vndb_available(
    game: Mapping[str, object],
    row: StateRow,
    used: Mapping[str, str],
    off: Collection[str],
) -> bool:
    """The VNDB source the game uses: its own link, else a catalog-group source."""
    vn_id = text(row.get("external_id"))
    if not vn_id or "vndb" in off:
        return False
    if f"vndb:{vn_id}" in normalize_ignored_sources(game.get("ignored_sources")):
        return False
    own = used.get("vndb")
    return own is None or own == vn_id


def status_observations(
    game: Mapping[str, object],
    rows: Mapping[str, StateRow],
    off: Collection[str],
) -> dict[str, Observation]:
    """The development status each status source reported ('' is in development)."""
    used = _in_use(game, off)
    found: dict[str, Observation] = {}
    for site in THREAD_COLUMNS:
        external_id = thread_id(game, site)
        if not external_id:
            continue
        row = _own_row(rows, site, external_id)
        # A version-only read also creates a row. An empty status is
        # "in development" only after the source actually reported it.
        if row is None or not (
            text(row.get("status_at")) or coerce_dev_status(row.get("dev_status"))
        ):
            continue
        found[site] = Observation(
            site,
            coerce_dev_status(row.get("dev_status")),
            text(row.get("status_at")),
            used.get(site) == external_id,
        )
    row = rows.get("vndb")
    if row is not None and (
        text(row.get("status_at")) or coerce_dev_status(row.get("dev_status"))
    ):
        found["vndb"] = Observation(
            "vndb",
            coerce_dev_status(row.get("dev_status")),
            text(row.get("status_at")),
            _vndb_available(game, row, used, off),
        )
    return found


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def _usable_version(item: Observation | None) -> bool:
    return item is not None and actionable_remote_version(item.value)


def _ordered(
    policy: RolePolicy, found: Mapping[str, Observation], usable: bool
) -> list[Observation]:
    return [
        found[site]
        for site in policy.sources
        if site in found and found[site].available == usable
    ]


def _comparable(a: Observation, b: Observation) -> int | None:
    """The order of two versions of the same edition, None when unknown.

    Ryuugames numbers its own releases (translations), so it is never ordered
    against a forum version.
    """
    if "ryuugames" in (a.site, b.site) and a.site != b.site:
        return None
    return compare_versions(a.value, b.value)


def _pick_version(
    policy: RolePolicy, found: Mapping[str, Observation]
) -> tuple[Observation | None, str, bool, tuple[Observation, ...], bool]:
    """(chosen, site label, fallback, conflicts, stale) under an explicit policy."""
    candidates = [
        item for item in _ordered(policy, found, True) if _usable_version(item)
    ]
    stale = False
    if not candidates:
        candidates = [
            item for item in _ordered(policy, found, False) if _usable_version(item)
        ][:1]
        stale = bool(candidates)
    if not candidates:
        return None, "", False, (), False
    first = candidates[0]
    if policy.mode == "preferred" or stale:
        best = first
    else:
        best = first
        for item in candidates[1:]:
            if _comparable(item, best) == 1:
                best = item
    tie = {
        item.site
        for item in candidates
        if item.site in THREAD_COLUMNS and _comparable(item, best) == 0
    }
    site = best.site
    if (
        policy.mode == "multiple"
        and best.site in THREAD_COLUMNS
        and tie == {"f95", "lc"}
    ):
        # Both forums have it: the F95 spelling, site "both".
        site = "both"
        best = next(item for item in candidates if item.site == "f95")
    conflicts = tuple(
        item
        for item in candidates
        if item.site != best.site
        and not (site == "both" and item.site in THREAD_COLUMNS)
        and _comparable(item, best) is None
    )
    # The first listed source has nothing usable: a later one stands in.
    fallback = not stale and candidates[0].site != policy.sources[0]
    return best, site, fallback, conflicts, stale


def _pick_status(
    policy: RolePolicy, found: Mapping[str, Observation]
) -> tuple[Observation | None, bool, tuple[Observation, ...], bool]:
    """(chosen, fallback, conflicts, stale): the first usable listed status."""
    candidates = _ordered(policy, found, True)
    stale = False
    if not candidates:
        candidates = _ordered(policy, found, False)[:1]
        stale = bool(candidates)
    if not candidates:
        return None, False, (), False
    best = candidates[0]
    conflicts = tuple(item for item in candidates[1:] if item.value != best.value)
    return best, not stale and best.site != policy.sources[0], conflicts, stale


def _automatic_status_site(
    game: Mapping[str, object], found: Mapping[str, Observation]
) -> str:
    """The source the legacy rules take the thread flags from."""
    for site in ("f95", "lc"):
        item = found.get(site)
        if item is not None and item.available:
            return site
    vndb = found.get("vndb")
    if (
        vndb is not None
        and vndb.available
        and not any(thread_id(game, site) for site in THREAD_COLUMNS)
    ):
        return "vndb"
    return ""


def derive_tracking(
    game: Mapping[str, object],
    rows: Mapping[str, StateRow],
    global_policy: Mapping[str, RolePolicy],
    *,
    off: Collection[str] | None = None,
) -> Tracking:
    """The effective version and status of one game (needs its `links`)."""
    current_off = sites_off() if off is None else off
    policies = role_policies(game, global_policy)
    legacy_version = text(game.get("latest_version"))
    legacy_site = text(game.get("latest_site"))
    legacy_status = status_from_flags(game)

    versions = version_observations(game, rows, current_off)
    policy, origin = policies["version"]
    if policy.automatic:
        version = RoleResult(
            "version",
            policy,
            origin,
            legacy_version,
            legacy_site,
            observations=tuple(versions.values()),
            automatic_value=legacy_version,
            automatic_site=legacy_site,
        )
    else:
        best, site, fallback, conflicts, stale = _pick_version(policy, versions)
        version = RoleResult(
            "version",
            policy,
            origin,
            best.value if best else "",
            site,
            best.at if best else "",
            fallback,
            stale,
            conflicts,
            tuple(versions.values()),
            legacy_version,
            legacy_site,
        )

    statuses = status_observations(game, rows, current_off)
    policy, origin = policies["status"]
    automatic_site = _automatic_status_site(game, statuses)
    if policy.automatic:
        status = RoleResult(
            "status",
            policy,
            origin,
            legacy_status,
            automatic_site,
            observations=tuple(statuses.values()),
            automatic_value=legacy_status,
            automatic_site=automatic_site,
        )
    else:
        chosen, fallback, conflicts, stale = _pick_status(policy, statuses)
        status = RoleResult(
            "status",
            policy,
            origin,
            chosen.value if chosen else "",
            chosen.site if chosen else "",
            chosen.at if chosen else "",
            fallback,
            stale,
            conflicts,
            tuple(statuses.values()),
            legacy_status,
            automatic_site,
        )
    return Tracking(version, status)


def automatic_tracking(game: Mapping[str, object]) -> Tracking:
    """The result of a game under automatic policies, with no row read."""
    version = text(game.get("latest_version"))
    site = text(game.get("latest_site"))
    status = status_from_flags(game)
    return Tracking(
        RoleResult(
            "version",
            AUTOMATIC,
            "default",
            version,
            site,
            automatic_value=version,
            automatic_site=site,
        ),
        RoleResult("status", AUTOMATIC, "default", status, "", automatic_value=status),
    )


# ---------------------------------------------------------------------------
# Many games, payloads
# ---------------------------------------------------------------------------


def tracking_for_games(
    games: Sequence[Mapping[str, object]],
    *,
    global_policy: Mapping[str, RolePolicy] | None = None,
    rows: Mapping[int, Mapping[str, StateRow]] | None = None,
    all_rows: bool = False,
    explicit_only: bool = False,
) -> dict[int, Tracking]:
    """The results of games with links; rows are read only for explicit ones.

    With `all_rows` every game's rows are read (attribution of automatic
    results too). With `explicit_only`, omit games whose automatic results
    are already present on their library records.
    """
    policy = read_global_policy() if global_policy is None else global_policy
    # Automatic results leave the stored columns untouched. Library reads
    # need only the explicit overrides, not one Tracking object per game.
    if explicit_only and not policy:
        games = [game for game in games if game.get(TRACKING_POLICY_COLUMN)]
        if not games:
            return {}
    off = sites_off()
    wanted = [
        int(str(game["id"]))
        for game in games
        if isinstance(game.get("id"), int) and (all_rows or needs_rows(game, policy))
    ]
    states: Mapping[int, Mapping[str, StateRow]] = (
        rows
        if rows is not None
        else (database.get_game_source_states(wanted) if wanted else {})
    )
    wanted_set = set(wanted)
    results: dict[int, Tracking] = {}
    for game in games:
        raw_id = game.get("id")
        if not isinstance(raw_id, int):
            continue
        if explicit_only and (
            raw_id not in wanted_set or (all_rows and not needs_rows(game, policy))
        ):
            continue
        results[raw_id] = (
            derive_tracking(game, states.get(raw_id, {}), policy, off=off)
            if raw_id in wanted_set
            else automatic_tracking(game)
        )
    return results


def apply_to_record(game: dict[str, object], tracking: Tracking) -> None:
    """Show the effective result in a current-client game record.

    Only an explicit role changes the record; the legacy values stay in
    `tracking.<role>.automatic_value`. The stored columns never change.
    """
    if tracking.version.explicit:
        game["latest_version"] = tracking.version.value
        game["latest_site"] = tracking.version.site
    if tracking.status.explicit:
        value = tracking.status.value
        game["thread_completed"] = 1 if value == "completed" else 0
        game["thread_onhold"] = 1 if value == "onhold" else 0
        game["thread_abandoned"] = 1 if value == "abandoned" else 0
    if tracking.explicit:
        game["tracking"] = tracking.payload()


def effective_game(game_id: int) -> dict[str, object] | None:
    """One game's stored record with the effective result applied (links included)."""
    game = database.get_game(game_id)
    if game is None:
        return None
    game["links"] = database.get_game_links(game_id)
    tracking = tracking_for_games([game]).get(game_id)
    if tracking is not None:
        apply_to_record(game, tracking)
    return game


def tracking_snapshot(
    games: Sequence[Mapping[str, object]],
) -> dict[int, tuple[str, str]]:
    """`{game id: (effective version, effective status)}`, for release events."""
    return {
        game_id: (result.version.value, result.status.value)
        for game_id, result in tracking_for_games(games).items()
    }


# ---------------------------------------------------------------------------
# Update checks: one effective result, release and status events
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrackedState:
    """A game's effective values before a check (the baseline of its events)."""

    version: str
    status: str
    # A status source decided the status (else it is not known yet).
    status_known: bool
    version_policy: RolePolicy
    status_policy: RolePolicy
    version_site: str
    status_site: str


def check_baseline(games: Sequence[Mapping[str, object]]) -> dict[int, TrackedState]:
    """The effective values of games before an update check."""
    return {
        game_id: TrackedState(
            result.version.value,
            result.status.value,
            bool(result.status.site) and not result.status.stale,
            result.version.policy,
            result.status.policy,
            result.version.site,
            result.status.site,
        )
        for game_id, result in tracking_for_games(games).items()
    }


@dataclass
class TrackingEvents:
    """Status changes of explicit-status games that have no result row."""

    silent_versions: set[int] = field(default_factory=set)
    finished: list[str] = field(default_factory=lambda: list[str]())
    abandoned: list[str] = field(default_factory=lambda: list[str]())


def finalize_check_results(
    results: list[dict[str, object]],
    baseline: Mapping[int, TrackedState],
) -> TrackingEvents:
    """Give each result the effective version and status events, in place.

    Runs after every checker. For a game with an explicit version policy the
    result shows the tracked version (`has_update` and `skipped` follow it);
    for an explicit status policy `newly_finished` and `newly_abandoned` come
    from the effective status only: another source's change is not announced,
    and the first status known is never a transition. Games with an explicit
    status that changed without a result row (a VNDB read) are returned for
    the notification. Automatic games keep their results unchanged.
    """
    from core.sources.f95_checks import version_check_fields

    current_policy = read_global_policy()
    overrides: set[int] = (
        database.games_with_tracking_overrides() if not current_policy else set()
    )
    explicit = [
        game_id
        for game_id, state in baseline.items()
        if current_policy
        or game_id in overrides
        or not state.version_policy.automatic
        or not state.status_policy.automatic
    ]
    events = TrackingEvents()
    if not explicit:
        return events
    size = database.GAMES_BY_IDS_MAX
    games = [
        game
        for start in range(0, len(explicit), size)
        for game in database.get_games_by_ids(explicit[start : start + size])
    ]
    tracked = tracking_for_games(games, global_policy=current_policy)
    by_id = {int(str(game["id"])): game for game in games}
    reported: set[int] = set()
    for entry in results:
        raw_id = entry.get("id")
        if not isinstance(raw_id, int) or raw_id not in tracked:
            continue
        state = baseline.get(raw_id)
        result = tracked[raw_id]
        game = by_id[raw_id]
        if state is None or entry.get("error"):
            continue
        reported.add(raw_id)
        if state.version_policy != result.version.policy:
            events.silent_versions.add(raw_id)
        if result.version.explicit:
            version = result.version
            order = (
                compare_versions(version.value, state.version)
                if state.version
                else None
            )
            switched = state.version_site != version.site
            if (
                version.stale
                or order in (-1, 0)
                or (
                    switched
                    and (
                        version.fallback
                        or (
                            state.version_site
                            and "ryuugames" in (state.version_site, version.site)
                        )
                        or (order is None and (state.version or version.conflicts))
                    )
                )
            ):
                events.silent_versions.add(raw_id)
            record = dict(game)
            apply_to_record(record, result)
            entry.update(version_check_fields(record, result.version.value))
            entry["tracking"] = result.payload()
        if result.status.explicit or not state.status_policy.automatic:
            finished, abandoned = _status_events(game, state, result)
            entry["newly_finished"] = finished
            entry["newly_abandoned"] = abandoned
    for game_id in explicit:
        if game_id in reported or game_id not in tracked:
            continue
        state, result = baseline[game_id], tracked[game_id]
        if not result.status.explicit:
            continue
        finished, abandoned = _status_events(by_id[game_id], state, result)
        title = str(by_id[game_id].get("title") or "")
        if finished:
            events.finished.append(title)
        if abandoned:
            events.abandoned.append(title)
    return events


def new_update_titles(
    results: Sequence[Mapping[str, object]],
    baseline: Mapping[int, TrackedState],
    events: TrackingEvents,
) -> list[str]:
    """The games whose finalized result is a new update, for a notification:
    not another spelling of the version known before."""
    titles: list[str] = []
    for result in results:
        if not result.get("has_update") or result.get("error"):
            continue
        game_id = int(str(result["id"]))
        before = baseline[game_id].version if game_id in baseline else ""
        if (
            game_id not in events.silent_versions
            and compare_versions(result.get("latest_version"), before) != 0
        ):
            titles.append(str(result["title"]))
    return titles


def _status_events(
    game: Mapping[str, object], before: TrackedState, after: Tracking
) -> tuple[bool, bool]:
    """(newly finished, newly abandoned) of the effective status.

    The existing rules: Completed alerts only wishlisted games, Abandoned
    only games that are not Archived; a change from an unknown status never
    counts.
    """
    if (
        game.get("update_checks_off")
        or not before.status_known
        or not after.status.site
        or after.status.stale
        or before.status_policy != after.status.policy
        or before.status_site != after.status.site
    ):
        return False, False
    value = after.status.value
    if value == before.status:
        return False, False
    finished = value == "completed" and database.is_game_wishlisted(game)
    abandoned = value == "abandoned" and not database.is_archived(game)
    return finished, abandoned
