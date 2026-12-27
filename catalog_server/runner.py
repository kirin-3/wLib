# SPDX-License-Identifier: GPL-3.0-or-later
"""One builder run: each source's fresh check, then its sweep or backfill in
the background lane, then links, then (optionally) the snapshot and publish.

The step functions here are shared with the daemon (`daemon.py`), which runs
the same steps one at a time on a schedule."""

import logging
import os
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from typing import Protocol, cast

from core.catalog_format import SNAPSHOT_PREFIX, SOURCE_COUNT, SOURCE_UPDATED_AT

from .config import (
    REMOVAL_ACCEPT_MARGIN_PERCENT,
    REMOVAL_HOLD_PERCENT,
    REMOVAL_HOLD_ROWS,
    REMOVAL_HOLD_SOURCES,
    core_patches_enabled,
)
from .core_patch import CorePatch, build_core_patch, drop_base, keep_base, load_base
from .groups import rebuild_groups
from .links import rebuild_links
from .net import BudgetExhausted, Pacer, RateLimited
from .packages import build_packages
from .publish import (
    Storage,
    publish,
    publish_refusal,
    published_core,
    published_sources,
)
from .snapshot import Snapshot, build_snapshot
from .sources import BackfillSource, Source, SourceContext
from .sources.f95 import load_names
from .store import (
    LANE_BACKGROUND,
    LANE_FRESH,
    SOURCE_TABLES,
    CatalogStore,
    StateStore,
    utc_now,
)
from .tag_map import MAP_PATHS, TagMapResult, publish_tag_map

log = logging.getLogger("catalog_server.run")


# kv rows of a source in `REMOVAL_HOLD_SOURCES`: the removal its last sweep
# held (`{"count", "at"}`), and the count the operator accepted for the next one.
HELD_REMOVALS_KEY = "held_removals"
ACCEPTED_REMOVALS_KEY = "accepted_removals"


@dataclass
class SourceResult:
    status: str
    rows: int = 0
    requests: int = 0
    detail: str | None = None
    sweep_completed: bool = False
    # Rows first seen and rows marked removed in this run; sources only, not detail steps.
    added: int = 0
    removed: int = 0
    total: int = 0


@dataclass
class RunResult:
    run_id: int
    sources: dict[str, SourceResult] = field(default_factory=dict)
    manifest: dict[str, object] | None = None
    # Why the snapshot was not published, when the safety check refused it.
    publish_refused: str = ""
    # Rows of each source whose unusually large removal waits for the operator.
    held_removals: dict[str, int] = field(default_factory=dict)
    started_at: str = ""
    finished_at: str = ""
    links: int | None = None
    groups: int | None = None
    tag_map: TagMapResult | None = None
    # The error that ended the run after the sources, e.g. a failed upload.
    error: str = ""


def fresh_step(source: Source, ctx: SourceContext) -> None:
    """The fresh check: what changed since the last one, in the fresh lane."""
    with ctx.pacer.using_lane(LANE_FRESH):
        source.incremental(ctx)


def background_due(source: Source, ctx: SourceContext) -> bool:
    """Whether the source has sweep or backfill work for the background lane."""
    if isinstance(source, BackfillSource):
        return source.backfill_due(ctx)
    return source.sweep_due(ctx)


def background_step(source: Source, ctx: SourceContext) -> bool:
    """One sweep page or one backfill entry in the background lane; True when
    the sweep completed (and was closed) or the backfill is empty."""
    if isinstance(source, BackfillSource):
        with ctx.pacer.using_lane(LANE_BACKGROUND):
            return source.backfill_step(ctx)
    started = ctx.state.get(source.name, "sweep_started_at")
    if not isinstance(started, str):
        ctx.state.put(source.name, "sweep_started_at", ctx.now())
    with ctx.pacer.using_lane(LANE_BACKGROUND):
        done = source.sweep_step(ctx)
    if done:
        _finish_sweep(source, ctx)
    return done


def held_removals(state: StateStore) -> dict[str, int]:
    """The number of rows each source holds back from being marked removed."""
    held: dict[str, int] = {}
    for name in REMOVAL_HOLD_SOURCES:
        value = state.get(name, HELD_REMOVALS_KEY)
        count = (
            cast(dict[str, object], value).get("count")
            if isinstance(value, dict)
            else None
        )
        if isinstance(count, int):
            held[name] = count
    return held


def accept_held_removals(state: StateStore, name: str) -> int | None:
    """Let the next completed sweep of `name` mark the rows it holds; returns
    their number, or None when it holds none."""
    count = held_removals(state).get(name)
    if count is None:
        return None
    state.put(name, ACCEPTED_REMOVALS_KEY, count)
    state.put(name, HELD_REMOVALS_KEY, None)
    return count


