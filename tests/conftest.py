# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

import pytest
from hypothesis import Phase, settings


ROOT_DIR = os.path.dirname(os.path.dirname(__file__))

if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# core.database reads WLIB_DATA_DIR once, at import, into DATA_DIR and DB_PATH.
# Set it before any test module imports core, so no import-time path points
# at the real ~/.local/share/wLib.
_SESSION_DATA_DIR = tempfile.mkdtemp(prefix="wlib-test-data-")
os.environ["WLIB_DATA_DIR"] = _SESSION_DATA_DIR

# A longer search by hand: `pytest --hypothesis-profile thorough FILES`.
settings.register_profile("thorough", max_examples=5000, deadline=None)
# The same examples for every change that mutmut makes, and no time spent on
# finding the smallest one.
settings.register_profile(
    "mutmut",
    database=None,
    deadline=None,
    derandomize=True,
    phases=(Phase.explicit, Phase.generate),
)


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path_factory, monkeypatch):
    """Give each test its own data folder and library database.

    A test that only calls setenv("WLIB_DATA_DIR") does not move DB_PATH,
    because core.database caches it at import. Patch both here.
    """
    import core.database

    # Not tmp_path: several tests assert that their own folder stays empty.
    data_dir = str(tmp_path_factory.mktemp("data"))
    monkeypatch.setenv("WLIB_DATA_DIR", data_dir)
    monkeypatch.setattr(core.database, "DATA_DIR", data_dir)
    monkeypatch.setattr(core.database, "DB_PATH", os.path.join(data_dir, "wlib.db"))


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_SESSION_DATA_DIR, ignore_errors=True)


_REAL_HOME = os.path.expanduser("~")


@pytest.fixture(autouse=True)
def _no_real_rpgmaker_runner(tmp_path_factory, monkeypatch):
    """Launch tests must not see the NW.js versions of the developer's runner.

    A test that sets its own HOME gets the runner of that home.
    """
    from core import rpgmaker_runner

    real = rpgmaker_runner.runner_files_dir
    missing = os.path.join(str(tmp_path_factory.getbasetemp()), "no-runner")
    monkeypatch.setattr(
        rpgmaker_runner,
        "runner_files_dir",
        lambda: missing if os.path.expanduser("~") == _REAL_HOME else real(),
    )


@pytest.fixture(autouse=True)
def real_system_reduces_motion(monkeypatch):
    """No test depends on the animation setting of the computer it runs on.
    The value is the real function, for the tests of that function."""
    from core import smooth_scrolling

    real = smooth_scrolling.system_reduces_motion
    monkeypatch.setattr(smooth_scrolling, "system_reduces_motion", lambda: False)
    return real


@pytest.fixture(autouse=True)
def _fresh_ui_events():
    """Each test starts with an empty UI event queue (core/ui_events.py)."""
    from core import ui_events

    _ = ui_events.reset_for_tests()
    yield
    _ = ui_events.reset_for_tests()


@pytest.fixture(autouse=True)
def _fresh_main_window():
    """No test shows the window of another one (core/main_window.py)."""
    from core import desktop_notify, main_window

    yield
    main_window.reset_for_tests()
    desktop_notify.set_tray_sender(None)


@pytest.fixture(autouse=True)
def _english(monkeypatch):
    """Each test starts in English, whatever the computer is set to, and so does
    a process that a test starts. An unknown name of a text is an error
    (core/messages.py)."""
    from core import i18n, messages

    monkeypatch.setattr(i18n, "computer_languages", lambda: [])
    monkeypatch.setenv("LANGUAGE", "en")
    monkeypatch.setattr(messages, "strict", True)
    messages._named.clear()
    i18n.reset_for_tests()
    yield
    i18n.reset_for_tests()


@pytest.fixture
def test_languages(tmp_path_factory, monkeypatch):
    """wLib has English and the languages of tests/fixtures/locales/. Gives the
    folder."""
    from core import messages

    folder = tmp_path_factory.mktemp("locales")
    root = Path(ROOT_DIR)
    for source in (
        root / "locales" / "en.json",
        *(root / "tests/fixtures/locales").glob("*.json"),
    ):
        shutil.copy(source, folder)
    monkeypatch.setattr(messages, "locales_dir", lambda: str(folder))
    return folder


