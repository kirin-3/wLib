# SPDX-License-Identifier: GPL-3.0-or-later
"""Choose GPU or software rendering for wLib's own window, and keep the crash guard.

The choice is made in Python before Qt starts, the same way in every build
(Linux release launcher, Windows build, run from source):

1. The user's environment asks for software rendering: software ("environment").
2. The Linux release launcher chose software: software ("launcher:<reason>").
3. The Graphics rendering setting is Software: software ("fallback" after an
   automatic switch, otherwise "setting").
4. Otherwise: the GPU, as Qt chooses ("automatic").

The crash guard is a small JSON file in the data folder. main.py writes it right
before the window renderer starts with the GPU and removes it after the window
closed. A start that finds it records a GPU failure. A Qt message handler adds
GPU failure messages to it, so a failure that does not crash still counts.
After the page has loaded and run for STABLE_AFTER_SECONDS, the guard is
marked stable: a stable guard without a message (left by a power cut, a hard
reset or a killed process) is removed without a fallback.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TextIO, cast

from core.host_platform import WLIB_OWNED_ENV, mark_wlib_owned

GUARD_FILE_NAME = ".gpu_crash_guard"

# Settings rows (device-local: never in a library export or a sync file).
GRAPHICS_RENDERING_SETTING = "graphics_rendering"
GRAPHICS_FALLBACK_SETTING = "graphics_fallback"
RENDERING_AUTO = "auto"
RENDERING_SOFTWARE = "software"
RENDERING_CHOICES = (RENDERING_AUTO, RENDERING_SOFTWARE)

MODE_GPU = "gpu"
MODE_SOFTWARE = "software"

# The release launcher exports this with its reason when it chose software.
LAUNCHER_REASON_ENV = "WLIB_GPU_REASON"

# Qt and Qt WebEngine messages that say the GPU context or GPU buffers could
# not be made. Only these count: a broad pattern would switch a working GPU to
# software after a harmless warning.
GPU_FAILURE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"Failed to create GBM buffer",  # i18n-ignore: words of Qt
        r"Failed to create (an )?OpenGL context",  # i18n-ignore: words of Qt
        r"Failed to initialize graphics backend",  # i18n-ignore: words of Qt
        r"Failed to create QRhi",  # i18n-ignore: words of Qt
        r"Failed to get a QRhi",  # i18n-ignore: words of Qt
        r"Failed to create RHI",  # i18n-ignore: words of Qt
        r"D3D11 smoke test",  # i18n-ignore: words of Qt
    )
)

# GPU failures this guard is for happen while the renderer starts. After the
# page has loaded and run this long without a GPU message, the guard is marked
# stable, so a later power cut or kill does not switch to software for good.
STABLE_AFTER_SECONDS = 60.0

# At most this many messages are kept in the guard file.
MAX_GUARD_MESSAGES = 5
# A message longer than this is cut before it is stored.
MAX_MESSAGE_LENGTH = 500


@dataclass(frozen=True)
class RenderDecision:
    mode: str
    reason: str
    detail: str = ""
    # For reason "fallback": when wLib switched to software (ISO time, UTC).
    fallback_at: str = ""

    @property
    def software(self) -> bool:
        return self.mode == MODE_SOFTWARE


@dataclass
class GuardRecord:
    pid: int | None
    started_at: str
    messages: list[str] = field(default_factory=list)
    legacy: bool = False
    # The page loaded and the renderer ran for STABLE_AFTER_SECONDS: a guard
    # left after that (power cut, hard reset, killed process) is not a GPU
    # failure unless it holds a GPU message.
    stable: bool = False

    @property
    def means_gpu_failure(self) -> bool:
        return bool(self.messages) or not self.stable


def guard_path(data_dir: str) -> str:
    return os.path.join(data_dir, GUARD_FILE_NAME)


def is_gpu_failure_message(message: str) -> bool:
    return any(pattern.search(message) for pattern in GPU_FAILURE_PATTERNS)


def normalize_rendering_setting(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in RENDERING_CHOICES else RENDERING_AUTO


def wlib_owned_names(environ: Mapping[str, str]) -> set[str]:
    return {
        name.strip()
        for name in environ.get(WLIB_OWNED_ENV, "").split(",")
        if name.strip()
    }


def _environment_reason(environ: Mapping[str, str]) -> str:
    if environ.get("LIBGL_ALWAYS_SOFTWARE", "").strip() == "1":
        return "LIBGL_ALWAYS_SOFTWARE=1"
    gallium = environ.get("GALLIUM_DRIVER", "").strip().lower()
    if gallium in ("llvmpipe", "softpipe"):
        return f"GALLIUM_DRIVER={gallium}"
    backend = environ.get("QT_QUICK_BACKEND", "").strip().lower()
    if backend in ("software", "softwarecontext") and (
        "QT_QUICK_BACKEND" not in wlib_owned_names(environ)
    ):
        return f"QT_QUICK_BACKEND={backend}"
    return ""


def decide_render_mode(
    environ: Mapping[str, str], setting: object, fallback: object = None
) -> RenderDecision:
    """Return the rendering mode for this start (see the module docstring)."""
    forced = _environment_reason(environ)
    if forced:
        return RenderDecision(MODE_SOFTWARE, "environment", forced)
    launcher_reason = environ.get(LAUNCHER_REASON_ENV, "").strip()
    if launcher_reason and "QT_QUICK_BACKEND" in wlib_owned_names(environ):
        return RenderDecision(
            MODE_SOFTWARE, f"launcher:{launcher_reason}", launcher_reason
        )
    if normalize_rendering_setting(setting) == RENDERING_SOFTWARE:
        record = parse_fallback(fallback)
        if record is not None:
            return RenderDecision(
                MODE_SOFTWARE,
                "fallback",
                str(record.get("message") or ""),
                record["at"],
            )
        return RenderDecision(MODE_SOFTWARE, "setting")
    return RenderDecision(MODE_GPU, "automatic")


def apply_render_decision(
    environ: MutableMapping[str, str], decision: RenderDecision
) -> None:
    """Set the Qt variables for `decision` in `environ`.

    Software chosen by wLib sets QT_QUICK_BACKEND=software and marks it as
    wLib-owned, so host programs and games do not get it. Qt WebEngine turns a
    software Qt Quick backend into --disable-gpu for the page too. The GPU
    mode removes a QT_QUICK_BACKEND that wLib set; the user's own value stays.
    """
    owned = "QT_QUICK_BACKEND" in wlib_owned_names(environ)
    if decision.software:
        if decision.reason == "environment":
            return
        environ["QT_QUICK_BACKEND"] = "software"
        mark_wlib_owned(environ, "QT_QUICK_BACKEND")
        return
    if owned:
        _ = environ.pop("QT_QUICK_BACKEND", None)


def parse_fallback(value: object) -> dict[str, str] | None:
    """Read the stored graphics_fallback value; None when there is none."""
    if isinstance(value, Mapping):
        raw = cast(Mapping[object, object], value)
    else:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            loaded = cast(object, json.loads(text))
        except ValueError:
            return None
        if not isinstance(loaded, dict):
            return None
        raw = cast(dict[object, object], loaded)
    at = str(raw.get("at") or "").strip()
    if not at:
        return None
    reason = str(raw.get("reason") or "crash").strip() or "crash"
    message = str(raw.get("message") or "")
    return {"at": at, "reason": reason, "message": message}


def fallback_from_guard(
    record: GuardRecord, now: datetime | None = None
) -> dict[str, str]:
    """The graphics_fallback value for a guard found from an earlier run."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    return {
        "at": moment.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "reason": "qt-message" if record.messages else "crash",
        "message": record.messages[0] if record.messages else "",
    }