def _hold_removals(name: str, ctx: SourceContext, previous: str, now: str) -> bool:
    """Whether the rows this sweep would mark removed are held instead: more
    than usual, and not (or no longer) what the operator accepted. An
    acceptance counts for this one sweep, whatever comes of it."""
    if name not in REMOVAL_HOLD_SOURCES:
        return False
    missing = ctx.catalog.count_missing(name, previous)
    accepted = ctx.state.get(name, ACCEPTED_REMOVALS_KEY)
    current = ctx.catalog.count(name)
    held = (
        missing > REMOVAL_HOLD_ROWS and missing * 100 > current * REMOVAL_HOLD_PERCENT
    )
    if held and isinstance(accepted, int):
        held = missing * 100 > accepted * (100 + REMOVAL_ACCEPT_MARGIN_PERCENT)
    if held:
        log.warning(
            "%s: holding the removal of %d of %d entries; accept it with "
            + "`python -m catalog_server accept-removals %s`",
            name,
            missing,
            current,
            name,
        )
    ctx.state.put(
        name, HELD_REMOVALS_KEY, {"count": missing, "at": now} if held else None
    )
    ctx.state.put(name, ACCEPTED_REMOVALS_KEY, None)
    return held


def _finish_sweep(source: Source, ctx: SourceContext) -> None:
    started = ctx.state.get(source.name, "sweep_started_at")
    # Entries that moved to the front of a date-sorted feed mid-sweep were not
    # on the pages the sweep read; catch them before marking anything removed.
    try:
        fresh_step(source, ctx)
    except (BudgetExhausted, RateLimited):
        pass
    now = ctx.now()
    # An entry deleted on an earlier page shifts the rest back a place, so a
    # sweep can miss one that still exists. Only entries missing from two
    # completed sweeps in a row are marked removed.
    previous = ctx.state.get(source.name, "previous_sweep_started_at")
    if isinstance(previous, str) and not _hold_removals(
        source.name, ctx, previous, now
    ):
        removed = ctx.catalog.mark_removed(source.name, previous, now)
        if removed:
            log.info("%s: marked %d entries removed", source.name, removed)
    ctx.state.put(source.name, "previous_sweep_started_at", started)
    source.reset_sweep(ctx)
    ctx.state.put(source.name, "sweep_started_at", None)
    ctx.state.mark_sweep_completed(source.name, now)


def run_source(source: Source, ctx: SourceContext) -> SourceResult:
    sent_before = ctx.pacer.sent.get(source.name, 0)
    result = SourceResult(status="ok")
    try:
        fresh_step(source, ctx)
        if background_due(source, ctx):
            while not background_step(source, ctx):
                pass
            result.sweep_completed = not isinstance(source, BackfillSource)
    except BudgetExhausted:
        result.status = "budget"
        result.detail = "request budget used up; continues next run"
    except RateLimited as exc:
        result.status = "rate_limited"
        result.detail = exc.reason
    except Exception as exc:  # one failing source must not stop the others
        log.exception("%s failed", source.name)
        result.status = "error"
        result.detail = f"{type(exc).__name__}: {exc}"
        if ctx.pacer.sent.get(source.name, 0) > sent_before:
            ctx.pacer.save_error(source.name, result.detail)
    result.rows = ctx.rows
    result.requests = ctx.pacer.sent.get(source.name, 0) - sent_before
    return result


def manifest_sources(
    catalog: CatalogStore, state: StateStore
) -> dict[str, dict[str, object]]:
    from core.catalog_format import SOURCES

    return {
        name: {
            # The whole table: the LC count includes the Plus threads.
            SOURCE_COUNT: catalog.count(name, whole_table=True),
            SOURCE_UPDATED_AT: state.source_status(name)["last_success_at"],
        }
        for name in SOURCES
    }


def _core_patch(
    storage: Storage, work_dir: str, snapshot: Snapshot
) -> CorePatch | None:
    """A patch from the live core to this snapshot, or None. A patch problem
    never stops the full snapshot from publishing."""
    try:
        return build_core_patch(
            load_base(work_dir),
            published_core(storage),
            target_path=snapshot.raw_path,
            target_core_sha256=snapshot.sha256,
            target_sha256=snapshot.db_sha256,
            full_size=snapshot.size,
            out_dir=os.path.join(work_dir, "patches"),
        )
    except Exception:  # noqa: BLE001 - publish the full snapshot anyway
        log.exception("building the core patch failed")
        return None


def _settle_base(work_dir: str, snapshot: Snapshot, *, live: bool) -> None:
    """A live snapshot's decompressed core becomes the next patch base; a
    snapshot that did not go live leaves the old base in place."""
    if not snapshot.raw_path:
        return
    if live:
        try:
            keep_base(
                work_dir,
                snapshot.raw_path,
                SNAPSHOT_PREFIX + snapshot.name,
                snapshot.sha256,
                snapshot.db_sha256,
            )
            return
        except OSError:
            log.exception("keeping the core patch base failed")
            drop_base(work_dir)
    try:
        os.remove(snapshot.raw_path)
    except FileNotFoundError:
        pass


