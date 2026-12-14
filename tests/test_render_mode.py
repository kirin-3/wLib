# SPDX-License-Identifier: GPL-3.0-or-later
import io
import json
import os
from datetime import UTC, datetime

import pytest

from core import render_mode
from core.host_platform import WLIB_OWNED_ENV, host_open_env
from core.render_mode import (
    GuardRecord,
    RenderDecision,
    apply_render_decision,
    arm_guard,
    decide_render_mode,
    disarm_guard,
    fallback_from_guard,
    is_gpu_failure_message,
    make_qt_message_handler,
    parse_fallback,
    read_guard,
    record_guard_message,
    take_guard,
)

FALLBACK = json.dumps({"at": "2026-12-14T10:00:00Z", "reason": "crash", "message": ""})


# --- decide_render_mode (D4) ---


@pytest.mark.parametrize(
    ("environ", "detail"),
    [
        ({"LIBGL_ALWAYS_SOFTWARE": "1"}, "LIBGL_ALWAYS_SOFTWARE=1"),
        ({"GALLIUM_DRIVER": "llvmpipe"}, "GALLIUM_DRIVER=llvmpipe"),
        ({"GALLIUM_DRIVER": "softpipe"}, "GALLIUM_DRIVER=softpipe"),
        ({"QT_QUICK_BACKEND": "software"}, "QT_QUICK_BACKEND=software"),
    ],
)
def test_user_environment_forces_software_whatever_the_setting(environ, detail):
    for setting in ("auto", "software", ""):
        decision = decide_render_mode(environ, setting, None)
        assert decision == RenderDecision("software", "environment", detail)


def test_environment_wins_over_launcher_reason():
    environ = {
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "QT_QUICK_BACKEND": "software",
        WLIB_OWNED_ENV: "QT_QUICK_BACKEND",
        "WLIB_GPU_REASON": "glxinfo:software-renderer",
    }
    assert decide_render_mode(environ, "auto").reason == "environment"


def test_other_environment_values_do_not_force_software():
    environ = {
        "LIBGL_ALWAYS_SOFTWARE": "0",
        "GALLIUM_DRIVER": "radeonsi",
        "QT_QUICK_BACKEND": "rhi",
    }
    assert decide_render_mode(environ, "auto") == RenderDecision("gpu", "automatic")


def test_launcher_choice_uses_its_reason():
    environ = {
        "QT_QUICK_BACKEND": "software",
        WLIB_OWNED_ENV: "QT_QPA_PLATFORM,QT_QUICK_BACKEND",
        "WLIB_GPU_REASON": "fallback:software",
    }
    decision = decide_render_mode(environ, "auto")
    assert decision == RenderDecision(
        "software", "launcher:fallback:software", "fallback:software"
    )


def test_wlib_owned_backend_without_launcher_reason_is_not_a_user_choice():
    environ = {"QT_QUICK_BACKEND": "software", WLIB_OWNED_ENV: "QT_QUICK_BACKEND"}
    assert decide_render_mode(environ, "auto") == RenderDecision("gpu", "automatic")


def test_launcher_reason_without_owned_backend_is_ignored():
    assert decide_render_mode({"WLIB_GPU_REASON": "drm"}, "auto").mode == "gpu"


def test_setting_software_after_a_fallback():
    fallback = json.dumps(
        {
            "at": "2026-12-14T10:00:00Z",
            "reason": "qt-message",
            "message": "Failed to create RHI",
        }
    )
    assert decide_render_mode({}, "software", fallback) == RenderDecision(
        "software", "fallback", "Failed to create RHI", "2026-12-14T10:00:00Z"
    )


def test_setting_software_chosen_by_the_user():
    assert decide_render_mode({}, "software", None) == RenderDecision(
        "software", "setting"
    )
    assert decide_render_mode({}, "software", "") == RenderDecision(
        "software", "setting"
    )
    assert decide_render_mode({}, " Software ", "not json") == RenderDecision(
        "software", "setting"
    )


@pytest.mark.parametrize("setting", ["auto", "", None, "vulkan", "AUTO"])
def test_automatic_otherwise(setting):
    assert decide_render_mode({}, setting, FALLBACK) == RenderDecision(
        "gpu", "automatic"
    )


# --- apply_render_decision ---


def test_apply_software_sets_and_marks_the_backend():
    environ: dict[str, str] = {WLIB_OWNED_ENV: "QT_QPA_PLATFORM"}
    apply_render_decision(environ, RenderDecision("software", "fallback"))
    assert environ["QT_QUICK_BACKEND"] == "software"
    assert environ[WLIB_OWNED_ENV] == "QT_QPA_PLATFORM,QT_QUICK_BACKEND"
    # Host openers then drop it.
    assert "QT_QUICK_BACKEND" not in host_open_env(environ)


