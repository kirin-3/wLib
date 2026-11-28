# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared adapter interface."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable

from ..config import DESCRIPTION_MAX_CHARS
from ..net import Pacer
from ..store import CatalogStore, StateStore


# Why a step ended at a checkpoint.
YIELD_PUBLISH = "publish"
YIELD_STOP = "stop"
YIELD_RESTART = "restart"


class Yield(BaseException):
    """Raised at a checkpoint to end the current step at a page boundary.

    A BaseException, so no source's `except Exception` takes it for a failure.
    The scheduler handles the reason and runs the step again later; the
    stored cursor makes it go on at the next unread page."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason: str = reason


@dataclass
class SourceContext:
    catalog: CatalogStore
    state: StateStore
    pacer: Pacer
    now: Callable[[], str]
    rows: int = 0
    # Called at each checkpoint; may raise `Yield`. None: checkpoints do nothing.
    on_checkpoint: Callable[[], None] | None = None

    def checkpoint(self) -> None:
        """A page boundary: the page or first post is stored and the cursor moved.

        Sources call it after each stored page that another page follows in
        the same step. The scheduler may end the step here with `Yield`."""
        if self.on_checkpoint is not None:
            self.on_checkpoint()

    def upsert(
        self, table: str, key: str, rows: Sequence[Mapping[str, object]]
    ) -> None:
        self.rows += self.catalog.upsert(table, key, rows, self.now())


def cap_description(text: str, limit: int = DESCRIPTION_MAX_CHARS) -> str:
    """Cut `text` to `limit` characters, before the last whole word when a cut splits one."""
    text = text.strip()
    if len(text) <= limit:
        return text
    prefix = text[:limit]
    if not (text[limit].isspace() or prefix[-1].isspace()):
        words = prefix.rsplit(maxsplit=1)
        if len(words) == 2:
            prefix = words[0]
    return prefix.rstrip()


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def periodic_sweep_due(ctx: SourceContext, source: str, interval: timedelta) -> bool:
    """Due while a sweep is in progress, before the first one completes, and
    once `interval` has passed since the last completed sweep."""
    if isinstance(ctx.state.get(source, "sweep_started_at"), str):
        return True
    completed = ctx.state.source_status(source)["sweep_completed_at"]
    if completed is None:
        return True
    return _parse_utc(ctx.now()) - _parse_utc(completed) >= interval


class Source(Protocol):
    name: str

    def incremental(self, ctx: SourceContext) -> None:
        """Fetch what changed since the last check (the fresh lane); no-op before the first load."""
        ...

    def sweep_due(self, ctx: SourceContext) -> bool:
        """Whether this run should advance (or start) the full-listing sweep."""
        ...

    def sweep_step(self, ctx: SourceContext) -> bool:
        """Fetch the next sweep page and move the cursor; True once the sweep is done."""
        ...

    def reset_sweep(self, ctx: SourceContext) -> None:
        """Clear the sweep cursor after a completed sweep."""
        ...


@runtime_checkable
class BackfillSource(Protocol):
    """A step without a sweep that fills in old entries one at a time (first posts)."""

    def backfill_due(self, ctx: SourceContext) -> bool:
        """Whether an entry waits for the backfill."""
        ...

    def backfill_step(self, ctx: SourceContext) -> bool:
        """Read the next backfill entry; True when none was left."""
        ...
