# SPDX-License-Identifier: GPL-3.0-or-later

import ast
import json
from pathlib import Path

import pytest

from core.sources.identity import (
    game_identities,
    has_version_source,
    source_in_use,
    sources_in_use,
)

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "source_in_use_cases.json").read_text(
        encoding="utf-8"
    )
)


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_sources_in_use(case: dict) -> None:
    game = case["game"]
    assert [ref.site for ref in sources_in_use(game)] == case["sources"]
    for ref in game_identities(game):
        assert source_in_use(game, ref) == (ref.site in case["sources"])
    assert (
        has_version_source(game, catalog_enabled=case["catalog_enabled"])
        == case["has_version_source"]
    )


def test_core_uses_only_current_source_rule() -> None:
    root = Path(__file__).resolve().parents[1]
    storage_modules = {
        "core/database.py",
        "core/lewdcorner.py",
        "core/library_backup.py",
        "core/library_sync.py",
        "core/sources/identity.py",
    }
    violations = []
    for path in (root / "core").rglob("*.py"):
        module = path.relative_to(root).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                func = node.func
                name = getattr(func, "id", getattr(func, "attr", ""))
                if name == "legacy_lc_active":
                    violations.append(f"{module}:{node.lineno}: legacy LC rule")
                if name == "get" and node.args:
                    key = node.args[0]
                else:
                    continue
            elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
                key = node.slice
            else:
                continue
            if (
                module not in storage_modules
                and isinstance(key, ast.Constant)
                and key.value == "lc_mode"
            ):
                violations.append(f"{module}:{node.lineno}: direct LC mode read")
    assert not violations, "\n".join(violations)
