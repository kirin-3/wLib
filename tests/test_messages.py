# SPDX-License-Identifier: GPL-3.0-or-later
"""Messages of Python: English text that knows its name (core/messages.py)."""

import copy
import json
import pickle
import sqlite3

import pytest

from core import i18n, messages
from core.messages import (
    Message,
    msg,
    msg_count,
    msg_join,
    msg_list,
    number,
    read_message,
    record_text,
    size_text,
    to_record,
)

DE = {
    "language.code": "de",
    "language.name": "Deutsch",
    "common.list_separator": "; ",
    "common.list.and": "{{items}} und {{last}}",
    "common.named_reason": "{{name}} – {{reason}}",
    "common.units.gb": "{{number}} GB frei",
    "tray.release": "wLib {{version}} ist da",
    "tray.quit": "wLib beenden",
    "tray.status.downloads_one": "ein Download",
    "tray.status.downloads_other": "{{count}} Downloads!",
}


@pytest.fixture
def german(test_languages):
    """wLib in German, with the texts above."""
    (test_languages / "de.json").write_text(json.dumps(DE, indent=1), encoding="utf-8")
    i18n.start("de", "")
    assert i18n.language() == "de"


def release():
    return msg("tray.release", version="2.2")


# --- English for all code -----------------------------------------------------------


def test_a_message_is_english_text(german):
    text = release()
    assert text == "wLib 2.2 is available"
    assert text.startswith("wLib") and {text: 1}["wLib 2.2 is available"] == 1
    assert json.dumps({"error": text}) == '{"error": "wLib 2.2 is available"}'
    row = sqlite3.connect(":memory:").execute("SELECT ?", (text,)).fetchone()
    assert row == ("wLib 2.2 is available",) and type(row[0]) is str
    assert f"{text}!" == "wLib 2.2 is available!"
    print(text)
    assert i18n.shown(text) == "wLib 2.2 ist da"


@pytest.mark.parametrize(
    "keep",
    [
        str,
        copy.copy,
        copy.deepcopy,
        lambda text: pickle.loads(pickle.dumps(text)),
        lambda text: str(ValueError(text)),
        lambda text: str(ValueError(text)) or "nothing",
        lambda text: str(OSError(text)),
        lambda text: copy.deepcopy({"a": [text]})["a"][0],
        lambda text: read_message(str.__str__(text), to_record(text)),
        lambda text: read_message(str.__str__(text), record_text(text)),
        lambda text: read_message(
            str.__str__(text), json.loads(json.dumps(to_record(text)))
        ),
    ],
)
def test_what_keeps_the_name(german, keep):
    for text, expected in (
        (release(), "wLib 2.2 ist da"),
        (msg_count("tray.status.downloads", 3), "3 Downloads!"),
        (msg_join([release(), msg("tray.quit")]), "wLib 2.2 ist da wLib beenden"),
    ):
        kept = keep(text)
        assert kept == text and i18n.shown(kept) == expected


@pytest.mark.parametrize(
    "change", [str.strip, lambda text: text[:300], lambda text: text + ""]
)
def test_what_loses_the_name_is_plain_english(german, change):
    text = change(release())
    assert type(text) is str and i18n.shown(text) == "wLib 2.2 is available"


# --- in a language --------------------------------------------------------------------


def test_values(german):
    named = msg("common.named_reason", name="My game", reason=ValueError(release()))
    assert named == "My game: wLib 2.2 is available"
    assert i18n.shown(named) == "My game – wLib 2.2 ist da"
    size = size_text(1234.56, "gb")
    assert size == "1234.6 GB" and i18n.shown(size) == "1.234,6 GB frei"
    assert size_text(999, "b") == "999 B"
    ports = msg("common.named_reason", name=8183, reason=number(8183))
    assert i18n.shown(ports) == "8183 – 8.183"
    assert str(number(12345, grouped=True)) == "12,345"
    assert str(number(-0.25, 1)) == "-0.2"


def test_plural_forms(german):
    one, more = (msg_count("tray.status.downloads", count) for count in (1, 1500))
    assert (one, more) == ("1 download", "1500 downloads")
    assert i18n.shown([one, more]) == ["ein Download", "1.500 Downloads!"]


def test_lists(german):
    assert msg_list([]) == "" and msg_list(["A"], "and") == "A"
    names = msg_list(["A", "B", release()], "and")
    assert names == "A, B and wLib 2.2 is available"
    assert i18n.shown(names) == "A; B und wLib 2.2 ist da"
    assert msg_list(["A", "B"], "or") == "A or B"
    assert i18n.shown(msg_list(["A", "B"])) == "A; B"


