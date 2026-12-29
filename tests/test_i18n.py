# SPDX-License-Identifier: GPL-3.0-or-later
"""The language in use and its texts in Python (core/i18n.py)."""

import json
import threading
from pathlib import Path

import pytest

from core import host_platform, i18n, messages
from core import translation_files as files

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads(
    (ROOT / "tests/fixtures/plural_cases.json").read_text(encoding="utf-8")
)


def use(code):
    i18n.start(code, "")
    assert i18n.language() == code


# --- which language -------------------------------------------------------------


@pytest.mark.parametrize(
    ("computer", "available", "expected"),
    [
        (["de-AT"], ["en", "de"], "de"),
        (["de"], ["en", "de", "de-AT"], "de"),
        (["de-AT"], ["en", "de", "de-AT"], "de-AT"),
        (["DE-at"], ["en", "de"], "de"),
        (["en-GB", "de"], ["en", "de"], "en"),
        (["fr", "de"], ["en", "de"], "de"),
        (["fr"], ["en", "de"], "en"),
        ([], ["en", "de"], "en"),
        (["zh-TW"], ["en", "zh-CN"], "en"),
        (["zh-Hant"], ["en", "zh-CN"], "en"),
        (["zh-HK", "de"], ["en", "zh-CN", "de"], "de"),
        (["zh"], ["en", "zh-CN"], "zh-CN"),
        (["zh-Hans-SG"], ["en", "zh-TW", "zh-CN"], "zh-CN"),
        (["zh-MO"], ["en", "zh-CN", "zh-TW"], "zh-TW"),
        (["pt-BR"], ["en", "pt-PT"], "pt-PT"),
    ],
)
def test_the_first_language_of_the_computer_that_wlib_has(
    computer, available, expected
):
    assert i18n.match_language(computer, available) == expected


def test_the_choice_and_same_as_computer(test_languages, monkeypatch):
    monkeypatch.setattr(host_platform, "preferred_languages", lambda: ["pl-PL"])
    for setting, expected in (
        ("", "pl"),
        ("de", "de"),
        ("en", "en"),
        # This wLib does not have it, or the value is broken.
        ("fr", "pl"),
        (None, "pl"),
        (5, "pl"),
    ):
        i18n.start(setting, None)
        assert i18n.language() == expected, setting
    assert [language.name for language in i18n.languages()] == [
        "English",
        "Deutsch",
        "Polski",
    ]
    assert i18n.page_query() == {"lang": "pl", "langFile": ""}
    use("en")
    assert i18n.page_query() == {"lang": "", "langFile": ""}


def test_hidden_languages_change_nothing(test_languages, monkeypatch):
    monkeypatch.delenv(i18n.SHOW_VARIABLE)
    monkeypatch.setattr(host_platform, "preferred_languages", lambda: ["tr-TR"])
    i18n.start("de", str(test_languages / "de.json"))
    assert i18n.language() == "en"
    assert i18n.t("tray.open") == "Open wLib"
    assert i18n.format_number(12.5, 1) == "12.5"
    assert i18n.page_query() == {"lang": "", "langFile": ""}
    assert i18n.tried_file() is None
    i18n.set_language("pl")
    assert i18n.language() == "en"


def test_wlib_is_released_with_hidden_languages():
    assert i18n.LANGUAGES_SHOWN is False
    assert i18n.languages_shown() is False


def test_a_file_that_wlib_cannot_read(test_languages, capsys):
    (test_languages / "de.json").write_text('{\n "language.code": "de"\n "x": ""}')
    i18n.start("de", "")
    assert i18n.language() == "en"
    assert [language.code for language in i18n.languages()] == ["en", "pl"]
    assert "Mistakes in de.json: 1. The first is in line 2" in capsys.readouterr().out


def test_without_the_english_file_the_names_show(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(messages, "_english", None)
    monkeypatch.setattr(messages, "locales_dir", lambda: str(tmp_path / "none"))
    monkeypatch.setattr(messages, "strict", False)
    i18n.start("", "")
    assert i18n.t("tray.open") == "tray.open"
    assert "Could not read the English texts" in capsys.readouterr().out


# --- the texts --------------------------------------------------------------------


def test_a_text_without_a_translation_shows_in_english(test_languages):
    use("de")
    assert i18n.t("tray.open") == "wLib öffnen"
    assert i18n.t("tray.quit") == "Quit wLib"  # empty in the file
    assert i18n.t("tray.check") == "Check for game updates"  # not in the file


def test_a_missing_form_shows_the_english_one_for_that_number(test_languages):
    use("pl")
    got = [i18n.t_count("tray.status.downloads", count) for count in (1, 3, 5, 22)]
    assert got == ["1 pobieranie", "3 pobierania", "5 downloads", "22 pobierania"]
    # `many` is not in the file at all.
    assert i18n.t_count("stats.sessions", 5) == "5 sessions"


def test_a_form_may_leave_the_number_out(test_languages):
    use("de")
    assert i18n.t_count("stats.sessions", 1) == "eine Sitzung"
    assert i18n.t_count("stats.sessions", 12345) == "12.345 Sitzungen"


def test_braces_in_a_value_stay(test_languages):
    use("de")
    title = "{{version}} <time> {{count}} %s \\1"
    assert i18n.t("tray.game_running", title=title) == f"{title} (läuft)"


def test_an_unknown_name(monkeypatch, capsys):
    for call in (
        lambda: i18n.t("tray.nothing"),
        lambda: i18n.t_count("tray.open", 1),
        lambda: i18n.t("tray.release"),
    ):
        with pytest.raises(KeyError):
            call()
    monkeypatch.setattr(messages, "strict", False)
    for _ in range(2):
        assert i18n.t("tray.nothing") == "tray.nothing"
        assert i18n.t_count("tray.open", 1) == "tray.open"
        assert i18n.t("tray.release") == "wLib {{version}} is available"
    assert len(capsys.readouterr().out.splitlines()) == 3


@pytest.mark.parametrize("code", sorted(CASES))
def test_numbers_look_as_on_the_page(code, monkeypatch):
    rule = files.language_rule(code)
    assert rule is not None
    monkeypatch.setattr(i18n, "_in_use", i18n._InUse(messages.Language(code, rule)))
    for value, decimals, expected in CASES[code]["numbers"]:
        if code == "en":
            # As before languages existed.
            expected = expected.replace(",", "")
        assert i18n.format_number(value, decimals) == expected
    assert i18n.format_number(-1.5, 1).startswith("-1")


def test_another_thread_never_sees_half_a_change(test_languages):
    """The tray refreshes on its own thread while the page saves a language."""
    seen, stop = set(), threading.Event()

    def read():
        while not stop.is_set():
            used = i18n._in_use.language
            seen.add((used.code, used.texts.get("tray.open")))

    thread = threading.Thread(target=read)
    thread.start()
    revision = i18n.revision()
    for _ in range(100):
        for code in ("de", "pl", "en"):
            i18n.set_language(code)
    stop.set()
    thread.join()
    assert i18n.revision() == revision + 300
    assert seen <= {("de", "wLib öffnen"), ("pl", "Otwórz wLib"), ("en", None)}


def test_the_folder_of_a_built_app(monkeypatch, tmp_path):
    assert Path(messages.locales_dir()) == ROOT / "locales"
    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys._MEIPASS", str(tmp_path), raising=False)
    assert Path(messages.locales_dir()) == tmp_path / "locales"