@pytest.fixture
def in_language(test_languages):
    """Start wLib in a language with these texts: `in_language("tr", {...})`.
    Without texts it has all of them, each one between ⟦ and ⟧ and else in
    English, so what stays outside the brackets has no translation."""
    from core import i18n, translation_files

    def start(code="tr", texts=None):
        if texts is None:
            english = json.loads((test_languages / "en.json").read_text("utf-8"))
            rule = translation_files.language_rule(code)
            assert rule is not None
            texts = {
                name: f"⟦{english.get(name) or english[name_of_other(name)]}⟧"
                for name in translation_files.Source(english).names(rule)
            }
        texts = {**texts, "language.code": code, "language.name": code}
        path = test_languages / f"{code}.json"
        path.write_text(json.dumps(texts, indent=1), encoding="utf-8")
        i18n.start(code, "")
        assert i18n.language() == code
        return i18n.shown

    def name_of_other(name):
        return f"{translation_files.split_form(name)[0]}_other"

    return start


@pytest.fixture(autouse=True, scope="session")
def _text_audit():
    """`WLIB_TEXT_AUDIT=file pytest`: write down the texts that no language can
    translate where Python hands them out (tests/text_audit.py)."""
    path = os.environ.get("WLIB_TEXT_AUDIT")
    if not path:
        yield
        return
    import text_audit

    with text_audit.recording(path):
        yield


_qt_app: list[object] = []


