# SPDX-License-Identifier: GPL-3.0-or-later
"""No sleep while a download runs (change close-to-tray, design D10).

Only the sleep of an idle computer is held back: the screen still turns off,
and the user can still choose Sleep or close the lid. Every service ends the
hold by itself when the wLib process dies.
"""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable, Sequence
from typing import Protocol, cast, final

from core.host_platform import (
    host_command,
    host_tool_env,
    host_which,
    is_linux,
    is_windows,
)
from core.i18n import t

KEEP_AWAKE_SETTING = "keep_awake_downloads"
# Battery power and the end of a download that the queue did not report.
RECHECK_SECONDS = 30.0


class Service(Protocol):
    name: str

    def hold(self, reason: str) -> bool:
        """False when this system does not have the service."""
        ...

    def release(self) -> None: ...


@final
class _DBusService:
    """An inhibit call on one kept session bus connection."""

    def __init__(
        self,
        name: str,
        address: tuple[str, str, str],
        release_method: str,
        *,
        gnome: bool = False,
    ) -> None:
        self.name = name
        self._address = address
        self._release_method = release_method
        self._gnome = gnome
        self._cookie: int | None = None

    def _call(self, method: str, arguments: Sequence[object]) -> list[object] | None:
        from PyQt6.QtDBus import QDBusConnection, QDBusMessage

        # One connection for the whole process: the hold lives as long as it.
        bus = QDBusConnection.connectToBus(
            QDBusConnection.BusType.SessionBus, "wlib-keep-awake"
        )
        if not bus.isConnected():
            return None
        service, path, interface = self._address
        message = QDBusMessage.createMethodCall(service, path, interface, method)
        message.setArguments(list(arguments))
        reply = bus.call(message, timeout=5000)
        if reply.type() != QDBusMessage.MessageType.ReplyMessage:
            return None
        return cast(list[object], reply.arguments())

    def hold(self, reason: str) -> bool:
        arguments: list[object] = (
            # 4: the session must not be suspended for being idle.
            ["wLib", _uint(0), reason, _uint(4)] if self._gnome else ["wLib", reason]
        )
        reply = self._call("Inhibit", arguments)  # i18n-ignore: a method of the system
        if not reply or not isinstance(reply[0], int):
            return False
        self._cookie = reply[0]
        return True

    def release(self) -> None:
        cookie, self._cookie = self._cookie, None
        if cookie is not None:
            _ = self._call(self._release_method, [_uint(cookie)])


def _uint(value: int) -> object:
    from PyQt6.QtCore import QMetaType, QVariant

    variant = QVariant(value)
    _ = variant.convert(QMetaType(cast(int, QMetaType.Type.UInt.value)))
    return variant


