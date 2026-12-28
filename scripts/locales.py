#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Work with the language files in `locales/` (docs/localization.md).

    python3 scripts/locales.py new tr Türkçe       a file for a new language
    python3 scripts/locales.py check               the mistakes, with their lines
    python3 scripts/locales.py fill                add and remove texts in all files
    python3 scripts/locales.py outdated tr --since v2.2.0
                                                   translations of changed English
    python3 scripts/locales.py pseudo FOLDER       a test language, to try in wLib

It needs only Python, because the check runs in CI without an install.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import translation_files as files  # noqa: E402

LOCALES = ROOT / "locales"
PSEUDO_CODE = "en-XA"


class Refused(Exception):
    """The command cannot run; the text says why."""


def read_source(folder: Path) -> files.Source:
    raw = files.parse(files.read_bytes(files.file_path(str(folder), "en")))
    if raw.broken:
        raise Refused("en.json cannot be read. Run the check first.")
    return files.Source(files.strings(raw))


def write_file(path: Path, texts: dict[str, str]) -> None:
    _ = path.write_text(files.write_text(texts), encoding="utf-8", newline="\n")


# --- new --------------------------------------------------------------------


def new(folder: Path, code: str, name: str) -> Path:
    path = Path(files.file_path(str(folder), code))
    if not files.valid_code(code):
        raise Refused(f'"{code}" is no language code. Write it like "tr" or "zh-CN".')
    if files.language_rule(code) is None:
        raise Refused(files.missing_rule(code))
    # Windows and macOS do not tell TR.json from tr.json.
    if path.name.lower() in {item.name.lower() for item in folder.iterdir()}:
        raise Refused(f"{path.name} is there already.")
    if not name.strip():
        raise Refused("Give the name of the language in its own words.")
    texts = files.filled(files.RawFile({}, {}), read_source(folder), code)
    write_file(path, {**texts, files.CODE_KEY: code, files.NAME_KEY: name.strip()})
    return path


# --- check ------------------------------------------------------------------


@dataclass(frozen=True)
class FileResult:
    path: Path
    problems: tuple[files.Problem, ...]
    # "tr: 20 of 180 texts are translated (11 %)", or "".
    share: str = ""


def check(folder: Path) -> list[FileResult]:
    english = Path(files.file_path(str(folder), "en"))
    raw = files.parse(files.read_bytes(str(english)))
    results = [FileResult(english, tuple(files.check_source(raw)))]
    source = files.Source(files.strings(raw))
    for path in sorted(folder.glob("*.json")):
        if path == english:
            continue
        found = files.check(files.parse(files.read_bytes(str(path))), source, path.stem)
        share = ""
        if not found.broken:
            # Never 100 % for a file that still lacks a text.
            percent = found.translated * 100 // max(1, found.needed)
            share = (
                f"{path.stem}: {found.translated} of {found.needed} texts are "
                + f"translated ({percent} %)"
            )
        results.append(FileResult(path, found.problems, share))
    return results


