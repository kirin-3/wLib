# SPDX-License-Identifier: GPL-3.0-or-later

import ast
import json
from pathlib import Path

import pytest

from core.sources.identity import (
    game_identities,
    has_check_source,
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
    off = case.get("sources_off", [])
    assert [ref.site for ref in sources_in_use(game, off=off)] == case["sources"]
    for ref in game_identities(game):
        assert source_in_use(game, ref, off=off) == (ref.site in case["sources"])
    assert has_check_source(game, off=off) == case["has_check_source"]


def test_sources_off_setting_is_read_and_cached() -> None:
    from core import database
    from core.source_choices import normalize_sources_off, sites_off

    database.init_db()
    game = {
        "f95_url": "https://f95zone.to/threads/100/",
        "links": [{"source": "vndb", "id": "v42", "url": "https://vndb.org/v42"}],
    }
    assert [ref.site for ref in sources_in_use(game)] == ["f95", "vndb"]
    database.update_setting("sources_off", '["vndb", "fanza", "F95"]')
    assert sites_off() == {"f95", "vndb"}
    assert sources_in_use(game) == []
    database.update_setting("sources_off", "[]")
    assert [ref.site for ref in sources_in_use(game)] == ["f95", "vndb"]
    assert normalize_sources_off("not json") == []
    assert normalize_sources_off(["ryuugames", "dlsite", 3]) == ["dlsite", "ryuugames"]
    assert normalize_sources_off(["animesharing", "steam", "itch"]) == [
        "steam",
        "itch",
        "animesharing",
    ]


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