@final
class _SystemdInhibit:
    """The last try. `cat` ends when wLib's end of the pipe closes, so the
    hold also ends with a killed wLib."""

    name = "systemd-inhibit"

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None

    def hold(self, reason: str) -> bool:
        tool = host_which("systemd-inhibit")
        if not tool:
            return False
        process = subprocess.Popen(
            host_command([tool, "--what=idle", "--who=wLib", f"--why={reason}", "cat"]),
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=host_tool_env(),
        )
        try:
            _ = process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self._process = process
            return True
        if process.stdin is not None:
            process.stdin.close()
        return False

    def release(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.stdin is not None:
            process.stdin.close()
        try:
            _ = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


@final
class _PowerRequest:
    """Windows. The request belongs to the process, not to a thread."""

    name = "PowerSetRequest"

    def __init__(self) -> None:
        self._handle: int | None = None

    @staticmethod
    def _kernel32() -> object:
        import ctypes

        # Windows-only stdlib symbols are absent from Linux type-checking stubs.
        load_dll = cast(type[ctypes.CDLL], getattr(ctypes, "WinDLL"))
        return load_dll("kernel32")

    def hold(self, reason: str) -> bool:
        import ctypes
        from ctypes import wintypes

        class ReasonContext(ctypes.Structure):
            _fields_ = [  # pyright: ignore[reportUnannotatedClassAttribute]
                ("Version", wintypes.ULONG),
                ("Flags", wintypes.DWORD),
                ("SimpleReasonString", wintypes.LPWSTR),
            ]

        kernel32 = cast(ctypes.CDLL, self._kernel32())
        create = kernel32.PowerCreateRequest
        create.restype = wintypes.HANDLE
        create.argtypes = [ctypes.POINTER(ReasonContext)]
        # Version 0, flag 1: a simple string.
        context = ReasonContext(0, 1, f"wLib: {reason}")
        handle = cast(int | None, create(ctypes.byref(context)))
        if not handle or handle == ctypes.c_void_p(-1).value:
            return False
        # 1: PowerRequestSystemRequired.
        if not self._request(kernel32.PowerSetRequest, handle):
            self._close(handle)
            return False
        self._handle = handle
        return True

    @staticmethod
    def _request(function: object, handle: int) -> bool:
        import ctypes
        from ctypes import wintypes

        call = cast("ctypes._NamedFuncPointer", function)  # pyright: ignore[reportPrivateUsage]
        call.restype = wintypes.BOOL
        call.argtypes = [wintypes.HANDLE, ctypes.c_int]
        return bool(cast(int, call(handle, 1)))

    def _close(self, handle: int) -> None:
        import ctypes
        from ctypes import wintypes

        close = cast(ctypes.CDLL, self._kernel32()).CloseHandle
        close.argtypes = [wintypes.HANDLE]
        _ = cast(int, close(handle))

    def release(self) -> None:
        import ctypes

        handle, self._handle = self._handle, None
        if handle is not None:
            kernel32 = cast(ctypes.CDLL, self._kernel32())
            _ = self._request(kernel32.PowerClearRequest, handle)
            self._close(handle)


def system_services() -> list[Service]:
    if is_windows():
        return [_PowerRequest()]
    if not is_linux():
        return []
    freedesktop = "org.freedesktop.PowerManagement"
    gnome = "org.gnome.SessionManager"
    return [
        _DBusService(
            freedesktop,
            (
                freedesktop,
                "/org/freedesktop/PowerManagement/Inhibit",
                f"{freedesktop}.Inhibit",
            ),
            "UnInhibit",
        ),
        _DBusService(
            gnome,
            (gnome, "/org/gnome/SessionManager", gnome),
            "Uninhibit",  # i18n-ignore: a method of the system
            gnome=True,
        ),
        _SystemdInhibit(),
    ]


@final
class KeepAwake:
    """Holds the first service that works."""

    def __init__(self, services: Sequence[Service] | None = None) -> None:
        self._services = system_services() if services is None else list(services)
        self._held: Service | None = None
        # A download asks again every 30 seconds; each problem is logged once.
        self._told = False
        self._failed: set[str] = set()

    @property
    def held(self) -> bool:
        return self._held is not None

    def hold(self) -> bool:
        if self._held is not None:
            return True
        # Plain text: D-Bus refuses a message, which is not exactly a `str`.
        reason = t("common.message.downloading")
        for service in self._services:
            try:
                if service.hold(reason):
                    self._held = service
                    print(f"[wLib] Keeping the computer awake ({service.name}).")
                    return True
            except Exception as exc:
                if service.name not in self._failed:
                    self._failed.add(service.name)
                    print(f"[wLib] {service.name} failed: {type(exc).__name__}: {exc}")
        if not self._told:
            self._told = True
            print("[wLib] This desktop has no service to keep the computer awake.")
        return False

    def release(self) -> None:
        service, self._held = self._held, None
        if service is None:
            return
        try:
            service.release()
            print("[wLib] The computer may sleep again.")
        except Exception as exc:
            print(f"[wLib] {service.name} failed: {type(exc).__name__}: {exc}")


@final
class DownloadKeepAwake:
    """Holds while the setting is on, a download runs and there is mains power.

    One daemon thread does all calls: D-Bus can take seconds. It runs only
    while the setting is on.
    """

    def __init__(
        self,
        enabled: Callable[[], bool],
        downloading: Callable[[], bool],
        on_battery: Callable[[], bool | None],
        keep: KeepAwake | None = None,
        *,
        run_thread: bool = True,
    ) -> None:
        self._enabled = enabled
        self._downloading = downloading
        self._on_battery = on_battery
        self._keep = keep or KeepAwake()
        self._run_thread = run_thread
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._stopped = False
        self._on = False
        self._busy = False

    def setting_changed(self) -> None:
        self._on = self._enabled()
        self.update()

    def update(self) -> None:
        """Something changed; returns at once."""
        with self._lock:
            if self._stopped or not (self._on or self._thread is not None):
                return
            if self._thread is None and self._run_thread:
                self._thread = threading.Thread(
                    target=self._watch, name="wlib-keep-awake", daemon=True
                )
                self._thread.start()
        self._wake.set()

    def check(self) -> None:
        self._busy = not self._stopped and self._on and self._downloading()
        if self._busy and self._on_battery() is not True:
            _ = self._keep.hold()
        else:
            self._keep.release()

    def _watch(self) -> None:
        while True:
            self._wake.clear()
            try:
                self.check()
            except Exception as exc:
                print(f"[wLib] Keep awake failed: {type(exc).__name__}: {exc}")
                self._keep.release()
            with self._lock:
                if self._stopped or not self._on:
                    self._thread = None
                    return
            # Only a battery change needs a recheck; the queue reports the rest.
            _ = self._wake.wait(RECHECK_SECONDS if self._busy else None)

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            thread = self._thread
        self._wake.set()
        if thread is not None:
            thread.join(timeout=5)
        else:
            self._keep.release()