def _annotation(text: str) -> str:
    """GitHub reads these characters as part of the command."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _shown_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def print_check(results: list[FileResult], *, github: bool) -> bool:
    """Print the mistakes; True when there is none."""
    count = 0
    for result in results:
        path = _shown_path(result.path)
        for problem in result.problems:
            count += 1
            name = f"{problem.name}: " if problem.name else ""
            line = max(1, problem.line)
            print(f"{path}:{line}: {name}{problem.message}")
            if github:
                place = path.replace(",", "%2C").replace(":", "%3A")
                print(
                    f"::error file={place},line={line}::"
                    + _annotation(f"{name}{problem.message}")
                )
    for result in results:
        if result.share:
            print(result.share)
    print(f"{count} {'mistake' if count == 1 else 'mistakes'}")
    return not count


# --- fill -------------------------------------------------------------------


def fill(folder: Path) -> list[Path]:
    """Bring every file up to date with English; the files that changed."""
    source = read_source(folder)
    pending: list[tuple[Path, dict[str, str]]] = []
    for path in sorted(folder.glob("*.json")):
        data = files.read_bytes(str(path))
        raw = files.parse(data)
        # Writing the file would throw something away.
        if raw.problems:
            first = raw.problems[0]
            raise Refused(f"{path.name}, line {first.line}: {first.message}")
        for name, text in raw.texts.items():
            if not isinstance(text, str):
                raise Refused(
                    f"{path.name}, line {raw.lines[name]}: This is not a text in "
                    + "quotation marks."
                )
        if files.language_rule(path.stem) is None:
            raise Refused(files.missing_rule(path.stem))
        texts = files.filled(raw, source, path.stem)
        if files.write_text(texts).encode() != data:
            pending.append((path, texts))
    for path, texts in pending:
        write_file(path, texts)
    return [path for path, _ in pending]


# --- outdated ---------------------------------------------------------------


@dataclass(frozen=True)
class Outdated:
    name: str
    old_english: str
    new_english: str
    translation: str


def outdated(folder: Path, code: str, since: str) -> list[Outdated]:
    """Translations that stayed the same while their English changed."""

    def old(name: str) -> dict[str, str]:
        # `./` is the folder where git runs.
        done = subprocess.run(
            ["git", "show", f"{since}:./{name}.json"],
            cwd=folder,
            capture_output=True,
            check=False,
        )
        if done.returncode:
            reason = done.stderr.decode(errors="replace").strip()
            raise Refused(f"{since} has no {name}.json that git can read: {reason}")
        return files.strings(files.parse(done.stdout))

    if since.startswith("-"):
        raise Refused(f'"{since}" is no version.')
    path = Path(files.file_path(str(folder), code))
    if code == files.SOURCE_CODE or not files.valid_code(code) or not path.is_file():
        raise Refused(f"There is no translation {code}.json.")
    english, old_english = read_source(folder).groups, files.Source(old("en")).groups
    now, before = files.strings(files.parse(files.read_bytes(str(path)))), old(code)
    found: list[Outdated] = []
    for name, translation in now.items():
        base, form = files.split_form(name)
        if base not in english or english[base].counted != bool(form):
            base, form = name, ""
        new_text, old_text = english.get(base), old_english.get(base)
        if not translation or new_text is None or old_text is None:
            continue
        if new_text.forms == old_text.forms or before.get(name) != translation:
            continue
        # A form that English has not got: show the general one.
        shown = form if form in new_text.forms else ("other" if form else "")
        found.append(
            Outdated(
                name,
                old_text.forms.get(shown, ""),
                new_text.forms.get(shown, ""),
                translation,
            )
        )
    return found


# --- pseudo -----------------------------------------------------------------

_ACCENTS = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "ÅƁÇÐÉƑĜĤÎĴĶĻṀÑÖÞǪŔŜŢÛṼŴẊÝŽåƀçðéƒĝĥîĵķļɱñöþǫŕšţûṽŵẋýž",
)
_KEPT = re.compile(r"(\{\{[^{}]*\}\}|</?[a-z][a-z0-9_]*>)")


def pseudo_text(text: str) -> str:
    """Marked, about 40 % longer and still readable. What stands outside the
    brackets on the page was not moved or is cut off."""
    parts = cast(list[str], _KEPT.split(text))
    letters = sum(len(part) for part in parts[::2])
    changed = "".join(
        part.translate(_ACCENTS) if index % 2 == 0 else part
        for index, part in enumerate(parts)
    )
    return f"[{changed}{'š' * max(1, round(letters * 0.4))}]"


def pseudo(folder: Path, target: Path) -> Path:
    texts = {
        name: pseudo_text(text) for name, text in read_source(folder).texts.items()
    }
    texts[files.CODE_KEY] = PSEUDO_CODE
    texts[files.NAME_KEY] = "[Test language]"
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{PSEUDO_CODE}.json"
    write_file(path, texts)
    return path


# --- the command line -------------------------------------------------------


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Work with the language files in locales/."
    )
    _ = parser.add_argument(
        "--folder", type=Path, default=LOCALES, help=argparse.SUPPRESS
    )
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("new", help="make the file of a new language")
    _ = command.add_argument("code", help='like "tr" or "zh-CN"')
    _ = command.add_argument("name", help="the language's own name for itself")
    _ = commands.add_parser("check", help="find mistakes in all files")
    _ = commands.add_parser("fill", help="add new texts and remove old ones")
    command = commands.add_parser("outdated", help="find translations of old English")
    _ = command.add_argument("code")
    _ = command.add_argument("--since", required=True, help="a tag, like v2.2.0")
    command = commands.add_parser("pseudo", help="write a test language")
    _ = command.add_argument("target", type=Path, help="the folder for en-XA.json")
    options = parser.parse_args(arguments)
    folder = cast(Path, options.folder)

    def run_new() -> int:
        path = new(folder, cast(str, options.code), cast(str, options.name))
        print(f"Made {_shown_path(path)}")
        return 0

    def run_check() -> int:
        github = os.environ.get("GITHUB_ACTIONS") == "true"
        return 0 if print_check(check(folder), github=github) else 1

    def run_fill() -> int:
        changed = fill(folder)
        for path in changed:
            print(f"Changed {_shown_path(path)}")
        if not changed:
            print("Every file is up to date.")
        return 0

    def run_outdated() -> int:
        found = outdated(folder, cast(str, options.code), cast(str, options.since))
        for item in found:
            print(item.name)
            print(f"  old English: {item.old_english}")
            print(f"  new English: {item.new_english}")
            print(f"  translation: {item.translation}")
        print(f"{len(found)} to look at")
        return 0

    def run_pseudo() -> int:
        print(f"Made {pseudo(folder, cast(Path, options.target))}")
        return 0

    commands_run: dict[str, Callable[[], int]] = {
        "new": run_new,
        "check": run_check,
        "fill": run_fill,
        "outdated": run_outdated,
        "pseudo": run_pseudo,
    }
    for stream in (sys.stdout, sys.stderr):
        # The console of Windows may not know every letter.
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            _ = reconfigure(errors="replace")
    try:
        return commands_run[cast(str, options.command)]()
    except (Refused, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
