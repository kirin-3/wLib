# SPDX-License-Identifier: GPL-3.0-or-later
"""Gliding with the mouse wheel and the keyboard in wLib's own window.

Qt WebEngine reads the flag once, at its start. The Animations setting lives in
the page, so the page copies it into the device-local setting
``smooth_scrolling`` for the next start. A missing value means on. The system's
own "reduce motion" is read here at each start: on Linux the page never learns
about it, and on Windows only when it starts."""

from __future__ import annotations

import logging
from collections.abc import MutableMapping
from typing import TYPE_CHECKING, cast

from core import database
from core.host_platform import is_linux, is_windows

if TYPE_CHECKING:
    import ctypes

SMOOTH_SCROLLING_SETTING = "smooth_scrolling"
FLAGS_VARIABLE = "QTWEBENGINE_CHROMIUM_FLAGS"
SMOOTH_SCROLLING_FLAG = "--enable-smooth-scrolling"
_USER_FLAGS = (SMOOTH_SCROLLING_FLAG, "--disable-smooth-scrolling")
# Says that wLib set the flag, not the user. A restarted wLib and the built-in
# web player get a copy of this environment.
OWN_FLAG_VARIABLE = "WLIB_SMOOTH_SCROLLING"
# A desktop portal that does not answer must not hold up the start.
PORTAL_TIMEOUT_MS = 300


def _windows_animations_off() -> bool:
    """Settings, Accessibility, Visual effects: Animation effects."""
    import ctypes
    from ctypes import wintypes

    # Windows-only stdlib symbols are absent from Linux type-checking stubs.
    load_dll = cast("type[ctypes.CDLL]", getattr(ctypes, "WinDLL"))
    read = load_dll("user32").SystemParametersInfoW
    read.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    get_client_area_animation = 0x1042
    animations = wintypes.BOOL(True)
    done = cast(int, read(get_client_area_animation, 0, ctypes.byref(animations), 0))
    return bool(done) and not animations.value


def _portal_reduces_motion() -> bool:
    """The desktop's setting: GNOME and KDE tell it through the portal."""
    from PyQt6.QtDBus import QDBusConnection, QDBusMessage

    name = "wlib-reduced-motion"
    bus = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, name)
    try:
        if not bus.isConnected():
            return False
        message = QDBusMessage.createMethodCall(
            "org.freedesktop.portal.Desktop",
            "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Settings",
            "ReadOne",
        )
        message.setArguments(["org.freedesktop.appearance", "reduced-motion"])
        reply = bus.call(message, timeout=PORTAL_TIMEOUT_MS)
        if reply.type() != QDBusMessage.MessageType.ReplyMessage:
            return False  # no portal, or one that does not know this setting
        return cast(list[object], reply.arguments()) == [1]
    finally:
        QDBusConnection.disconnectFromBus(name)


def system_reduces_motion() -> bool:
    """Whether the system asks programs for less motion; False when unknown."""
    try:
        if is_windows():
            return _windows_animations_off()
        return is_linux() and _portal_reduces_motion()
    except Exception as exc:
        logging.getLogger(__name__).info("Could not read reduced motion: %s", exc)
        return False


def smooth_scrolling_wanted() -> bool:
    try:
        return database.get_setting(SMOOTH_SCROLLING_SETTING) != "false"
    except Exception:
        logging.getLogger(__name__).exception("Could not read the scrolling setting")
        return True


def remove_own_flag(environ: MutableMapping[str, str]) -> None:
    """Take wLib's flag out of an environment; a flag of the user stays."""
    if environ.pop(OWN_FLAG_VARIABLE, None) is None:
        return
    flags = [
        flag
        for flag in (environ.get(FLAGS_VARIABLE) or "").split()
        if flag != SMOOTH_SCROLLING_FLAG
    ]
    if flags:
        environ[FLAGS_VARIABLE] = " ".join(flags)
    else:
        _ = environ.pop(FLAGS_VARIABLE, None)


def add_smooth_scrolling_flag(environ: MutableMapping[str, str]) -> bool:
    """Let wLib's page glide, unless Animations are off, the system asks for less
    motion, or the user's flags decide."""
    remove_own_flag(environ)  # of the wLib that started this one
    flags = (environ.get(FLAGS_VARIABLE) or "").split()
    if any(flag in _USER_FLAGS for flag in flags):
        return False
    if not smooth_scrolling_wanted() or system_reduces_motion():
        return False
    environ[FLAGS_VARIABLE] = " ".join([*flags, SMOOTH_SCROLLING_FLAG])
    environ[OWN_FLAG_VARIABLE] = "1"
    return True