@pytest.fixture
def widgets_app(monkeypatch):
    """One offscreen QApplication for all tests, which a QWidget needs."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    _qt_app[:] = [app]
    return app


@pytest.fixture
def posted_events(monkeypatch) -> list[tuple[str, object]]:
    """Record the (name, detail) of every UI event the code under test posts."""
    from core import ui_events

    events: list[tuple[str, object]] = []

    def record(name: str, detail: object = None) -> None:
        events.append((name, detail))

    monkeypatch.setattr(ui_events, "post_event", record)
    return events


@pytest.fixture(autouse=True)
def _no_pending_attachment_holds(monkeypatch):
    """Failed attachment holds are remembered in memory; start each test empty."""
    import core.game_attachments

    monkeypatch.setattr(core.game_attachments, "_pending_in_memory", {})


@pytest.fixture(autouse=True)
def _stop_source_resolvers(monkeypatch):
    """Stop each test's background resolve workers before the next test.

    A worker that outlives its test would read or write the next test's
    database, because `database.DB_PATH` is global.
    """
    from core.sources.service import SourceResolveService

    created: list[SourceResolveService] = []
    real_init = SourceResolveService.__init__

    def tracking_init(self: SourceResolveService, *args: object, **kwargs: object):
        real_init(self, *args, **kwargs)  # pyright: ignore[reportArgumentType]
        created.append(self)

    monkeypatch.setattr(SourceResolveService, "__init__", tracking_init)
    yield
    # Adding a game fetches its metadata on a thread that ends with a resolve.
    for thread in threading.enumerate():
        if "_fetch_added_game_metadata" in thread.name:
            thread.join(timeout=10)
    for service in created:
        service.shutdown()


@pytest.fixture(autouse=True)
def _stop_match_review_workers(monkeypatch):
    """Stop each test's background match review pass before the next test.

    A pass starts whenever a test makes a usable Discover index; it reads the
    library and posts `wlib-match-review`, so it must not reach the next test.
    """
    from core.match_review import MatchReviewWorker

    created: list[MatchReviewWorker] = []
    real_init = MatchReviewWorker.__init__

    def tracking_init(self: MatchReviewWorker, *args: object, **kwargs: object):
        real_init(self, *args, **kwargs)  # pyright: ignore[reportArgumentType]
        created.append(self)

    monkeypatch.setattr(MatchReviewWorker, "__init__", tracking_init)
    yield
    for worker in created:
        worker.shutdown()


@pytest.fixture(autouse=True)
def _stop_download_queues(monkeypatch):
    """Stop each test's download queue threads before the next test.

    A queue with an unfinished job ticks until it is closed. Each tick reads a
    setting, so it would open (or create) the next test's database.
    """
    from core.downloads.queue import DownloadQueue

    created: list[DownloadQueue] = []
    real_init = DownloadQueue.__init__

    def tracking_init(self: DownloadQueue, *args: object, **kwargs: object):
        real_init(self, *args, **kwargs)  # pyright: ignore[reportArgumentType]
        created.append(self)

    monkeypatch.setattr(DownloadQueue, "__init__", tracking_init)
    yield
    # Read before close(): the loop clears it when it ends.
    threads = [queue._thread for queue in created]  # pyright: ignore[reportPrivateUsage]
    for queue in created:
        queue.close()
    for thread in threads:
        if thread is not None:
            thread.join(timeout=10)


@pytest.fixture(autouse=True)
def _no_catalog_startup_check(monkeypatch):
    """Api() would otherwise start a real catalog download on every construction."""
    from core.catalog import CatalogClient

    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: False
    )


@pytest.fixture(autouse=True)
def _no_desktop_notifications(request, monkeypatch):
    """Update checks in tests must not show real notifications on the dev desktop.

    test_desktop_notify mocks subprocess itself, so it keeps the real sender.
    """
    if request.module.__name__.endswith("test_desktop_notify"):
        return
    import core.desktop_notify

    monkeypatch.setattr(
        core.desktop_notify,
        "send_notification",
        lambda title, body, route="/updates": None,
    )


@pytest.fixture(autouse=True)
def _no_f95_rate_limit_cooldown(monkeypatch):
    """A 429 in one test must not hold back F95 requests in the next."""
    import core.scraper

    monkeypatch.setattr(core.scraper, "_f95_cooldown_until", 0.0)


@pytest.fixture(autouse=True)
def _mock_process_groups_are_gone(monkeypatch):
    """A mock pid is no real process group.

    Launcher tests pass a bare MagicMock as the game process. Its pid converts
    to 1, so the playtime thread's killpg(pid, 0) hits init, gets
    PermissionError, reads the game as still running, and never ends. Such
    threads outlive their test and spin (recording every mock call) whenever
    a later test makes time.sleep a no-op; the suite then grows to many GB.
    The thread keeps the killpg it read at start, so this guard outlives the
    test too. Real pids still reach the real killpg.
    """
    from unittest.mock import NonCallableMock

    real_killpg = getattr(os, "killpg", None)
    if real_killpg is None:
        return

    def killpg(pid: object, sig: int) -> None:
        if isinstance(pid, NonCallableMock):
            raise ProcessLookupError(3, "No such process")
        real_killpg(pid, sig)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(os, "killpg", killpg)


PAIRED_EXTENSION_TOKEN = "a" * 64


@pytest.fixture(autouse=True)
def _isolated_extension_pairing(tmp_path_factory, monkeypatch):
    """One allowed extension token per test, stored outside the real data folder."""
    import core.extension_pairing as pairing

    # Not tmp_path: several tests assert that their own folder stays empty.
    store = pairing.PairingStore(str(tmp_path_factory.mktemp("pairing")))
    _ = store.check(PAIRED_EXTENSION_TOKEN, "chrome-extension://paired")
    assert store.resolve(store.snapshot()["pending"][0]["id"], True)
    monkeypatch.setattr(pairing, "_store", store)


def pytest_addoption(parser):
    parser.addoption(
        "--shard",
        metavar="PART/PARTS",
        help="run one part of the tests, such as 2/4 (tests/sharding.py)",
    )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    value = config.getoption("--shard")
    if value is None:
        return
    from sharding import parse_shard, shard_numbers

    try:
        part, parts = parse_shard(value)
    except ValueError as error:
        raise pytest.UsageError(f"--shard: {error}") from None
    numbers = shard_numbers([str(item.path) for item in items], parts)
    pairs = list(zip(items, numbers, strict=True))
    config.hook.pytest_deselected(items=[i for i, n in pairs if n != part])
    items[:] = [i for i, n in pairs if n == part]


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: takes several seconds (real network loopback)"
    )
    config.addinivalue_line(
        "markers", "schema_fingerprint: keep init_db's skip-when-current check"
    )
    config.addinivalue_line(
        "markers",
        "setup_hold: keep the first-run setup hold of automatic game traffic",
    )


@pytest.fixture(autouse=True)
def _no_setup_hold(request, monkeypatch):
    """Api() on an empty test database is a new install, and setup would hold
    every automatic game request. Tests marked setup_hold keep that hold."""
    from core import source_choices
    from core.api_mixins.base import ApiBase

    if not request.node.get_closest_marker("setup_hold"):
        monkeypatch.setattr(ApiBase, "_setup_hold_wanted", lambda self: False)
    yield
    source_choices.set_setup_hold(False)


@pytest.fixture(autouse=True)
def _init_db_always_migrates(request, monkeypatch):
    """Run every migration on each init_db() call.

    Tests build old databases by dropping tables or writing legacy rows into
    a current one, which a real upgrade only meets with an older fingerprint.
    Tests of the skip itself opt out with @pytest.mark.schema_fingerprint.
    """
    if request.node.get_closest_marker("schema_fingerprint"):
        return
    import itertools

    import core.database

    counter = itertools.count(1)
    monkeypatch.setattr(core.database, "schema_fingerprint", lambda: next(counter))
    # These forced migrations are not real upgrades, so they make no copy.
    monkeypatch.setattr(core.database, "_backup_before_migration", lambda: None)


@pytest.fixture(autouse=True)
def _no_live_ryuugames(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never reach ryuugames.com; a test that needs answers patches `urlopen`."""
    from urllib.error import URLError

    from core import ryuugames

    def offline(*_args: object, **_kwargs: object) -> object:
        raise URLError("network is off in tests")

    monkeypatch.setattr(ryuugames, "urlopen", offline)
    monkeypatch.setattr(ryuugames, "PACE_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def _no_live_vndb(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never reach api.vndb.org; a test that needs answers patches `urlopen`."""
    from urllib.error import URLError

    from core import vndb

    def offline(*_args: object, **_kwargs: object) -> object:
        raise URLError("network is off in tests")

    monkeypatch.setattr(vndb, "urlopen", offline)
    monkeypatch.setattr(vndb, "PACE_SECONDS", 0.0)
    monkeypatch.setattr(vndb, "_throttle", vndb._Throttle())  # pyright: ignore[reportPrivateUsage]


@pytest.fixture(autouse=True)
def _no_live_steam(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never reach api.steampowered.com; a test that needs answers patches `urlopen`."""
    from urllib.error import URLError

    from core import steam_store

    def offline(*_args: object, **_kwargs: object) -> object:
        raise URLError("network is off in tests")

    monkeypatch.setattr(steam_store, "urlopen", offline)
    monkeypatch.setattr(steam_store, "PACE_SECONDS", 0.0)
    monkeypatch.setattr(steam_store, "_throttle", steam_store._Throttle())  # pyright: ignore[reportPrivateUsage]


@pytest.fixture(autouse=True)
def _no_exit_watchdog(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    """main() arms a timer that ends the process; tests record the call instead.

    A test of main() also leaves the single-instance lock held, as the real
    process does until exit. Release it so the next test can take it.
    """
    if request.module.__name__.endswith("test_exit_watchdog"):
        yield
        return
    from core import exit_watchdog

    monkeypatch.setattr(exit_watchdog, "arm", lambda *_a, **_k: False)
    yield
    main_module = sys.modules.get("main")
    lock = getattr(main_module, "_instance_lock", None)
    if lock is not None:
        lock.close()
        setattr(main_module, "_instance_lock", None)


@pytest.fixture(autouse=True)
def _fresh_browser_cache():
    """Each test starts with a clean installed-browser cache (core/browsers.py)."""
    from core import browsers

    browsers.clear_cache()
    yield
    browsers.clear_cache()


@pytest.fixture
def flatpak_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Act as the Flatpak: `flatpak-spawn` is a script that runs the host part here.

    The real host_command() and its supervisor script run, so exit codes and
    output take the same way as in the app. Linux only.
    """
    from core import host_platform

    bin_dir = tmp_path / "flatpak-bin"
    bin_dir.mkdir()
    spawn = bin_dir / "flatpak-spawn"
    _ = spawn.write_text(
        '#!/bin/sh\nwhile [ "$1" != "--" ]; do shift; done\nshift\nexec "$@"\n'
    )
    spawn.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)
