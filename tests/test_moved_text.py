# SPDX-License-Identifier: GPL-3.0-or-later
"""Text of the Python files that were moved to `locales/en.json` stays there
(docs/localization.md, "Move the text of a file").

The files of the page have the same test in ui/src/i18n/movedFiles.test.ts.
"""

import ast
import json
import re
from pathlib import Path

import pytest

from core.translation_files import split_form

ROOT = Path(__file__).resolve().parents[1]
ENGLISH = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))

# Files whose whole text is in locales/en.json. Add a file here when its text moves.
MOVED = ("core/tray.py",)
# Names that no language translates.
SAME_EVERYWHERE = {"wLib"}
# Read by name in core/i18n.py and by the tools, not with t().
READ_BY_NAME = {"language.code", "language.name"}

READERS = {"t": False, "t_count": True}
NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9][a-z0-9_]*)+")


def _is_text(value: str) -> bool:
    """Words that a user can read: a capital letter at the start, or a space.
    Names, keys, paths and styles have neither."""
    if value.strip() in SAME_EVERYWHERE or not re.search(r"[A-Za-z]{2}", value):
        return False
    return bool(
        re.match(r"\s*[A-Z][a-z]", value) or re.search(r"[A-Za-z] [A-Za-z]", value)
    )


def _skipped(tree: ast.AST) -> set[ast.AST]:
    """Parts of a file whose text no user of the app reads: docstrings, type
    names in quotes, the log, and errors for developers. A line with
    `i18n-ignore` in a comment does not count either."""
    skipped: set[ast.AST] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skipped.update(ast.walk(first))
        if isinstance(node, ast.Raise):
            skipped.update(ast.walk(node))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in {"print", "getattr", "cast"}:
                skipped.update(ast.walk(node))
        if isinstance(node, (ast.AnnAssign, ast.arg)) and node.annotation:
            skipped.update(ast.walk(node.annotation))
    return skipped


def direct_texts(source: str) -> list[str]:
    tree = ast.parse(source)
    skipped = _skipped(tree)
    lines = source.splitlines()
    return [
        f"line {node.lineno}: {node.value!r}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node not in skipped
        and "i18n-ignore" not in lines[node.lineno - 1]
        and _is_text(node.value)
    ]


def wrong_names(source: str, english: dict[str, str]) -> list[str]:
    """Calls of t() and t_count() for a text that English does not have. The
    name must stand in the call; a part of it may come from a variable."""
    counted = {split_form(name)[0] for name in english if split_form(name)[1]}
    plain = {name for name in english if not split_form(name)[1]}
    wrong = []
    for node in ast.walk(ast.parse(source)):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in READERS
        ):
            continue
        known = counted if READERS[node.func.id] else plain
        pattern = _name_pattern(node.args[0]) if node.args else None
        if pattern is None or not any(pattern.fullmatch(name) for name in known):
            wrong.append(f"line {node.lineno}: {ast.unparse(node)}")
    return wrong


def _name_pattern(name: ast.expr) -> re.Pattern[str] | None:
    if isinstance(name, ast.Constant) and isinstance(name.value, str):
        return re.compile(re.escape(name.value))
    if isinstance(name, ast.JoinedStr):
        parts = [
            re.escape(str(part.value)) if isinstance(part, ast.Constant) else r"\w+"
            for part in name.values
        ]
        return re.compile("".join(parts)) if parts and parts[0] != r"\w+" else None
    return None


def unused_texts(english: dict[str, str], sources: list[str]) -> list[str]:
    """English texts whose name no code has. In a template like `stats.${kind}`
    each name that starts the same way counts as used."""
    code = "\n".join(sources)
    used = set(match.group() for match in NAME.finditer(code))
    begins = tuple(set(re.findall(r"[\"'`]([a-z][a-z0-9_.]*\.)(?:\$\{|\{)", code)))
    return [
        name
        for name in english
        if name not in READ_BY_NAME
        and split_form(name)[0] not in used
        and name not in used
        and not (begins and name.startswith(begins))
    ]


def code_files() -> list[Path]:
    ui = ROOT / "ui" / "src"
    return [
        ROOT / "main.py",
        *(ROOT / "core").rglob("*.py"),
        *(
            path
            for ending in ("*.ts", "*.vue")
            for path in ui.rglob(ending)
            if ".test." not in path.name
        ),
    ]


# --- the real files -----------------------------------------------------------------


@pytest.mark.parametrize("name", MOVED)
def test_a_moved_file_has_no_text_of_its_own(name):
    found = direct_texts((ROOT / name).read_text(encoding="utf-8"))
    assert not found, (
        f"{name} has text that no language can translate. Put it into "
        + "locales/en.json and read it with t() (docs/localization.md)."
    )


def test_python_asks_only_for_texts_that_english_has():
    for path in (ROOT / "main.py", *(ROOT / "core").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "i18n" in source and path.name not in {"i18n.py", "language.py"}:
            assert not wrong_names(source, ENGLISH), path


def test_english_has_no_text_that_no_code_uses():
    sources = [path.read_text(encoding="utf-8") for path in code_files()]
    assert unused_texts(ENGLISH, sources) == []


# --- the test itself ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ('items.append(TrayItem(OPEN, "Open wLib"))', True),
        ('text = f"{count} games are running"', True),
        ('JOBS = {"install": "Installing"}', True),
        ('label = "still waiting"', True),
        ('label = "wLib"', False),
        ('icon = "wlib-tray.png"', False),
        ('print(f"[wLib] Could not read the tray menu: {exc}")', False),
        ('raise RuntimeError("Create the icon first")', False),
        ('def run():\n    """Show the menu."""', False),
        ('line = " · ".join(parts)', False),
        ('name = "Some Tool"  # i18n-ignore: a name', False),
        ('text = t("tray.open")', False),
    ],
)
def test_text_in_the_code_is_found(line, found):
    assert bool(direct_texts(line)) is found


@pytest.mark.parametrize(
    ("line", "wrong"),
    [
        ('t("tray.open")', False),
        ('t("tray.opne")', True),
        ('t("tray.status.downloads")', True),
        ('t_count("tray.status.downloads", 2)', False),
        ('t_count("tray.open", 2)', True),
        ('t(f"common.size.{unit}")', False),
        ('t(f"common.sizes.{unit}")', True),
        ("t(name)", True),
    ],
)
def test_a_wrong_name_is_found(line, wrong):
    assert bool(wrong_names(line, ENGLISH)) is wrong


def test_an_unused_text_is_found():
    english = {"a.open": "x", "a.games_one": "x", "a.games_other": "x", "b.x": "x"}
    assert unused_texts(english, ['t("a.open")', "tCount('a.games', 2)"]) == ["b.x"]
    assert unused_texts(english, ["t(`b.${kind}`)", "a.games a.open"]) == []
