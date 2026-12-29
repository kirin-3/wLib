# SPDX-License-Identifier: GPL-3.0-or-later
"""The tool for the language files (scripts/locales.py), and the real files."""

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from itertools import groupby
from pathlib import Path

import pytest

from core import translation_files as files

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "locales.py"


def _load():
    spec = importlib.util.spec_from_file_location("wlib_locales_script", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


locales = _load()
ENGLISH = {
    "language.code": "en",
    "language.name": "English",
    "a.open": "Open",
    "a.range": "{{start}} to {{end}}",
    "a.games_one": "{{count}} game",
    "a.games_other": "{{count}} games",
}


@pytest.fixture
def folder(tmp_path):
    write(tmp_path, "en", ENGLISH)
    return tmp_path


def write(folder, code, texts):
    (folder / f"{code}.json").write_bytes(files.write_text(texts).encode())


def read(folder, code):
    return json.loads((folder / f"{code}.json").read_text(encoding="utf-8"))


def run(folder, *arguments):
    return locales.main(["--folder", str(folder), *arguments])


# --- new ----------------------------------------------------------------------


def test_new_makes_a_file_with_every_text_and_its_own_forms(folder, capsys):
    assert run(folder, "new", "pl", "Polski") == 0
    assert read(folder, "pl") == {
        "language.code": "pl",
        "language.name": "Polski",
        "a.open": "",
        "a.range": "",
        "a.games_one": "",
        "a.games_few": "",
        "a.games_many": "",
    }
    assert run(folder, "check") == 0
    assert "pl: 0 of 5 texts are translated (0 %)" in capsys.readouterr().out
    assert run(folder, "fill") == 0
    assert "up to date" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("code", "name", "words"),
    [
        ("xx", "Xx", "core/translation_files.py"),
        ("ar", "x", "right to left"),
        ("TR", "x", "no language code"),
        ("../de", "x", "no language code"),
        ("de", " ", "own words"),
        ("en", "English", "is there already"),
    ],
)
def test_new_refuses_and_makes_no_file(folder, capsys, code, name, words):
    assert run(folder, "new", code, name) == 1
    output = capsys.readouterr()
    assert words in output.out + output.err
    assert [path.name for path in folder.iterdir()] == ["en.json"]
    assert read(folder, "en") == ENGLISH


# --- check --------------------------------------------------------------------


