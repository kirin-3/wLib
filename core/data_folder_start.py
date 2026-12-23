# SPDX-License-Identifier: GPL-3.0-or-later
"""The data folder step at the start of wLib, when there is something to do.

`main.py` calls `run()` before the rest of wLib is imported, when a change of
the folder is waiting, the chosen folder is missing, or the Windows
MSI left a wish. It returns when wLib can start normally in this process. After
a window it starts wLib again instead, because pywebview sets up Qt itself.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from typing import IO, NoReturn, cast

from core import data_folder as df
from core.data_folder_check import (
    FolderPlan,
    FolderRefused,
    is_memory_folder,
    is_network_folder,
    validate_data_folder,
)
from core.data_folder_move import (
    FAILURES,
    DataMove,
    MoveCancelled,
    MoveError,
    Step,
    check_library,
    end_record as _end,
    resolve_interrupted as resolve_interrupted,
    undo,
)
from core.host_platform import data_dir_override, get_base_data_dir, is_windows
from core.instance_lock import (
    DATA_USE_LOCK_FILE,
    acquire_instance_lock,
    lock_file,
    wait_for_previous_instance,
)

# The old wLib finishes a last sync after its window closed.
OLD_INSTANCE_WAIT_SECONDS = 90.0
MSG_RUNNER = "A game that was started from Steam is running. Close it, then try again."
MSI_VALUE = "RequestedDataFolder"
MSI_KEY = r"Software\wLib\wLib"


# ── Process helpers ──────────────────────────────────────────────────────


def _restart() -> NoReturn:
    """Start wLib again and end this process. The locks must be free."""
    from core.app_update import restart_command, spawn_detached

    try:
        _ = spawn_detached(restart_command(os.getpid()))
    except OSError as exc:
        _tell("wLib could not start again", f"Start wLib yourself. ({exc})")
        raise SystemExit(1) from exc
    raise SystemExit(0)


def _tell(title: str, text: str) -> None:
    print(f"[wLib] {title}: {text}")
    try:
        from core import data_folder_ui

        data_folder_ui.show_message(title, text)
    except ImportError as exc:
        print(f"[wLib] Could not show a window: {exc}")


def _use_lock(base: str) -> IO[bytes] | None:
    """The lock that a move needs alone; None when someone else has it."""
    return lock_file(os.path.join(base, DATA_USE_LOCK_FILE))


def _runner_active(base: str) -> bool:
    """True when the lock is held by runners only, not by a move."""
    if is_windows():
        return False
    shared = lock_file(os.path.join(base, DATA_USE_LOCK_FILE), shared=True)
    if shared is None:
        return False
    shared.close()
    return True


def runner_problem(base: str) -> str:
    """Why a move cannot start now because of a Steam runner, or ""."""
    try:
        lock = _use_lock(base)
    except OSError as exc:
        return f"wLib cannot write to {base}: {exc.strerror or exc}."
    if lock is None:
        return MSG_RUNNER
    lock.close()
    return ""


def _wait_for_instance_lock(
    folder: str,
    timeout: float = OLD_INSTANCE_WAIT_SECONDS,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> IO[bytes]:
    deadline = clock() + timeout
    while True:
        lock = acquire_instance_lock(folder)
        if lock is not None:
            return lock
        if clock() >= deadline:
            raise MoveError(
                f"Another wLib still uses {folder}. Close it, then try again."
            )
        sleep(0.25)


# ── A change that the user confirmed ─────────────────────────────────────


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, OSError):
        name = cast(object, exc.filename)
        where = f" ({name})" if isinstance(name, str) else ""
        return f"{exc.strerror or exc}{where}."
    return str(exc) or type(exc).__name__


def _forget_request(base: str) -> None:
    """A change that cannot be stored must not run again at each start. This
    needs no free space."""
    record = df.read_record(base)
    if record is not None and record.state == "requested":
        with suppress(OSError):
            df.remove_record(base)


def _use_library(base: str, record: df.MoveRecord) -> None:
    """Switch to the library in the chosen folder. Nothing is copied."""
    problem = check_library(record.target)
    if problem:
        raise MoveError(problem)
    df.write_choice(base, record.target)
    _end(base, record, "used")


def perform_move(base: str, move: DataMove) -> str:
    """Run the move and store how it ended. Never raises. Returns the text for
    the user when it could not be stored, for example on a full drive."""
    try:
        move.run()
        return ""
    except MoveCancelled:
        result, error = "cancelled", ""
    except (MoveError, *FAILURES) as exc:
        result, error = "failed", _error_text(exc)
    except Exception as exc:
        result, error = "failed", f"Unexpected error: {exc}"
    finally:
        move.release()
    print(f"[wLib] The data folder was not moved: {error or 'cancelled'}")
    record = move.record
    if df.read_choice(base).token == record.token:
        # Only the record after the switch failed: the new folder is in use.
        with suppress(OSError):
            _end(base, record, "done", state="moved")
        return ""
    move.show_undo()
    done = False
    try:
        # What stays is looked at again, and named, after the start.
        left = undo(base, record)
        done = left.reached and not left.count
    except (MoveError, *FAILURES) as exc:
        print(f"[wLib] Could not remove the partial copy: {exc}")
    try:
        _end(
            base,
            record,
            cast(df.MoveResult, result),
            error,
            state="ended" if done or record.state == "requested" else "undo",
        )
    except OSError as exc:
        print(f"[wLib] Could not store how the move ended: {exc}")
        _forget_request(base)
        return error or "The move was cancelled."
    return ""


def _move(base: str, record: df.MoveRecord) -> str:
    problems: list[str] = []

    def make(on_progress: Callable[[Step, int, int], None]) -> DataMove:
        return DataMove(base, record, on_progress=on_progress)

    try:
        from core import data_folder_ui

        data_folder_ui.run_with_progress(
            record.target,
            make,
            lambda move: problems.append(perform_move(base, move)),
        )
    except ImportError as exc:
        print(f"[wLib] Could not show the progress: {exc}")
        problems.append(perform_move(base, make(lambda _step, _done, _total: None)))
    return "".join(problems)


def _folder_changed(record: df.MoveRecord) -> str:
    """Time passed since the check in Settings: look at the drive again."""
    if is_network_folder(record.target) or is_memory_folder(record.target):
        return f"{record.target} is not on a drive of this computer any more."
    return ""


def _handle_record(base: str, record: df.MoveRecord, argv: list[str]) -> None:
    """Do the change, or say that another process does it now."""
    lock = _use_lock(base)
    if lock is None:
        if _runner_active(base):
            # Only runners hold the lock, so no move works on it now.
            if record.state == "requested":
                _end(base, record, "failed", MSG_RUNNER)
            else:
                resolve_interrupted(base, record)
            return
        _tell("wLib is moving its data", df.MSG_MOVING)
        raise SystemExit(1)
    held = [lock]
    restart = False
    problem = ""
    try:
        current = df.read_record(base)
        if current is None or current.state not in ("requested", "moving"):
            return  # Another process just did it.
        record = current
        if record.state == "moving":
            resolve_interrupted(base, record)
            return
        try:
            wait_for_previous_instance(argv)
            held.append(_wait_for_instance_lock(record.source))
            problem = _folder_changed(record)
            if problem:
                raise MoveError(problem)
            if record.action == "use":
                if not df.same_path(record.source, record.target):
                    held.append(_wait_for_instance_lock(record.target, 5.0))
                _use_library(base, record)
                return
        except (MoveError, *FAILURES) as exc:
            _end(base, record, "failed", _error_text(exc))
            return
        restart = True
        problem = _move(base, record)
    finally:
        for item in reversed(held):
            item.close()
        df.forget_choices()
    if problem:
        _tell("The data folder was not changed", problem)
        left = df.read_record(base)
        if left is not None and left.state == "requested":
            raise SystemExit(1)  # The next start would only try it again.
    if restart:
        _restart()


# ── A folder that cannot be used ─────────────────────────────────────────


def _start_library(base: str, plan: FolderPlan) -> None:
    """Use the folder that the user confirmed: its library, or a new one."""
    lock = _use_lock(base)
    if lock is None:
        raise MoveError(MSG_RUNNER if _runner_active(base) else df.MSG_MOVING)
    try:
        created = not os.path.isdir(plan.target)
        os.makedirs(plan.target, mode=0o700, exist_ok=True)
        if plan.action == "new":
            path = os.path.join(plan.target, df.DATABASE_FILE)
            # An empty file is a new SQLite database.
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.fsync(handle)
            finally:
                os.close(handle)
            df.sync_folder(plan.target)
        df.write_choice(base, plan.target, created=created)
    finally:
        lock.close()


def _confirm(plan: FolderPlan, missing: str) -> bool:
    from core import data_folder_ui

    exposed = (
        "\n\nOther users of this computer may be able to read the files there, "
        + "also saved logins."
        if plan.exposed
        else ""
    )
    if plan.action == "use":
        return data_folder_ui.ask(
            "Use this library?",
            f"There is a wLib library in {plan.target}. wLib uses it as it is."
            + exposed,
            "Use this library",
            "Cancel",
        )
    old = (
        f"\n\nYour library in {missing} stays there. wLib does not use it until you "
        + "choose that folder again."
        if missing
        else ""
    )
    return data_folder_ui.ask(
        "Start with a new library?",
        f"wLib starts with an empty library in {plan.target}." + old + exposed,
        "Start a new library",
        "Cancel",
    )


def _choose(
    base: str,
    title: str,
    text: str,
    folder: str,
    *,
    missing: str = "",
    error: str = "",
    solved: Callable[[], bool] | None = None,
) -> NoReturn:
    """Ask until there is a folder with a library, then start wLib again."""
    from core import data_folder_ui

    while True:
        answer = data_folder_ui.ask_folder(
            title, text, folder, error=error, retry=solved is not None
        )
        error = ""
        if answer == "quit":
            raise SystemExit(1)
        if answer == "retry":
            df.forget_choices()
            if solved is not None and solved():
                _restart()
            error = "The folder is still not available."
            continue
        if answer == "default":
            raw = base
        else:
            raw = data_folder_ui.pick_folder(os.path.expanduser("~"))
            if not raw:
                continue
        try:
            plan = validate_data_folder(raw, base=base, current="")
            if missing and df.same_path(plan.target, missing):
                raise FolderRefused(
                    "This is the missing folder. Connect its drive, then choose Retry."
                )
            if not _confirm(plan, missing):
                continue
            _start_library(base, plan)
        except (FolderRefused, MoveError) as exc:
            error = str(exc)
            continue
        except OSError as exc:
            error = _error_text(exc)
            continue
        _restart()


def _missing_folder(base: str, choice: df.Choice) -> NoReturn:
    def found() -> bool:
        now = df.read_choice(base)
        return not now.broken and (not now.path or not df.is_missing(now.path))

    if choice.broken:
        path = os.path.join(base, df.CHOICE_FILE)
        _choose(
            base,
            "wLib cannot find its data folder",
            "You chose a folder for wLib's data, but wLib cannot read the file that "
            + "names it. Your data is still in that folder. Choose the folder again.",
            path,
            solved=found,
        )
    _choose(
        base,
        "wLib's data folder is missing",
        "Your library is in this folder, and it is not available now. "
        + "If it is on a drive that is not connected, connect the drive and "
        + "choose Retry.",
        choice.path,
        missing=choice.path,
        solved=found,
    )


# ── The Windows MSI ──────────────────────────────────────────────────────


def read_msi_request() -> str:
    """The data folder that the user picked in the Windows setup, or ""."""
    if sys.platform != "win32":
        return ""
    import winreg  # pyright: ignore[reportUnreachable]

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MSI_KEY) as key:
            value, kind = winreg.QueryValueEx(key, MSI_VALUE)
    except OSError:
        return ""
    return value.strip() if kind == winreg.REG_SZ and isinstance(value, str) else ""


def _handle_msi_request(base: str, read: Callable[[], str] = read_msi_request) -> None:
    """A new user picked a folder in the setup. Settings has the word later:
    the value counts only while there is no library and no choice."""
    wanted = read()
    if not wanted or df.same_path(wanted, base):
        return
    title = "Choose wLib's data folder"
    text = "wLib cannot use the folder that you picked in the setup."
    try:
        plan = validate_data_folder(wanted, base=base, current="", create=True)
        if plan.action == "new":
            os.makedirs(base, exist_ok=True)
            _start_library(base, plan)
            return  # No window was shown, so this process can go on.
        text = "The folder that you picked in the setup already holds a library."
        if _confirm(plan, ""):
            os.makedirs(base, exist_ok=True)
            _start_library(base, plan)
            _restart()
        error = ""
    except (FolderRefused, MoveError) as exc:
        error = str(exc)
    except OSError as exc:
        error = _error_text(exc)
    os.makedirs(base, exist_ok=True)
    _choose(base, title, text, wanted, error=error)


# ── The step ─────────────────────────────────────────────────────────────


def run(argv: list[str]) -> None:
    """See the module text. Raises SystemExit when this process must end."""
    base = get_base_data_dir()
    record = df.read_record(base)
    if record is not None and record.state in ("requested", "moving"):
        try:
            _handle_record(base, record, argv)
        except OSError as exc:
            # The choice alone says which folder is in use, so wLib can start.
            print(f"[wLib] Could not work on the change of the data folder: {exc}")
            _forget_request(base)
        df.forget_choices()
    choice = df.current_choice(base)
    if choice.broken or (choice.path and df.is_missing(choice.path)):
        _missing_folder(base, choice)
    if is_windows() and not choice.path and df.is_missing(base):
        _handle_msi_request(base)


# Open until the runner ends; the kernel frees the lock then.
_runner_lock: IO[bytes] | None = None
RUNNER_LOCK_WAIT_SECONDS = 2.0


def prepare_runner(wait: float = RUNNER_LOCK_WAIT_SECONDS) -> str:
    """The step for a game that Steam starts: "" or why it cannot run now.

    Holds the shared lock until the process ends, so no move starts meanwhile.
    """
    global _runner_lock
    if data_dir_override():
        return ""
    base = get_base_data_dir()
    deadline = time.monotonic() + wait
    while True:
        try:
            _runner_lock = lock_file(
                os.path.join(base, DATA_USE_LOCK_FILE), shared=True
            )
        except OSError as exc:
            # A folder that wLib cannot write to has no move either.
            print(f"[wLib] Could not lock the data folder: {exc}")
            break
        if _runner_lock is not None:
            break
        # wLib holds the lock for a moment when it checks for runners.
        if time.monotonic() >= deadline:
            return f"{df.MSG_MOVING} Start the game again then."
        time.sleep(0.1)
    df.forget_choices()
    choice = df.current_choice(base)
    if choice.broken:
        return "wLib cannot read which folder holds its data."
    if choice.path and df.is_missing(choice.path):
        return f"wLib's data folder is not available: {choice.path}"
    return ""
