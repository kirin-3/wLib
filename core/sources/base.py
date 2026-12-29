# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared types and Protocol for game metadata source providers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, NotRequired, Protocol, TypedDict, cast

from core.changelog import ParsedChangelog
from core.messages import msg
from core.source_choices import BUILTIN_PROVIDER_ORDER
from core.sources.fields import FieldContract

# These providers keep their URL in the legacy games row.
THREAD_COLUMNS: dict[str, str] = {"f95": "f95_url", "lc": "lc_url"}

BUILTIN_PROVIDER_IDS: frozenset[str] = frozenset(BUILTIN_PROVIDER_ORDER)
# The provider ids `games.latest_site` may hold: the ones wLib 1.1.0 knows
# (backward-compatibility). A provider added later never writes it.
LATEST_SITE_IDS: frozenset[str] = frozenset(
    {"f95", "lc", "dlsite", "vndb", "ryuugames"}
)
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
    def note(self) -> LcCheckErrorLike | None: ...
    @property
    def states(self) -> object: ...


class Capability(StrEnum):
    """Capabilities a source provider can support."""

    IDENTIFY = "identify"
    VALUES = "values"
    VERSION = "version"
    THREAD_STATES = "thread_states"
    # The site's threads list game builds the build picker can download.
    BUILDS = "builds"
    # The provider reads field values from the site during update checks.
    LIVE_VALUES = "live_values"
    # The provider reports a development status outside forum thread prefixes.
    DEV_STATUS = "dev_status"


# A provider with one of these capabilities and a `make_checker()` hook takes
# part in update checks (`registry.checkers()`).
CHECK_CAPABILITIES: frozenset[Capability] = frozenset(
    {Capability.VERSION, Capability.DEV_STATUS, Capability.LIVE_VALUES}
)


# A provider id whose builds the build picker offers (`Capability.BUILDS`).
# Stored `download_jobs.site` values stay "f95" or "lc".
type BuildSite = str


class DownloadOption(TypedDict):
    """One site the build picker offers for a game."""

    site: BuildSite
    version: str
    older: bool


class BuildRead(TypedDict):
    """What a provider's `read_builds()` found (design D5).

    `builds` holds `core.download_links.Build` values; `code` is a machine
    code for the UI ('' when none), `error` plain words on failure.
    """

    success: bool
    version: str
    builds: list[object]
    archive_password: str
    version_fallback: bool
    error: str
    code: str
    changelog: NotRequired[ParsedChangelog | None]


class ThreadLinkReader(Protocol):
    """Reads a thread's builds through the signed-in browser (`core.scraper`)."""

    def fetch_thread_download_links(
        self, f95_url: str, site: Literal["f95", "lc"] = "f95"
    ) -> dict[str, object]: ...


@dataclass(frozen=True)
class BuildServices:
    """The app services a provider's build reader may use."""

    threads: ThreadLinkReader


class BuildReader(Protocol):
    """A provider with `Capability.BUILDS` reads its own builds."""

    def read_builds(
        self, game: Mapping[str, object], services: BuildServices
    ) -> BuildRead: ...


def build_read_failure(error: str, code: str = "") -> BuildRead:
    return {
        "success": False,
        "version": "",
        "builds": [],
        "archive_password": "",
        "version_fallback": False,
        "error": error,
        "code": code,
    }


def build_read_from_thread(result: Mapping[str, object]) -> BuildRead:
    """A thread read (`scraper.fetch_thread_download_links()`) as a `BuildRead`."""
    if not result.get("success"):
        code = result.get("code")
        return build_read_failure(
            str(
                result.get("error")
                or msg("common.message.could_not_load_download_links")
            ),
            code if isinstance(code, str) else "",
        )
    builds = result.get("builds")
    read: BuildRead = {
        "success": True,
        "version": str(result.get("version") or ""),
        "builds": list(cast(list[object], builds)) if isinstance(builds, list) else [],
        "archive_password": str(result.get("archive_password") or ""),
        "version_fallback": bool(result.get("version_fallback")),
        "error": "",
        "code": "",
    }
    if "changelog" in result:
        raw_changelog = result.get("changelog")
        if raw_changelog is None or isinstance(raw_changelog, ParsedChangelog):
            read["changelog"] = raw_changelog
    return read


# A thread's dev status in `game_source_state.dev_status` ('' when none).
DevStatus = Literal["", "completed", "onhold", "abandoned"]
DEV_STATUSES: tuple[DevStatus, ...] = ("", "completed", "onhold", "abandoned")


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
    # When each field was observed at the source, by field name ('' or absent
    # when unknown). Catalog reads give the row's `last_seen` (detail fields
    # their `fetched_at`), never the snapshot publication time.
    observed_at: dict[str, str]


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
    # What each supported field is and how it can be read (`core/sources/fields.py`).
    # A field outside this mapping is unsupported at this provider.
    fields: Mapping[str, FieldContract]

    def identify(self, url: str) -> SourceRef | None:
        """Identify a URL belonging to this site, or return None."""
        ...

    def url_for_id(self, external_id: str) -> str:
        """Return a navigable canonical page URL for an external ID."""
        ...

    def catalog_values(self, refs: Sequence[SourceRef]) -> dict[str, SourceValues]:
        """Read batched metadata values from the read-only catalog."""
        ...


