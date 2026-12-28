# SPDX-License-Identifier: GPL-3.0-or-later
"""Lists the texts that a commit took out of the Python code and that
neither the code nor `locales/en.json` has word for word.

    uv run python scripts/moved_message_diff.py <commit>
    uv run python scripts/moved_message_diff.py          # what is not committed yet

A value counts as the same text, whatever its name is. What is listed was built
from pieces: compare it by hand with its new texts.
"""

import ast
import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import test_moved_text as rule  # noqa: E402


def git(*arguments: str) -> str:
    result = subprocess.run(
        ("git", *arguments), cwd=ROOT, capture_output=True, text=True, check=False
    )
    return result.stdout if result.returncode == 0 else ""


def template(node: ast.AST) -> str | None:
    """The text of a string with `{}` for each value; None for other code."""
    match node:
        case ast.Constant(value=str() as text):
            return text
        case ast.JoinedStr(values=values):
            return "".join(
                part.value if isinstance(part, ast.Constant) else "{}"  # type: ignore[misc]
                for part in values
            )
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            sides = template(left), template(right)
            if sides == (None, None):
                return None
            return "".join("{}" if side is None else side for side in sides)
        case _:
            return None


def texts(source: str) -> Iterator[tuple[int, str]]:
    tree = ast.parse(source)
    skipped, ignored = rule._skipped(tree), rule._ignored_lines(tree, source)
    waiting: list[ast.AST] = [tree]
    while waiting:
        node = waiting.pop()
        text = template(node)
        if text is None:
            waiting += ast.iter_child_nodes(node)
            continue
        if node not in skipped and node.lineno not in ignored:  # type: ignore[attr-defined]
            if rule._is_text(text, "{}" in text):
                yield node.lineno, text  # type: ignore[attr-defined]
        if isinstance(node, ast.JoinedStr):
            waiting += [
                part.value
                for part in node.values
                if isinstance(part, ast.FormattedValue)
            ]


def missing(old: str, new: str, english: dict[str, str]) -> list[tuple[int, str]]:
    kept: set[str | None] = {
        re.sub(r"\{\{\w+\}\}", "{}", text) for text in english.values()
    }
    kept |= {template(node) for node in ast.walk(ast.parse(new))}
    return sorted({(line, text) for line, text in texts(old) if text not in kept})


def main(arguments: list[str]) -> None:
    read: Callable[[str], str]
    if arguments:
        commit = arguments[0]
        before = f"{commit}^"
        read = lambda name: git("show", f"{commit}:{name}")  # noqa: E731
        changed = git("diff", "--name-only", before, commit)
    else:
        before = "HEAD"
        read = lambda name: (  # noqa: E731
            (ROOT / name).read_text("utf-8") if (ROOT / name).is_file() else ""
        )
        changed = git("diff", "--name-only", "HEAD")
    english = json.loads(read("locales/en.json"))
    count = 0
    for name in changed.splitlines():
        if not name.endswith(".py") or not name.startswith(("core/", "main.py")):
            continue
        for line, text in missing(git("show", f"{before}:{name}"), read(name), english):
            print(f"{name}:{line}: {text!r}")
            count += 1
    print(f"{count} texts")


if __name__ == "__main__":
    main(sys.argv[1:])
