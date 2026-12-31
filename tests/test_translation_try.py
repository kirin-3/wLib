# SPDX-License-Identifier: GPL-3.0-or-later
"""The language setting and "Try a translation file" through the bridge
(core/api_mixins/language.py, core/api_mixins/settings.py)."""

import json
import shutil
from pathlib import Path

import pytest

from core import i18n, translation_files
from core.api import Api
from core.database import get_setting, init_db, update_setting

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def make_api():
    """A new start of wLib with the same library."""
    init_db()
    apis = []

    def start():
        api = Api()
        apis.append(api)
        api.start_language()
        return api

    yield start
    for api in apis:
        api.stop_close_control()


@pytest.fixture
def api(test_languages, make_api):
    return make_api()


@pytest.fixture
def mine(tmp_path):
    """The translator's own file, with any name."""
    path = tmp_path / "my work.json"
    texts = {
        "language.code": "de",
        "language.name": "Deutsch",
        "tray.open": "wLib zeigen",
        "stats.title": "Zahlen",
        "tray.pause": "",
    }

    def write(**changes):
        named = {name.replace("__", "."): text for name, text in changes.items()}
        path.write_bytes(translation_files.write_text({**texts, **named}).encode())
        return str(path)

    write()
    return path, write


def choose(api, monkeypatch, path, asked=None):
    def browse(*arguments, **options):
        if asked is not None:
            asked.append((arguments, options))
        return path

    monkeypatch.setattr(api, "_browse_linux_dialog", browse)
    monkeypatch.setattr(api, "_browse_qt_dialog", browse)
    return api.choose_translation_file()


# --- the setting ------------------------------------------------------------------


def test_the_language_setting(api, make_api):
    settings = api.get_settings()
    assert settings["language"] == ""
    assert settings["languages"] == [
        {"code": "en", "name": "English"},
        {"code": "de", "name": "Deutsch"},
        {"code": "pl", "name": "Polski"},
    ]
    assert api.save_settings({"language": "de"}) == {
        "success": True,
        "page_language": {"language": "de", "from_file": False},
    }
    assert i18n.t("tray.open") == "wLib öffnen"
    for wrong in ("fr", "DE", None, 5, ["de"], "../de"):
        answer = api.save_settings({"language": wrong})
        assert (answer["success"], answer["field"]) == (False, "language"), wrong
    assert api.get_settings()["language"] == "de" == i18n.language()
    assert "page_language" not in api.save_settings({"keep_awake_downloads": True})

    make_api()
    assert i18n.language() == "de"
    api.save_settings({"language": ""})
    assert i18n.language() == "en"


def test_a_language_that_could_not_be_saved_is_not_used(api, monkeypatch):
    import sqlite3

    def broken(*_arguments, **_options):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr("core.database.update_settings", broken)
    assert api.save_settings({"language": "de"})["success"] is False
    assert i18n.language() == "en"


def test_the_language_stays_on_this_device(api, mine, monkeypatch):
    from core import database, library_backup
    from core.library_backup import apply_library_backup, build_library_backup
    from core.library_backup import build_sync_backup

    keys = {
        i18n.LANGUAGE_SETTING,
        i18n.LANGUAGE_NOTICE_SETTING,
        i18n.TRANSLATION_FILE_SETTING,
    }
    assert not keys & {
        *database.GENERAL_SETTINGS_KEYS,
        *library_backup.PATH_SETTINGS_KEYS,
    }
    path, _write = mine
    api.save_settings({"language": "pl"})
    assert choose(api, monkeypatch, str(path))["success"]
    sections = {"sections": ["settings_general", "settings_paths"]}
    exported = build_library_backup(sections)
    for payload in (exported, build_sync_backup("2026-12-28T00:00:00Z", "dev-a")):
        text = json.dumps(payload)
        assert '"language":' not in text and "translation_file" not in text
        assert i18n.LANGUAGE_NOTICE_SETTING not in text
        assert path.name not in text
    # A file of another tool that names them changes nothing.
    exported["settings"]["general"]["language"] = "de"
    apply_library_backup(exported, sections)
    assert get_setting("language") == "pl"