def test_apply_environment_choice_leaves_the_user_value():
    environ = {"QT_QUICK_BACKEND": "software"}
    apply_render_decision(
        environ, RenderDecision("software", "environment", "QT_QUICK_BACKEND=software")
    )
    assert environ == {"QT_QUICK_BACKEND": "software"}


def test_apply_gpu_removes_only_a_wlib_owned_backend():
    owned = {"QT_QUICK_BACKEND": "software", WLIB_OWNED_ENV: "QT_QUICK_BACKEND"}
    apply_render_decision(owned, RenderDecision("gpu", "automatic"))
    assert "QT_QUICK_BACKEND" not in owned
    user = {"QT_QUICK_BACKEND": "rhi"}
    apply_render_decision(user, RenderDecision("gpu", "automatic"))
    assert user == {"QT_QUICK_BACKEND": "rhi"}


# --- fallback values ---


def test_parse_fallback_accepts_json_and_mappings():
    assert parse_fallback(FALLBACK) == {
        "at": "2026-12-14T10:00:00Z",
        "reason": "crash",
        "message": "",
    }
    assert parse_fallback({"at": "x", "message": "m"}) == {
        "at": "x",
        "reason": "crash",
        "message": "m",
    }
    for empty in (None, "", "null", "[]", "{}", "not json", '{"reason": "crash"}'):
        assert parse_fallback(empty) is None


def test_fallback_from_guard_reasons():
    now = datetime(2026, 12, 14, 10, 0, 0, 123, tzinfo=UTC)
    crash = fallback_from_guard(GuardRecord(pid=1, started_at=""), now)
    assert crash == {"at": "2026-12-14T10:00:00Z", "reason": "crash", "message": ""}
    message = fallback_from_guard(
        GuardRecord(
            pid=1, started_at="", messages=["Failed to create GBM buffer", "b"]
        ),
        now,
    )
    assert message["reason"] == "qt-message"
    assert message["message"] == "Failed to create GBM buffer"


# --- guard file (D1) ---


def test_arm_writes_json_and_disarm_removes_it(tmp_path):
    path = str(tmp_path / ".gpu_crash_guard")
    arm_guard(path, pid=4321, now=datetime(2026, 12, 14, 9, 30, tzinfo=UTC))
    with open(path, encoding="utf-8") as handle:
        assert json.load(handle) == {
            "pid": 4321,
            "started_at": "2026-12-14T09:30:00Z",
            "messages": [],
        }
    record = read_guard(path)
    assert record == GuardRecord(pid=4321, started_at="2026-12-14T09:30:00Z")
    assert disarm_guard(path) is True
    assert not os.path.exists(path)
    # Nothing armed: still reported as gone.
    assert disarm_guard(path) is True


def test_guard_with_a_message_stays(tmp_path):
    path = str(tmp_path / ".gpu_crash_guard")
    arm_guard(path)
    assert record_guard_message(path, "  Failed to create OpenGL context  ") is True
    assert (
        record_guard_message(path, "Failed to create OpenGL context") is True
    )  # no duplicate
    assert disarm_guard(path) is False
    record = read_guard(path)
    assert record is not None
    assert record.messages == ["Failed to create OpenGL context"]
    assert record.pid == os.getpid()


def test_messages_are_capped(tmp_path):
    path = str(tmp_path / ".gpu_crash_guard")
    arm_guard(path)
    for index in range(10):
        _ = record_guard_message(path, f"Failed to create RHI {index} " + "x" * 1000)
    record = read_guard(path)
    assert record is not None
    assert len(record.messages) == render_mode.MAX_GUARD_MESSAGES
    assert all(
        len(message) <= render_mode.MAX_MESSAGE_LENGTH for message in record.messages
    )


def test_no_message_without_an_armed_guard(tmp_path):
    path = str(tmp_path / ".gpu_crash_guard")
    assert record_guard_message(path, "Failed to create RHI") is False
    assert not os.path.exists(path)


@pytest.mark.parametrize("content", ["12345\n", "12345", "", "{broken", "[1, 2]"])
def test_old_and_damaged_guards_count_as_a_failure(tmp_path, content):
    path = tmp_path / ".gpu_crash_guard"
    path.write_text(content, encoding="utf-8")
    record = read_guard(str(path))
    assert record is not None
    assert record.legacy is True
    assert record.messages == []
    assert record.pid == (12345 if content.strip() == "12345" else None)
    assert fallback_from_guard(record)["reason"] == "crash"


def test_message_turns_an_old_guard_into_json(tmp_path):
    path = tmp_path / ".gpu_crash_guard"
    path.write_text("777\n", encoding="utf-8")
    assert record_guard_message(str(path), "Failed to create GBM buffer") is True
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["pid"] == 777
    assert data["messages"] == ["Failed to create GBM buffer"]


