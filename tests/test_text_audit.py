# SPDX-License-Identifier: GPL-3.0-or-later
"""The audit of texts that lost their name (tests/text_audit.py)."""

import pytest

from core import desktop_notify, ui_events
from core.api import Api
from core.messages import msg

import text_audit


@pytest.mark.parametrize(
    ("answer", "found"),
    [
        ({"error": "The game runs"}, [("error", "The game runs")]),
        ({"error": msg("common.play_status.playing")}, []),
        ({"error": msg("tray.release", version="2").strip()}, [("error", "wLib 2")]),
        ({"rows": [{"blocked_reason": "in use by wLib"}]}, [("blocked_reason", "in")]),
        ({"warnings": ["Two parts are missing"]}, [("warnings", "Two parts")]),
        ({"error": "", "error_code": "busy", "path": "/a b/c d"}, []),
        ({"label": "v1.2"}, []),
        (None, []),
    ],
)
def test_plain_texts(answer, found):
    seen = text_audit.plain_texts(answer)
    assert [field for field, _ in seen] == [field for field, _ in found]
    for (_, text), (_, start) in zip(seen, found, strict=True):
        assert text.startswith(start)


def test_it_writes_down_what_a_test_makes_plain(tmp_path, monkeypatch):
    def get_settings(_self: object) -> dict[str, object]:
        return {"error": "Plain words", "message": msg("tray.quit")}

    monkeypatch.setattr(Api, "get_settings", get_settings)
    path = tmp_path / "audit.txt"
    monkeypatch.setattr(desktop_notify, "_tray_sender", None)
    monkeypatch.setattr(desktop_notify, "is_windows", lambda: True)
    with text_audit.recording(str(path)):
        assert Api.get_settings(object()) == {
            "error": "Plain words",
            "message": "Quit wLib",
        }
        _ = ui_events.event_script("some-event", {"reason": "it is plain"})
        desktop_notify.send_notification(msg("tray.quit"), "Two games are ready")
    assert Api.get_settings is get_settings
    assert path.read_text(encoding="utf-8").splitlines() == [
        "event some-event\treason\tit is plain",
        "get_settings\terror\tPlain words",
        "notification\tmessage\tTwo games are ready",
    ]