def test_a_payload(german):
    payload = {"error": release(), "rows": [{"a": (msg("tray.quit"), 1, None, True)}]}
    assert i18n.shown(payload) == {
        "error": "wLib 2.2 ist da",
        "rows": [{"a": ("wLib beenden", 1, None, True)}],
    }
    assert payload["error"] == "wLib 2.2 is available"
    i18n.set_language("en")
    assert i18n.shown(payload) is payload


def test_a_text_without_a_translation_has_its_values(german):
    text = msg("frame.close.downloads", number=number(1500), games="A")
    assert i18n.shown(text) == "1.500 downloads are not finished: A."


# --- saved messages -------------------------------------------------------------------


def test_a_record_holds_everything_inside(german):
    text = msg(
        "common.named_reason",
        name=msg_list(["A", release()], "and"),
        reason=msg_join([msg_count("tray.status.downloads", 2), size_text(1.5, "gb")]),
    )
    saved = json.loads(record_text(text))
    assert saved["text"] == text
    again = read_message(str.__str__(text), saved)
    assert again == text
    assert i18n.shown(again) == i18n.shown(text)
    assert i18n.shown(again) == "A und wLib 2.2 ist da – 2 Downloads! 1,5 GB frei"


@pytest.mark.parametrize(
    "record",
    [
        None,
        "",
        "{",
        "[]",
        5,
        {},
        {"text": "Saved"},
        {"name": "tray.quit", "values": {}},
        # An older wLib wrote another reason beside it.
        {"name": "tray.quit", "values": {}, "text": "Quit wLib"},
        {"name": "tray.gone", "values": {}, "text": "Saved"},
        {"name": 5, "values": {}, "text": "Saved"},
        {"name": "tray.quit", "values": [], "text": "Saved"},
        {"name": "tray.quit", "values": {"a": None}, "text": "Saved"},
        # The text has got another value since.
        {"name": "tray.release", "values": {}, "text": "Saved"},
        {"name": "tray.status.downloads", "values": {}, "text": "Saved"},
        {"name": "tray.quit", "values": {}, "count": "2", "text": "Saved"},
        {"parts": "ab", "separator": " ", "text": "Saved"},
        {"parts": ["Something else"], "separator": " ", "text": "Saved"},
        {"parts": [{"number": "1"}], "separator": " ", "text": "Saved"},
    ],
)
def test_a_record_that_cannot_be_used_gives_the_saved_text(german, record):
    text = read_message("Saved", record)
    assert text == "Saved" and i18n.shown(text) == "Saved"


def test_a_changed_english_text_keeps_the_saved_words(german):
    record = {"name": "tray.quit", "values": {}, "text": "End wLib"}
    text = read_message("End wLib", record)
    assert text == "End wLib" and i18n.shown(text) == "wLib beenden"


def test_plain_text_has_no_record():
    assert to_record("Permission denied") == {} and record_text("") == ""


def test_a_record_inside_itself_ends():
    record: dict[str, object] = {"text": "Saved", "separator": " "}
    record["parts"] = [record]
    assert read_message("Saved", record) == "Saved"


# --- the English file -----------------------------------------------------------------


def test_a_broken_english_file_is_read_as_far_as_it_goes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(messages, "locales_dir", lambda: str(tmp_path))
    monkeypatch.setattr(messages, "strict", False)
    for content, expected, line in (
        ('{\n"tray.quit": "Quit",\n"a.b": 5\n}', "Quit", ""),
        ('{\n"tray.quit": "Quit"\n"a.b": "x"\n}', "tray.quit", "no comma at the end"),
        (None, "tray.quit", "Could not read the English texts"),
    ):
        path = tmp_path / "en.json"
        path.unlink(missing_ok=True)
        if content is not None:
            path.write_text(content, encoding="utf-8")
        monkeypatch.setattr(messages, "_english", None)
        assert msg("tray.quit") == expected
        assert isinstance(msg("tray.quit"), Message)
        assert line in capsys.readouterr().out


def test_an_unknown_name_or_value_is_an_error_in_tests():
    for call in (
        lambda: msg("tray.nothing"),
        lambda: msg("tray.release"),
        lambda: msg_count("tray.quit", 2),
    ):
        with pytest.raises(KeyError):
            call()
