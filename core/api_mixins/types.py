# SPDX-License-Identifier: GPL-3.0-or-later
"""TypedDicts and Protocols for the ``Api`` mixins."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, NotRequired, Protocol, TypedDict

from core.store_links import StoreLink


@dataclass(frozen=True)
class MigrateUndoSnapshot:
    game_id: int
    before_f95_url: str
    before_lc_url: str
    after_f95_url: str
    after_lc_url: str
    columns: dict[str, object]
    f95_post_links: tuple[StoreLink, ...]
    added_links: tuple[tuple[str, str], ...]
    # The `skipped_version` the apply wrote ("" for none). Undo of a change
    # that kept both threads restores only this value, and only while it
    # still holds.
    version_skipped: str = ""
    # Review Undo must not reset thread details edited after approval.
    review_after: dict[str, object] | None = None


class ProgressStatus(TypedDict):
    running: bool
    done: int
    total: int
    current: str
    error: str
    # The user asked to stop; the processes are still ending.
    cancelling: bool
    # The last run was cancelled. Stays until the next run starts.
    cancelled: bool
    # An installer ran, so a cancelled run can leave the prefix partly changed.
    prefix_changed: bool
    # The Wine prefix that the run installs to.
    prefix: str


def new_progress_status(
    *, running: bool = False, total: int = 0, current: str = "", prefix: str = ""
) -> ProgressStatus:
    return {
        "running": running,
        "done": 0,
        "total": total,
        "current": current,
        "error": "",
        "cancelling": False,
        "cancelled": False,
        "prefix_changed": False,
        "prefix": prefix,
    }


def proton_download_status(
    *, running: bool = False, stage: str = "", cancelled: bool = False
) -> dict[str, object]:
    return {
        "running": running,
        "stage": stage,
        "done": 0,
        "total": 0,
        # Until the new build moves into place.
        "cancellable": running,
        "cancelling": False,
        "cancelled": cancelled,
    }


class ExtensionSyncStatus(TypedDict):
    success: bool
    updated: NotRequired[bool]
    path: NotRequired[str]
    bundled_version: NotRequired[str]
    installed_version: NotRequired[str]
    reason: NotRequired[str]
    error: NotRequired[str]


class OpenPathResult(TypedDict):
    success: bool
    error: NotRequired[str]
    error_code: NotRequired[str]


class PickerCommandResult(TypedDict):
    success: bool
    cancelled: bool
    stderr: str
    returncode: int | None
    path: NotRequired[str]
    paths: NotRequired[list[str]]
    error: NotRequired[str]


class BrowseBackend(TypedDict):
    name: str
    command: list[str]
    env: dict[str, str]
    continue_on_cancel_error: NotRequired[bool]
    cancel_error_markers: NotRequired[tuple[str, ...]]


class ExtensionServiceStatus(TypedDict):
    success: bool
    reachable: bool
    error: NotRequired[str]
    bridge: NotRequired[dict[str, object]]


class ScraperResponse(TypedDict, total=False):
    success: bool
    error: str
    message: str
    code: str
    version: str
    engine: str
    cover_image: str
    tags: str | list[object]
    thread_main_post_last_edit_at: str
    thread_main_post_checked_at: str
    thread_completed: bool
    thread_onhold: bool
    thread_abandoned: bool


class LaunchTargetRecord(TypedDict):
    id: int
    game_id: int
    label: str
    exe_path: str
    sort_order: int
    launch_mode: NotRequired[str]
    created_at: str
    updated_at: str


class GameRecord(TypedDict):
    id: int
    title: str
    version: str
    f95_url: str
    lc_url: NotRequired[str]
    lc_mode: NotRequired[Literal["", "on", "off"]]
    exe_path: NotRequired[str]
    latest_version: NotRequired[str]
    f95_latest_version: NotRequired[str]
    f95_latest_at: NotRequired[str]
    lc_latest_version: NotRequired[str]
    lc_latest_at: NotRequired[str]
    latest_site: NotRequired[str]
    skipped_version: NotRequired[str]
    thread_completed: NotRequired[bool]
    thread_onhold: NotRequired[int | None]
    thread_abandoned: NotRequired[int | None]
    play_status: NotRequired[str]
    update_checks_off: NotRequired[bool]
    update_checked_at: NotRequired[str]
    update_check_failed_at: NotRequired[str]
    launch_mode: NotRequired[str]
    default_launch_mode: NotRequired[str]
    launch_targets: NotRequired[list[LaunchTargetRecord]]
    thread_main_post_last_edit_at: NotRequired[str | None]
    thread_main_post_checked_at: NotRequired[str | None]


class ExecutableModifiedTimeResponse(TypedDict):
    success: bool
    modified_at: str | None
    error: NotRequired[str]


class RuntimeInstallTarget(TypedDict):
    base_prefix: str
    resolved_prefix: str
    proton_path: str
    is_proton: bool


class WebviewModule(Protocol):
    class FileDialog(Protocol):
        FOLDER: int
        OPEN: int

    FOLDER_DIALOG: int
    OPEN_DIALOG: int


class URLResponse(Protocol):
    status: int

    def read(self, size: int = -1) -> bytes: ...


class URLResponseContext(Protocol):
    def __enter__(self) -> URLResponse: ...

    def __exit__(
        self, exc_type: object, exc_value: object, traceback: object
    ) -> None: ...
