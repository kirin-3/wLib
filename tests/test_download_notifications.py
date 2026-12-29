# SPDX-License-Identifier: GPL-3.0-or-later
"""Desktop notifications about downloads (core/download_notifications.py)."""

import pytest

from core.download_notifications import (
    REASONS,
    Change,
    DownloadNotifier,
    build_notification,
    change_from_job,
)
from core.downloads import failures


class Away:
    """A user who does not look at the window; `later()` ends the wait."""

    def __init__(self):
        self.jobs: dict[str, Change] = {}
        self.sent: list[tuple[str, str]] = []
        self.timers = []
        self.wanted = True
        self.notifier = DownloadNotifier(
            self.jobs.get,
            lambda title, body: self.sent.append((title, body)),
            lambda: self.wanted,
            start_timer=self.timers.append,
        )

    def change(self, job_id, change):
        self.jobs[job_id] = change
        self.notifier.on_attention(job_id, "ready" if change.ready else "attention")

    def later(self):
        timers, self.timers[:] = list(self.timers), []
        for timer in timers:
            timer()


@pytest.fixture
def away():
    return Away()


def test_ready(away):
    away.change("a", Change("Alpha", True))
    assert away.sent == []
    away.later()
    assert away.sent == [("Download finished", "Alpha is ready to install")]
    away.later()
    assert len(away.sent) == 1


def test_mod(away):
    away.change("a", Change("Alpha", True, mod=True))
    away.later()
    assert away.sent == [("Download finished", "A mod for Alpha is ready")]


def test_needs_the_user(away):
    away.change("a", change_from_job({"error_code": failures.REMOVED}, "Alpha"))
    away.later()
    assert away.sent == [
        ("Download needs you", "Alpha: the file is no longer available")
    ]


def test_three_together_share_one(away):
    for index in range(3):
        away.change(str(index), Change(f"Game {index}", True))
    assert len(away.timers) == 1
    away.later()
    assert away.sent == [("3 games are ready to install", "Game 0, Game 1 and 1 more")]


def test_ready_and_stuck_together():
    text = build_notification(
        [Change("Alpha", True), Change("Beta", False, reason="it failed")]
    )
    assert text == ("Alpha is ready to install", "Beta needs you: it failed")


def test_window_in_use_or_setting_off(away):
    away.wanted = False
    away.change("a", Change("Alpha", True))
    away.later()
    away.wanted = True
    away.later()
    assert away.sent == []


def test_a_job_that_changed_again_is_left_out(away):
    away.change("a", Change("Alpha", False, reason="x"))
    # The user retried it within the three seconds.
    away.jobs["a"] = Change("Alpha", True)
    away.change("b", Change("Beta", True))
    del away.jobs["b"]
    away.later()
    assert away.sent == []


def test_every_failure_has_plain_words():
    assert set(REASONS) == set(failures.CODES) - {failures.UNKNOWN}
    file_type = change_from_job({"error_code": failures.FILE_TYPE}, "Alpha")
    assert file_type.reason == "wLib cannot install this file type"
    change = change_from_job({"error_code": failures.UNKNOWN}, "")
    assert (change.title, change.reason) == ("A game", "the download failed")
    check = change_from_job({"error_code": "", "reason": "browser_check"}, "Alpha")
    assert check.reason == "the host asks for a check in the browser"


def test_the_setting_and_the_focus_decide(monkeypatch):
    """The real wiring: window focus, setting and the job in the queue."""
    from core.api import Api

    api = Api()
    sent = []
    monkeypatch.setattr(
        "core.desktop_notify.send_notification", lambda *parts: sent.append(parts)
    )
    monkeypatch.setattr(
        api._download_queue,
        "attention_info",
        lambda _job: {"state": "ready", "game_id": 0, "title": "Alpha", "mod": False},
    )
    background = api._background
    started = []
    background.notifier._start_timer = started.append

    def finish():
        background.on_attention("job", "ready")
        background.notifier.flush()

    finish()
    assert sent == []  # the window has the focus
    api.set_window_focused(False)
    finish()
    assert sent == [("Download finished", "Alpha is ready to install", "/downloads")]
    assert api.save_settings({"download_notifications": False})["success"]
    finish()
    assert len(sent) == 1


def test_a_notification_names_the_part_of_the_game():
    from core.download_notifications import change_from_job

    ready = change_from_job({"state": "ready", "part": "Season 2"}, "Alpha")
    assert build_notification([ready]) == (
        "Download finished",
        "Alpha (Season 2) is ready to install",
    )
    stuck = change_from_job(
        {"state": "attention", "part": "Season 1", "error_code": "network"}, "Alpha"
    )
    assert build_notification([stuck]) == (
        "Download needs you",
        "Alpha (Season 1): the host stopped responding",
    )


def test_three_games_give_one_whole_sentence(in_language):
    shown = in_language(
        "tr",
        {
            "notice.games_ready_one": "{{count}} oyun kuruluma hazır",
            "notice.games_ready_other": "{{count}} oyun kuruluma hazır",
            "common.names_and_more": "{{names}} ve {{number}} oyun daha",
        },
    )
    changes = [Change(name, True) for name in ("Alpha", "Beta", "Gamma")]
    text = build_notification(changes)
    assert text == ("3 games are ready to install", "Alpha, Beta and 1 more")
    assert shown(text) == ("3 oyun kuruluma hazır", "Alpha, Beta ve 1 oyun daha")


@pytest.mark.parametrize("ready", [1, 2, 0])
@pytest.mark.parametrize("stuck", [1, 2, 0])
@pytest.mark.parametrize("mod", [True, False])
def test_all_of_a_notification_is_translated(in_language, ready, stuck, mod):
    """Only the names stand without brackets."""
    shown = in_language()
    reason = change_from_job({"error_code": failures.DISK}, "").reason
    text = build_notification(
        [Change("Alpha", True, mod=mod)] * ready
        + [Change("Beta", False, mod=mod, reason=reason)] * stuck
    )
    if text is None:
        assert not ready and not stuck
        return
    for part in shown(text):
        assert part in {"Alpha", "Beta"} or (part[0], part[-1]) == ("⟦", "⟧")