def test_take_guard_reads_and_removes(tmp_path):
    path = str(tmp_path / ".gpu_crash_guard")
    assert take_guard(path) is None
    arm_guard(path, pid=5)
    record = take_guard(path)
    assert record is not None and record.pid == 5
    assert not os.path.exists(path)


# --- GPU failure messages (D2) ---


@pytest.mark.parametrize(
    "message",
    [
        "Failed to create GBM buffer for 1200x800 (format 0x34325241)",
        "qt.webenginecontext: Failed to create OpenGL context",
        "Failed to create an OpenGL context",
        "Failed to initialize graphics backend for OpenGL.",
        "Failed to create QRhi for QBackingStore",
        "Failed to get a QRhi for the window",
        "QQuickWidget: Failed to get a QRhi from the top-level widget's window",
        "Failed to create RHI (backend 2)",
        "D3D11 smoke test: Failed to create vertex shader",
        "D3D11 smoke test failed (failed to create vertex shader)",
    ],
)
def test_gpu_failure_messages_match(message):
    assert is_gpu_failure_message(message)


@pytest.mark.parametrize(
    "message",
    [
        "qt.qpa.wayland: Wayland does not support QWindow::requestActivate()",
        "Release of profile requested but WebEnginePage still not deleted. Expect troubles !",
        "js: Uncaught TypeError: Cannot read properties of undefined",
        "Failed to create directory /tmp/cache",
        "QOpenGLContext created",
        "GBM buffer created",
        "",
    ],
)
def test_other_messages_do_not_match(message):
    assert not is_gpu_failure_message(message)


def test_handler_writes_every_message_in_qt_format_and_records_gpu_failures(tmp_path):
    path = str(tmp_path / ".gpu_crash_guard")
    arm_guard(path)
    out = io.StringIO()
    seen: list[str] = []

    def formatter(message_type, context, message):
        return f"{context}: {message}"

    handler = make_qt_message_handler(path, formatter, out, seen.append)
    handler(0, "qt.qpa.xcb", "harmless warning")
    handler(2, "qt.webenginecontext", "Failed to create GBM buffer")
    handler(1, "x", None)
    assert out.getvalue().splitlines() == [
        "qt.qpa.xcb: harmless warning",
        "qt.webenginecontext: Failed to create GBM buffer",
        "x: ",
    ]
    assert seen == ["Failed to create GBM buffer"]
    record = read_guard(path)
    assert record is not None and record.messages == ["Failed to create GBM buffer"]


def test_handler_falls_back_to_the_bare_message_when_formatting_fails(tmp_path):
    out = io.StringIO()

    def formatter(message_type, context, message):
        raise RuntimeError("no format")

    handler = make_qt_message_handler(str(tmp_path / "g"), formatter, out)
    handler(0, None, "plain")
    assert out.getvalue() == "plain\n"


# --- stable guard (a run that got past the renderer start) ---


def test_mark_stable_changes_only_this_process_guard(tmp_path):
    guard = str(tmp_path / ".gpu_crash_guard")
    arm_guard(guard, pid=111)

    assert render_mode.mark_guard_stable(guard, pid=222) is False
    record = read_guard(guard)
    assert record is not None and record.stable is False

    assert render_mode.mark_guard_stable(guard, pid=111) is True
    record = read_guard(guard)
    assert record is not None and record.stable is True
    assert record.means_gpu_failure is False


def test_mark_stable_ignores_missing_and_old_guards(tmp_path):
    guard = tmp_path / ".gpu_crash_guard"
    assert render_mode.mark_guard_stable(str(guard), pid=1) is False
    guard.write_text("1\n", encoding="utf-8")
    assert render_mode.mark_guard_stable(str(guard), pid=1) is False
    record = read_guard(str(guard))
    assert record is not None and record.means_gpu_failure is True


def test_a_stable_guard_with_a_message_still_means_a_failure(tmp_path):
    guard = str(tmp_path / ".gpu_crash_guard")
    arm_guard(guard, pid=5)
    assert render_mode.mark_guard_stable(guard, pid=5)
    assert record_guard_message(guard, "Failed to create OpenGL context")

    record = read_guard(guard)
    assert record is not None
    assert record.stable is True
    assert record.messages == ["Failed to create OpenGL context"]
    assert record.means_gpu_failure is True
    # The message keeps the guard after a normal close.
    assert disarm_guard(guard) is False


def test_an_unstable_guard_means_a_failure(tmp_path):
    guard = str(tmp_path / ".gpu_crash_guard")
    arm_guard(guard, pid=5)
    record = read_guard(guard)
    assert record is not None and record.means_gpu_failure is True
