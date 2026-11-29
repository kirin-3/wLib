# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared types and Protocol for game metadata source providers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol, TypedDict

BUILTIN_PROVIDER_ORDER: tuple[str, ...] = (
    "f95",
    "lc",
    "dlsite",
    "vndb",
    "ryuugames",
)
BUILTIN_PROVIDER_IDS: frozenset[str] = frozenset(BUILTIN_PROVIDER_ORDER)
_BUILTIN_ORDER_INDEX: dict[str, int] = {
    site: index for index, site in enumerate(BUILTIN_PROVIDER_ORDER)
}


def builtin_provider_order(site: str) -> int:
    """Sort key for a provider id (unknown ids sort after all built-ins)."""
    return _BUILTIN_ORDER_INDEX.get(
        str(site or "").strip().lower(), len(BUILTIN_PROVIDER_ORDER)
    )


class LcCheckErrorLike(Protocol):
    @property
    def code(self) -> str: ...


class LcCheckResultLike(Protocol):
    @property
    def version_checked(self) -> bool: ...
    @property
    def newly_finished(self) -> bool: ...
    @property
    def newly_abandoned(self) -> bool: ...
    @property
    def game(self) -> Mapping[str, object] | None: ...
    @property
    def error(self) -> LcCheckErrorLike | None: ...
    @property
    def states(self) -> object: ...


class Capability(StrEnum):
    """Capabilities a source provider can support."""

    IDENTIFY = "identify"
    VALUES = "values"
    VERSION = "version"
    THREAD_STATES = "thread_states"


RESOLVED_FIELDS: tuple[str, ...] = (
    "title",
    "developer",
    "cover_image_path",
    "rating",
    "engine",
    "overview",
    "original_title",
    "language",
)

SourceOrigin = Literal["own", "group"]


@dataclass(frozen=True)
class SourceRef:
    """One concrete source entry attached to a library game."""

    site: str
    external_id: str
    url: str
    origin: SourceOrigin = "own"

    @property
    def key(self) -> str:
        return f"{self.site}:{self.external_id}"


class SourceValues(TypedDict, total=False):
    """Field values offered by one source (empty fields are omitted)."""

    title: str
    developer: str
    cover_image_path: str
    rating: str
    rating_count: int | None
    engine: str
    overview: str
    original_title: str
    language: str
    # LC, DLsite and VNDB tags with F95-style names (multi-source-tags). Present
    # only when the source has a tag list; it does not join the field choice.
    tags: list[str]
    values_at: str


def format_rating(rating: float, count: int | None = None) -> str:
    """Format a 0..5 numeric rating with an optional positive review count."""
    text = f"{round(float(rating), 1):.1f}/5"
    if count is not None and count > 0:
        suffix = "review" if count == 1 else "reviews"
        return f"{text} ({count:,} {suffix})"
    return text


class SourceProvider(Protocol):
    """Contract implemented by each metadata source site."""

    id: str
    display_name: str
    order: int
    capabilities: frozenset[Capability]

    def identify(self, url: str) -> SourceRef | None:
        """Identify a URL belonging to this site, or return None."""
        ...

    def url_for_id(self, external_id: str) -> str:
        """Return a navigable canonical page URL for an external ID."""
        ...

    def catalog_values(self, refs: Sequence[SourceRef]) -> dict[str, SourceValues]:
        """Read batched metadata values from the read-only catalog."""
        ...


@dataclass
class UpdateCheckContext:
    """Shared orchestration state and callbacks passed to each `VersionChecker.run()`."""

    game_ids: Sequence[object] | None
    archived_games: list[dict[str, object]]
    lc_enabled: bool
    catalog_enabled: bool
    refresh_info: bool
    automatic: bool
    is_cancelled: Callable[[], bool]
    set_current: Callable[[str], None]
    append_result: Callable[[dict[str, object]], None]
    increment_checked: Callable[[], None]
    record_f95_result: Callable[[dict[str, object], str], None]
    version_check_fields: Callable[[Mapping[str, object], str], dict[str, object]]
    is_actionable_version: Callable[[object], bool]
    check_f95_versions: Callable[
        [list[str], Callable[[str, object], bool]], dict[str, object]
    ]
    get_f95_thread_metadata: Callable[[str], dict[str, object] | None]
    build_scraper_error: Callable[[Mapping[str, object], str], Mapping[str, object]]
    record_f95_page_values: Callable[[str, Mapping[str, object]], list[int]]
    update_thread_edit_metadata: Callable[
        [str, Mapping[str, object], list[int]], list[int]
    ]
    store_f95_rating: Callable[
        [str, Mapping[str, object]], dict[int, dict[str, object]]
    ]
    refresh_f95_info: Callable[
        [str, Mapping[str, object]], dict[int, dict[str, object]]
    ]
    fill_empty_f95_tags: Callable[[str, object], list[int]]
    coerce_dict: Callable[[object], dict[str, object] | None]
    lc_results: dict[int, LcCheckResultLike] = field(default_factory=dict)
    feed_cursor: str = ""
    batch_error: bool = False
    batch_error_payload: dict[str, object] = field(default_factory=dict)


class VersionChecker(Protocol):
    """Contract for a provider's update-check selector and runner."""

    site: str
    check_order: int

    def select(
        self,
        games: Sequence[Mapping[str, object]],
        *,
        lc_enabled: bool = False,
        catalog_enabled: bool = True,
        refresh_info: bool = False,
    ) -> list[dict[str, object]]:
        """Return the games this checker should check for updates."""
        ...

    def run(
        self,
        selected: Sequence[Mapping[str, object]],
        ctx: UpdateCheckContext,
    ) -> None:
        """Run version checks for `selected` games under `ctx`."""
        ...