def publish_cycle(
    catalog: CatalogStore,
    state: StateStore,
    result: RunResult,
    *,
    storage: Storage | None,
    work_dir: str,
    now: Callable[[], str],
    force_publish: bool,
    report: Callable[[RunResult], None] | None,
    beat: Callable[[], None] | None = None,
) -> RunResult:
    """Rebuild links and groups, check the tag map, build and publish the
    snapshot, close the run record and send the report.

    `beat` is called between the parts (for the daemon's watchdog). The run
    record is closed and the report sent also when a part fails; the error is
    raised afterwards."""
    tick = beat or (lambda: None)
    published: str | None = None
    try:
        # First, so the report names them also when a later part fails.
        result.held_removals = held_removals(state)
        tick()
        links = rebuild_links(catalog, state.imported_links())
        result.links = links
        log.info("links: %d", links)
        tick()
        groups = rebuild_groups(catalog)
        result.groups = groups
        log.info("groups: %d", groups)
        tick()
        result.tag_map = publish_tag_map(catalog, state, MAP_PATHS)
        if storage is not None:
            counts = manifest_sources(catalog, state)
            refusal = publish_refusal(published_sources(storage), counts)
            if refusal and not force_publish:
                result.publish_refused = refusal
                log.error(
                    "not publishing: %s; pass --force-publish if this is intended",
                    refusal,
                )
            else:
                tick()
                patches_on = core_patches_enabled()
                if not patches_on:
                    drop_base(work_dir)
                snapshot = build_snapshot(
                    catalog,
                    os.path.join(work_dir, "snapshots"),
                    now(),
                    keep_raw=patches_on,
                )
                core_patch: CorePatch | None = None
                try:
                    tick()
                    if patches_on:
                        core_patch = _core_patch(storage, work_dir, snapshot)
                        tick()
                    packages = build_packages(
                        catalog, state, os.path.join(work_dir, "packages")
                    )
                    tick()

                    def _published(manifest: dict[str, object]) -> None:
                        # The manifest is live: a later retention error must
                        # not report this run as unpublished.
                        result.manifest = manifest

                    try:
                        result.manifest = publish(
                            storage,
                            snapshot,
                            counts,
                            on_published=_published,
                            packages=packages,
                            core_patch=core_patch,
                            games=groups,
                        )
                    finally:
                        if result.manifest is not None:
                            published = snapshot.name
                        os.remove(snapshot.path)
                        for package in packages:
                            os.remove(package.path)
                finally:
                    if core_patch is not None:
                        os.remove(core_patch.path)
                    _settle_base(work_dir, snapshot, live=result.manifest is not None)
    except Exception as exc:
        result.error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        # A failed link rebuild or publish still closes the run, with nothing marked published.
        tick()
        result.finished_at = now()
        state.finish_run(
            result.run_id,
            result.finished_at,
            published,
            tag_map=asdict(result.tag_map) if result.tag_map is not None else None,
        )
        if report is not None:
            try:
                report(result)
            except Exception:  # noqa: BLE001 - a failed report must not fail the run
                log.exception("sending the run report failed")
    return result


def run(
    catalog: CatalogStore,
    state: StateStore,
    pacer: Pacer,
    sources: Mapping[str, Source],
    selected: Sequence[str],
    *,
    storage: Storage | None,
    work_dir: str,
    now: Callable[[], str] = utc_now,
    force_publish: bool = False,
    report: Callable[[RunResult], None] | None = None,
    step_lock: "StepLockLike | None" = None,
) -> RunResult:
    """`report` gets the result when the run ends, also when it ends with an error.

    With `step_lock` the run holds it during each source and the publish, and
    gives it up for a moment at each checkpoint, so a waiting tool can run."""
    started_at = now()
    result = RunResult(run_id=state.start_run(started_at), started_at=started_at)
    load_names(catalog)
    for name in selected:
        source = sources[name]
        ctx = SourceContext(
            catalog,
            state,
            pacer,
            now,
            on_checkpoint=step_lock.gap if step_lock is not None else None,
        )
        with _held(step_lock):
            outcome = run_source(source, ctx)
        state.record_source(
            result.run_id,
            name,
            outcome.status,
            outcome.rows,
            outcome.requests,
            outcome.detail,
            now(),
        )
        log.info(
            "%s: %s, %d rows, %d requests%s",
            name,
            outcome.status,
            outcome.rows,
            outcome.requests,
            f" ({outcome.detail})" if outcome.detail else "",
        )
        if name in SOURCE_TABLES:
            outcome.added, outcome.removed = catalog.changes_since(name, started_at)
        outcome.total = catalog.count(name)
        result.sources[name] = outcome
    with _held(step_lock):
        return publish_cycle(
            catalog,
            state,
            result,
            storage=storage,
            work_dir=work_dir,
            now=now,
            force_publish=force_publish,
            report=report,
        )


class StepLockLike(Protocol):
    """The per-step lock (`locks.StepLock`), held during each step."""

    def held(self) -> AbstractContextManager[None]: ...

    def gap(self) -> None: ...


@contextmanager
def _held(lock: StepLockLike | None) -> Generator[None]:
    with lock.held() if lock is not None else nullcontext():
        yield
