# SPDX-License-Identifier: GPL-3.0-or-later
# pyright: reportPrivateUsage=false
"""What wLib does right now, in one place (change close-to-tray, design D3).

The question at closing, the tray and the automatic quit read `running_work()`.
The restart after an app update and the data folder change read `file_jobs()`,
so no list can miss a job that another one knows.

`running_work()` runs on the GUI thread while the window closes, so it reads
memory only. `work_payload()` reads the game titles from the database.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    import threading

    from core.downloads.queue import DownloadQueue
    from core.game_files import MoveQueue
    from core.save_backup_move import SaveBackupMover

WorkKind = Literal["download", "files", "import", "game", "ui"]
# What a `files` item does to the games it names.
FileJob = Literal["install", "move", "copy", "uninstall", "tool", "saves"]
MAX_TITLES = 20


class WorkSource(Protocol):
    """The state of `ApiBase` that says what runs."""

    _status_lock: threading.Lock
    _uninstalling: set[int]
    _removing: set[int]
    _web_media_jobs: dict[int, dict[str, object]]
    _mod_jobs: dict[int, dict[str, object]]
    _library_imports_running: set[int]
    _archive_install_status: dict[str, object]
    _archive_install_game_id: int | None
    _tool_lock: threading.Lock
    _tool_status: dict[int, dict[str, object]]
    _saves_busy_lock: threading.Lock
    _saves_busy: set[int]
    _saves_writing: set[int]
    _auto_backups: dict[int, threading.Event]
    _move_queue_lock: threading.Lock
    _move_queue: MoveQueue | None
    _save_backup_mover: SaveBackupMover
    _download_queue: DownloadQueue

    def _tracked_games(self) -> list[int]: ...


@dataclass(frozen=True)
class WorkItem:
    kind: WorkKind
    count: int
    # Only for `files`.
    job: str = ""
    game_ids: tuple[int, ...] = ()
    titles: tuple[str, ...] = ()
    # Only for `download`: how many lose what they have when wLib quits.
    restarts: int = 0


@dataclass
class FileJobs:
    """Jobs that change game files, save folders or the library."""

    # Each job with the games it works on. A job without a known game (a new
    # game's install, the move of all save backups) counts with no id.
    jobs: dict[FileJob, tuple[int, ...]] = field(default_factory=dict)
    importing: bool = False

    def __bool__(self) -> bool:
        return bool(self.jobs)


def file_jobs(api: WorkSource) -> FileJobs:
    result = FileJobs()

    def add(job: FileJob, ids: Iterable[int], *, running: bool = False) -> None:
        found = {*result.jobs.get(job, ()), *ids}
        if found or running:
            result.jobs[job] = tuple(sorted(found))

    with api._status_lock:
        add("uninstall", {*api._uninstalling, *api._removing})
        add("tool", {*api._web_media_jobs, *api._mod_jobs})
        result.importing = bool(api._library_imports_running)
        installing = api._archive_install_status.get("running") is True
        install_id = api._archive_install_game_id
    if installing:
        add("install", () if install_id is None else (install_id,), running=True)
    with api._tool_lock:
        add("tool", api._tool_status)
    with api._saves_busy_lock:
        add("saves", {*api._saves_busy, *api._saves_writing, *api._auto_backups})
    with api._move_queue_lock:
        moves = api._move_queue
    if moves is not None:
        add("move", moves.active_ids("move"))
        add("copy", moves.active_ids("copy"))
    if api._save_backup_mover.moving():
        add("saves", (), running=True)
    return result


def running_work(api: WorkSource) -> list[WorkItem]:
    """Work that quitting would stop. Empty when wLib can quit at once."""
    from core import ui_events
    from core.downloads.queue import starts_over

    work: list[WorkItem] = []
    downloads = api._download_queue.unfinished_work()
    if downloads:
        work.append(
            WorkItem(
                "download",
                len(downloads),
                titles=tuple(job.title for job in downloads),
                restarts=sum(1 for job in downloads if starts_over(job)),
            )
        )
    files = file_jobs(api)
    for job, ids in files.jobs.items():
        work.append(WorkItem("files", max(1, len(ids)), job, ids))
    if files.importing:
        work.append(WorkItem("import", 1))
    games = api._tracked_games()
    if games:
        work.append(WorkItem("game", len(games), game_ids=tuple(games)))
    if ui_events.ui_busy():
        work.append(WorkItem("ui", 1))
    return work


def work_payload(work: Sequence[WorkItem]) -> list[dict[str, object]]:
    """The items as the page gets them, with game titles."""
    from core.database import get_game

    def title(game_id: int) -> str:
        try:
            game = get_game(game_id)
        except Exception:
            return ""
        return str((game or {}).get("title") or "")

    payload: list[dict[str, object]] = []
    for item in work:
        titles = item.titles[:MAX_TITLES] or tuple(
            title(game_id) for game_id in item.game_ids[:MAX_TITLES]
        )
        payload.append(
            {
                "kind": item.kind,
                "job": item.job,
                "count": item.count,
                "titles": [text for text in titles if text],
                "restarts": item.restarts,
            }
        )
    return payload