class CheckProgress(Protocol):
    """Progress of a running update check, shown on the Updates page."""

    def is_cancelled(self) -> bool: ...
    def set_current(self, title: str) -> None: ...
    def increment_checked(self) -> None: ...
    def append_result(self, result: dict[str, object]) -> None: ...
    def finish_game(self, result: dict[str, object], next_title: str) -> None:
        """Append `result`, count the game and show `next_title`, all at once."""
        ...


@dataclass(frozen=True)
class CheckError:
    """A failed check of one game on one site, as the results list shows it."""

    message: str
    code: str = ""
    http_status: int | None = None
    browser_fallback: str | None = None


class CheckSink(Protocol):
    """Where a version checker reports what it read (update-check sink).

    `record_version`, `record_values` and `record_status` store one
    identity's latest version, field values or dev status (rows and legacy
    columns together, `core/sources/state.py`). F95 and LC thread reads keep
    their own rules in `database.store_thread_update()`, which writes both in
    one transaction too.
    """

    @property
    def progress(self) -> CheckProgress: ...

    def record_version(
        self,
        game_id: int,
        site: str,
        external_id: str,
        version: str,
        *,
        at: str = "",
    ) -> None: ...

    def record_values(
        self, game_id: int, site: str, external_id: str, values: SourceValues
    ) -> None: ...

    def record_status(
        self,
        game_id: int,
        site: str,
        external_id: str,
        status: DevStatus,
        *,
        at: str = "",
    ) -> None: ...

    def report_error(
        self, game: Mapping[str, object], site: str, error: CheckError
    ) -> None: ...

    def report_source_failure(
        self,
        site: str,
        operation: str,
        state: str,
        game_ids: Sequence[int] = (),
        *,
        code: str = "",
        retry_at: str = "",
    ) -> None: ...

    def report_source_success(
        self,
        site: str,
        operation: str,
    ) -> None: ...


@dataclass(frozen=True)
class CheckOptions:
    """What one update check covers.

    `muted_games` are left out of the check; the LC checker still stores
    their feed items. `earlier_results` holds each earlier checker's
    `CheckRunResult.game_results` by site (the F95 checker reads LC's).
    """

    game_ids: Sequence[int] | None
    lc_enabled: bool
    catalog_enabled: bool
    refresh_info: bool
    automatic: bool
    muted_games: Sequence[Mapping[str, object]] = ()
    single: bool = False
    earlier_results: Mapping[str, Mapping[int, object]] = field(
        default_factory=lambda: dict[str, Mapping[int, object]]()
    )


@dataclass(frozen=True)
class CheckRunResult:
    """What a checker hands back to the caller of an update check."""

    # New LC feed cursors by setting key, saved when the whole check finished.
    feed_cursors: Mapping[str, str] = field(default_factory=lambda: dict[str, str]())
    batch_error_payload: Mapping[str, object] = field(
        default_factory=lambda: dict[str, object]()
    )
    game_results: Mapping[int, object] = field(
        default_factory=lambda: dict[int, object]()
    )

    @property
    def batch_error(self) -> bool:
        return bool(self.batch_error_payload)


class F95CheckCallback(Protocol):
    """Called with each F95 version result; False stops the batch."""

    def __call__(self, url: str, result: object) -> bool: ...


class F95Scraper(Protocol):
    """The F95 requests an update check makes, all on the shared throttle."""

    def check_versions(
        self, urls: Sequence[str], callback: F95CheckCallback | None = None
    ) -> object: ...

    def get_thread_metadata(self, url: str) -> object: ...

    def get_thread_version(
        self, url: str, *, include_metadata: bool = False
    ) -> object: ...


class F95Pages(Protocol):
    """Stores what an F95 thread page read found (`f95_checks.F95PageStore`)."""

    def record_page_values(
        self, url: str, metadata: Mapping[str, object], *, enqueue: bool = True
    ) -> list[int]: ...

    def store_rating(
        self, url: str, metadata: Mapping[str, object]
    ) -> dict[int, dict[str, object]]: ...

    def refresh_info(
        self, url: str, metadata: Mapping[str, object]
    ) -> dict[int, dict[str, object]]: ...


class GameSourcesReader(Protocol):
    """The sources each game uses, catalog-group partners included
    (`game_sources.sources_for_games()`), by game id."""

    def __call__(
        self, games: Sequence[Mapping[str, object]]
    ) -> Mapping[int, Sequence[SourceRef]]: ...


@dataclass(frozen=True)
class CheckServices:
    """The app services a provider's version checker may use.

    Without `sources`, a checker that needs a game's sources sees only the
    game's own ones.
    """

    scraper: F95Scraper
    pages: F95Pages
    sources: GameSourcesReader | None = None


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
        sink: CheckSink,
        options: CheckOptions,
    ) -> CheckRunResult:
        """Check `selected` games, report through `sink` and return the run result."""
        ...