def read_guard(path: str) -> GuardRecord | None:
    """Read the guard file. None when there is none.

    A file that cannot be read as JSON (the old launcher wrote a bare PID, or a
    write was cut off by a crash) still counts as a guard.
    """
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except FileNotFoundError:
        return None
    except OSError:
        return GuardRecord(pid=None, started_at="", legacy=True)
    try:
        loaded = cast(object, json.loads(text))
    except ValueError:
        loaded = None
    if not isinstance(loaded, dict):
        first = text.strip().splitlines()[0].strip() if text.strip() else ""
        return GuardRecord(
            pid=int(first) if first.isdigit() else None, started_at="", legacy=True
        )
    data = cast(dict[str, object], loaded)
    pid = data.get("pid")
    raw_messages = data.get("messages")
    messages = (
        [str(item) for item in cast(list[object], raw_messages)]
        if isinstance(raw_messages, list)
        else []
    )
    return GuardRecord(
        pid=pid if isinstance(pid, int) and not isinstance(pid, bool) else None,
        started_at=str(data.get("started_at") or ""),
        messages=messages,
        stable=data.get("stable") is True,
    )


def _write_guard(path: str, record: GuardRecord) -> None:
    payload: dict[str, object] = {
        "pid": record.pid,
        "started_at": record.started_at,
        "messages": record.messages,
    }
    if record.stable:
        payload["stable"] = True
    temp = f"{path}.{os.getpid()}.tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def arm_guard(
    path: str, *, pid: int | None = None, now: datetime | None = None
) -> None:
    """Write the guard right before the window renderer starts with the GPU."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    _write_guard(
        path,
        GuardRecord(
            pid=os.getpid() if pid is None else pid,
            started_at=moment.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        ),
    )


_append_lock = threading.Lock()


def record_guard_message(path: str, message: str) -> bool:
    """Add a GPU failure message to an armed guard. False when none is armed."""
    with _append_lock:
        record = read_guard(path)
        if record is None:
            return False
        if record.legacy:
            record = GuardRecord(pid=record.pid, started_at="", stable=record.stable)
        text = message.strip()[:MAX_MESSAGE_LENGTH]
        if (
            text
            and text not in record.messages
            and len(record.messages) < MAX_GUARD_MESSAGES
        ):
            record.messages.append(text)
            _write_guard(path, record)
        return True


def mark_guard_stable(path: str, pid: int | None = None) -> bool:
    """Mark this process's armed guard as stable (see STABLE_AFTER_SECONDS).

    Only a JSON guard written by process `pid` (default: this one) changes.
    Returns True when the guard is now stable.
    """
    owner = os.getpid() if pid is None else pid
    with _append_lock:
        record = read_guard(path)
        if record is None or record.legacy or record.pid != owner:
            return False
        if not record.stable:
            record.stable = True
            _write_guard(path, record)
        return True


def disarm_guard(path: str) -> bool:
    """Remove the guard after the window closed. Keep it when it holds a message.

    Returns True when the guard is gone, False when it stays for the next start.
    """
    with _append_lock:
        record = read_guard(path)
        if record is None:
            return True
        if record.messages:
            return False
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return True


def last_run_failed(data_dir: str) -> bool:
    """Whether this start will find that the GPU renderer failed, and say so."""
    record = read_guard(guard_path(data_dir))
    return record is not None and record.means_gpu_failure


def take_guard(path: str) -> GuardRecord | None:
    """Read and remove a guard left by an earlier run. None when there is none."""
    record = read_guard(path)
    if record is None:
        return None
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    return record


MessageFormatter = Callable[[object, object, str], str]


def make_qt_message_handler(
    path: str,
    formatter: MessageFormatter,
    stream: TextIO | None = None,
    on_gpu_failure: Callable[[str], None] | None = None,
) -> Callable[[object, object, str | None], None]:
    """Build a Qt message handler that keeps Qt's log output.

    Each message goes to stderr in Qt's own format (`formatter` is
    QtCore.qFormatLogMessage), as Qt's default handler writes it. A GPU failure
    message is also added to the guard file. A fatal message aborts right after
    the handler returns, so the guard file must be written first.
    """

    def handler(message_type: object, context: object, message: str | None) -> None:
        text = message or ""
        try:
            line = formatter(message_type, context, text)
        except Exception:
            line = text
        out = stream if stream is not None else sys.stderr
        try:
            _ = out.write(line + "\n")
            _ = out.flush()
        except Exception:
            pass
        if not is_gpu_failure_message(text):
            return
        try:
            _ = record_guard_message(path, text)
        except OSError:
            pass
        if on_gpu_failure is not None:
            try:
                on_gpu_failure(text)
            except Exception:
                pass

    return handler