def test_the_notice_about_the_language_of_the_computer(api, make_api):
    key = i18n.LANGUAGE_NOTICE_SETTING
    assert api.get_settings()[key] is False
    for wrong in (False, "true", 1, None):
        _ = api.save_settings({key: wrong})
        assert api.get_settings()[key] is False, wrong
    assert api.save_settings({key: True})["success"]
    assert make_api().get_settings()[key] is True
    # Who chose, also "Same as computer" again, never gets it.
    for choice in ("de", ""):
        update_setting(key, "")
        assert api.save_settings({"language": choice})["success"]
        assert api.get_settings()[key] is True, choice
    update_setting(key, "")
    assert api.save_settings({"language": "fr"})["success"] is False
    assert api.get_settings()[key] is False


# --- trying a file ------------------------------------------------------------------


def test_try_a_file_correct_it_and_stop(api, make_api, mine, monkeypatch):
    path, write = mine
    before = path.read_bytes()
    asked = []
    assert api.get_translation_file() == {"success": True, "file": None}
    answer = choose(api, monkeypatch, str(path), asked)
    assert answer["success"]
    assert answer["page_language"] == {"language": "de", "from_file": True}
    file = answer["file"]
    assert (file["path"], file["in_use"], file["language"]) == (
        str(path),
        True,
        "Deutsch",
    )
    assert (file["translated"], file["problem_count"], file["error"]) == (2, 0, "")
    assert file["total"] > 200
    assert asked[0][0] == ("file",)
    assert path.read_bytes() == before

    # The tray and the page read the same texts. What the file has not got
    # comes from wLib's own German, and then from English.
    texts = api.get_translation_texts()["texts"]
    assert texts["stats.title"] == "Zahlen" and texts["tray.open"] == "wLib zeigen"
    assert i18n.t("tray.open") == "wLib zeigen"
    assert i18n.t("tray.recent") == "Zuletzt gespielt"
    assert i18n.t("tray.pause") == "Alle Downloads anhalten"
    assert i18n.t("tray.check") == "Check for game updates"

    write(tray__open="wLib aufmachen")
    assert i18n.t("tray.open") == "wLib zeigen"
    answer = api.load_translation_file_again()
    assert answer["page_language"] == {"language": "de", "from_file": True}
    assert i18n.t("tray.open") == "wLib aufmachen"

    write(tray__open="wLib starten")
    make_api()
    assert i18n.t("tray.open") == "wLib starten"

    answer = api.stop_translation_file()
    assert answer["file"] is None
    assert answer["page_language"] == {"language": "en", "from_file": False}
    assert i18n.t("tray.open") == "Open wLib"
    assert api.load_translation_file_again()["success"] is False
    make_api()
    assert i18n.language() == "en"


def test_texts_with_a_mistake_show_in_english(api, mine, monkeypatch):
    path, write = mine
    write(
        tray__release="{{versoin}} da",
        tray__recent="<b>x</b>",
        stats__recap__lead="<img src=x onerror=alert(1)>",
    )
    file = choose(api, monkeypatch, str(path))["file"]
    assert file["problem_count"] == 3 == len(file["problems"])
    assert [(item["line"], item["name"]) for item in file["problems"]] == [
        (7, "tray.release"),
        (8, "tray.recent"),
        (9, "stats.recap.lead"),
    ]
    assert "{{versoin}}" in file["problems"][0]["message"]
    # Not from wLib's own German, so the translator sees the mistake.
    assert i18n.t("tray.recent") == "Recent games"
    assert i18n.t("tray.open") == "wLib zeigen"


def test_only_the_first_mistakes_are_listed(api, mine, monkeypatch):
    path, write = mine
    write(**{f"nothing__{number}": "x" for number in range(70)})
    file = choose(api, monkeypatch, str(path))["file"]
    assert (file["problem_count"], len(file["problems"])) == (70, 50)