def test_check_names_the_file_the_line_and_the_text(folder, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    write(
        folder,
        "de",
        {
            "language.code": "de",
            "language.name": "Deutsch",
            "a.open": "100 % offen",
            "a.range": "{{start}} bis {{ende}}",
        },
    )
    assert run(folder, "check") == 1
    line = (
        f"{folder / 'de.json'}:5: a.range: This text has {{{{ende}}}}, but English "
        + "has {{end}}."
    )
    output = capsys.readouterr().out
    assert line in output and "::error" not in output
    assert "de: 1 of 4 texts are translated (25 %)" in output
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    (folder / "de.json").write_text('{\n  "a": "100 %"\n  "b": ""\n}')
    assert run(folder, "check") == 1
    shown = str(folder / "de.json").replace(":", "%3A")
    assert (
        f"::error file={shown},line=2::There is no comma at the end of " + "this line."
    ) in capsys.readouterr().out


def test_an_annotation_hides_what_github_reads_as_a_command():
    assert locales._annotation("5 %\nx") == "5 %25%0Ax"


# --- fill ---------------------------------------------------------------------


def test_fill_keeps_translations_and_adds_the_forms_of_each_language(folder):
    write(
        folder, "tr", {"language.code": "tr", "language.name": "Türkçe", "a.open": "Aç"}
    )
    write(folder, "zh-CN", {"language.code": "zh-CN", "language.name": "简体中文"})
    english = {**ENGLISH, "a.new": "New"}
    del english["a.range"]
    write(folder, "en", english)
    assert run(folder, "fill") == 0
    assert list(read(folder, "tr").items()) == [
        ("language.code", "tr"),
        ("language.name", "Türkçe"),
        ("a.open", "Aç"),
        ("a.games_one", ""),
        ("a.games_other", ""),
        ("a.new", ""),
    ]
    assert [name for name in read(folder, "zh-CN") if "games" in name] == [
        "a.games_other"
    ]
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    assert run(folder, "fill") == 0
    assert before == {path.name: path.read_bytes() for path in folder.iterdir()}
    # A text that English lost goes.
    write(folder, "tr", {**read(folder, "tr"), "a.gone": "x"})
    assert run(folder, "fill") == 0
    assert "a.gone" not in read(folder, "tr")


def test_fill_changes_no_file_when_one_cannot_be_read(folder, capsys):
    write(folder, "de", {"language.code": "de", "language.name": "Deutsch"})
    (folder / "tr.json").write_text('{\n  "a": "x"\n  "b": "y"\n}')
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    assert run(folder, "fill") == 1
    output = capsys.readouterr()
    assert "tr.json, line 2" in output.out + output.err
    assert before == {path.name: path.read_bytes() for path in folder.iterdir()}


# --- outdated -------------------------------------------------------------------


def git(folder, *arguments):
    subprocess.run(
        [
            "git",
            *("-c", "user.name=t", "-c", "user.email=t@example.com"),
            *("-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"),
            *arguments,
        ],
        cwd=folder,
        check=True,
        capture_output=True,
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_outdated_lists_translations_of_changed_english(folder, capsys):
    turkish = {
        "language.code": "tr",
        "language.name": "Türkçe",
        "a.open": "Aç",
        "a.range": "{{start}} - {{end}}",
        "a.games_one": "{{count}} oyun",
        "a.games_other": "",
    }
    write(folder, "tr", turkish)
    git(folder, "init", "-q")
    git(folder, "add", ".")
    git(folder, "commit", "-qm", "x")
    git(folder, "tag", "v1")
    assert run(folder, "outdated", "tr", "--since", "v1") == 0
    _ = capsys.readouterr()

    write(
        folder,
        "en",
        {
            **ENGLISH,
            "a.open": "Open wLib",
            "a.range": "From {{start}} to {{end}}",
            "a.games_one": "{{count}} title",
            "a.games_other": "{{count}} titles",
            "a.new": "New",
        },
    )
    # This one was translated again.
    write(folder, "tr", {**turkish, "a.open": "wLib'i aç", "a.new": "Yeni"})
    assert locales.outdated(folder, "tr", "v1") == [
        locales.Outdated(
            "a.range",
            "{{start}} to {{end}}",
            "From {{start}} to {{end}}",
            "{{start}} - {{end}}",
        ),
        locales.Outdated(
            "a.games_one", "{{count}} game", "{{count}} title", "{{count}} oyun"
        ),
    ]
    _ = run(folder, "outdated", "tr", "--since", "v1")
    output = capsys.readouterr().out
    assert "From {{start}} to {{end}}" in output and "{{count}} oyun" in output
    for since, code in (("v9", "tr"), ("--all", "tr"), ("v1", "de"), ("v1", "en")):
        with pytest.raises(locales.Refused):
            locales.outdated(folder, code, since)


# --- the test language ------------------------------------------------------------


def test_the_test_language_passes_the_check(folder, tmp_path):
    target = tmp_path / "out"
    assert run(folder, "pseudo", str(target)) == 0
    raw = files.parse((target / "en-XA.json").read_bytes())
    result = files.check(raw, files.Source(ENGLISH), "en-XA")
    assert not result.problems and result.translated == result.needed
    text = result.texts["a.range"]
    assert text.startswith("[{{start}} ţö {{end}}") and text.endswith("š]")


# --- the real files ---------------------------------------------------------------


def test_the_language_files_of_wlib_pass_the_check(capsys):
    assert locales.main(["check"]) == 0, capsys.readouterr().out


def test_fill_would_change_no_language_file_of_wlib(tmp_path, capsys):
    """After a change of `locales/en.json`: python3 scripts/locales.py fill"""
    copy = shutil.copytree(ROOT / "locales", tmp_path / "locales")
    assert run(copy, "fill") == 0
    assert "up to date" in capsys.readouterr().out, "Run scripts/locales.py fill"


@pytest.mark.parametrize(
    ("old", "new"),
    [("{{count}} download", "{{count} download"), ('"Open wLib",', '"Open wLib"')],
)
def test_a_wrong_edit_of_the_english_file_fails(tmp_path, old, new):
    copy = shutil.copytree(ROOT / "locales", tmp_path / "locales")
    text = (copy / "en.json").read_text(encoding="utf-8")
    assert old in text
    (copy / "en.json").write_bytes(text.replace(old, new, 1).encode())
    assert run(copy, "check") == 1
    # Another layout is a change that fill would make.
    (copy / "en.json").write_bytes(text.replace("  ", "    ", 1).encode())
    assert locales.fill(copy) == [copy / "en.json"]


def test_the_tool_runs_without_the_packages_of_wlib():
    done = subprocess.run(
        [sys.executable, "-S", "-I", str(SCRIPT), "check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr


# --- the guide for translators ------------------------------------------------------


def test_the_examples_in_the_guide_pass_the_check():
    guide = (ROOT / "locales" / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)```", guide, re.DOTALL)
    assert len(blocks) == 5
    head = '"language.code": "tr",\n"language.name": "Türkçe",\n'
    source = locales.read_source(ROOT / "locales")
    for block in blocks:
        raw = files.parse(("{\n" + head + block.rstrip().rstrip(",") + "\n}").encode())
        assert files.check(raw, source, "tr").problems == (), block


def test_the_messages_in_the_guide_are_those_of_the_check():
    guide = (ROOT / "locales" / "README.md").read_text(encoding="utf-8")
    source = locales.read_source(ROOT / "locales")
    english = source.texts
    name = "stats.no_play.title"
    base = files.write_text({"language.code": "tr", "language.name": "x", name: "y"})

    def message(text):
        return files.check(files.parse(text.encode()), source).problems[0].message

    def translated(name, text):
        return message(base.replace(f'"{name}": "y"', f'"{name}": "{text}"'))

    assert "{{period}}" in english[name]
    said = [
        message(base.replace('"tr",', '"tr"')),
        message(base.replace('"y"', '"y",')),
        message(base.replace('"y"', '"y "z" y"')),
        translated(name, "{{peroid}}"),
        message(base.replace(f'"{name}": "y"', '"stats.recap.lead": "{{time}}"')),
        message(base.replace(name, "zzz.qqq")),
    ]
    table = guide.split("| Message |")[1].replace("\\<", "<").replace("\\>", ">")
    for text in said:
        assert text in table


def test_each_area_is_one_block_and_internal_is_the_last():
    names = [name for name in locales.read_source(ROOT / "locales").texts]
    areas = [area for area, _names in groupby(name.split(".")[0] for name in names)]
    assert len(areas) == len(set(areas))
    assert areas[-1] == "internal"


def test_the_guide_names_every_area():
    guide = (ROOT / "locales" / "README.md").read_text(encoding="utf-8")
    table = guide.partition("## Where a text is used")[2].partition("\n\nWhen")[0]
    named = set(re.findall(r"`(\w+)`", re.sub(r"(?m)^(\|[^|]*\|).*", r"\1", table)))
    used = {name.split(".")[0] for name in locales.read_source(ROOT / "locales").texts}
    assert named == used - {"language"}