@pytest.mark.parametrize(
    ("data", "words"),
    [
        (b'{\n  "language.code": "de"\n  "x": ""\n}', "Line 2: There is no comma"),
        (b"{}", "does not say its language"),
        (b'{"language.code": "xx"}', "Line 1: wLib does not know the plural"),
        (b" " * (translation_files.MAX_FILE_BYTES + 1), "larger than 4 MB"),
        ("folder", "This is a folder"),
        ("missing", "The file is missing"),
    ],
)
def test_a_file_that_cannot_be_used_changes_nothing(
    api, make_api, tmp_path, monkeypatch, data, words
):
    api.save_settings({"language": "pl"})
    path = tmp_path / "x.json"
    if data == "folder":
        path.mkdir()
    elif data != "missing":
        path.write_bytes(data)
    answer = choose(api, monkeypatch, str(path))
    assert answer["success"] is False and words in answer["error"]
    assert answer["file"] is None and "page_language" not in answer
    assert i18n.language() == "pl" and not get_setting("translation_file")

    # The same at a start: wLib uses its own language and says why.
    update_setting("translation_file", str(path))
    api = make_api()
    assert i18n.language() == "pl"
    assert i18n.page_language() == {"language": "pl", "from_file": False}
    file = api.get_translation_file()["file"]
    assert file["in_use"] is False and file["error"]


def test_a_file_that_breaks_keeps_what_was_read(api, mine, monkeypatch):
    path, write = mine
    assert choose(api, monkeypatch, str(path))["success"]
    path.write_text('{\n  "language.code": "de",\n')
    answer = api.load_translation_file_again()
    assert answer["success"] is False and answer["error"].startswith("Line 2: ")
    file = answer["file"]
    assert (file["in_use"], file["error_line"]) == (True, 2)
    assert i18n.t("tray.open") == "wLib zeigen"
    path.unlink()
    assert "missing" in api.load_translation_file_again()["error"]
    write(tray__open="Neu")
    answer = api.load_translation_file_again()
    assert answer["success"] and answer["file"]["error"] == ""
    assert i18n.t("tray.open") == "Neu"


def test_closing_the_dialog_changes_nothing(api, mine, monkeypatch):
    path, _write = mine
    assert choose(api, monkeypatch, str(path))["success"]
    asked = []
    answer = choose(api, monkeypatch, None, asked)
    assert answer == {"success": False, "cancelled": True}
    # The dialog opens where the last file was.
    assert asked[0][1]["directory"] == str(path.parent)
    assert api.get_translation_file()["file"]["in_use"]


def test_a_language_that_wlib_does_not_have(api, tmp_path, monkeypatch):
    path = tmp_path / "tr.json"
    path.write_bytes(
        translation_files.write_text(
            {
                "language.code": "tr",
                "language.name": "Türkçe",
                "tray.open": "wLib'i aç",
                "stats.sessions_one": "{{count}} oturum",
                "stats.sessions_other": "{{count}} oturum",
            }
        ).encode()
    )
    answer = choose(api, monkeypatch, str(path))
    assert answer["page_language"] == {"language": "tr", "from_file": True}
    assert i18n.t("tray.open") == "wLib'i aç"
    assert i18n.t_count("stats.sessions", 1234) == "1.234 oturum"
    # A choice in Settings waits until the user stops the file.
    assert api.save_settings({"language": "de"})["page_language"]["language"] == "tr"
    assert api.stop_translation_file()["page_language"]["language"] == "de"


def test_a_copy_of_the_english_file(api, tmp_path, monkeypatch):
    path = Path(shutil.copy(ROOT / "locales" / "en.json", tmp_path / "mine.json"))
    path.write_bytes(path.read_bytes().replace(b"Open wLib", b"Show wLib"))
    file = choose(api, monkeypatch, str(path))["file"]
    assert file["translated"] == file["total"] and not file["problems"]
    assert i18n.page_query() == {"lang": "", "langFile": "1"}
    assert i18n.t("tray.open") == "Show wLib"
