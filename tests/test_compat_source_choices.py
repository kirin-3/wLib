# SPDX-License-Identifier: GPL-3.0-or-later
"""The compatibility check permits only source differences an explicit choice explains."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "compat_check.py"


@pytest.fixture(scope="module")
def compat_check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("compat_check_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


F95_OFF_GAME = {
    "title": "F95 Off",
    "f95_url": "https://f95zone.to/threads/some-game.100014/",
    "links": [{"source": "ryuugames", "id": "4246", "url": ""}],
    "ignored_sources": '["f95:100014"]',
}


def test_saved_f95_key_explains_only_its_removal(compat_check):
    reasons = compat_check._source_choice_reasons([F95_OFF_GAME], {})
    choice = reasons["F95 Off"]
    assert choice.keys == frozenset({"f95:100014"})
    old = {"sources": ["f95:100014", "ryuugames:4246"], "latest_site": "f95"}
    disabled = {"sources": ["ryuugames:4246"], "latest_site": "ryuugames"}
    assert compat_check._explained_by(disabled, old, choice)
    assert not compat_check._explained_by(
        {**disabled, "latest_site": "vndb"}, old, choice
    )
    # Restored: the same sources as the baseline need no explanation.
    assert (
        compat_check._source_use_problems(
            {"F95 Off": old}, {"F95 Off": old}, reasons, set()
        )
        == []
    )
    # An unrelated difference still fails.
    lost_ryuu = {"sources": [], "latest_site": ""}
    assert not compat_check._explained_by(lost_ryuu, old, choice)
    assert compat_check._source_use_problems(
        {"F95 Off": lost_ryuu}, {"F95 Off": old}, reasons, set()
    )


def test_device_override_decides_the_sites_off(compat_check):
    game = {
        "title": "DLsite Game",
        "f95_url": "",
        "links": [{"source": "dlsite", "id": "RJ01", "url": ""}],
    }
    shared = {"sources_off": '["vndb"]'}
    assert compat_check._source_choice_reasons([game], shared) == {}
    override = {
        **shared,
        "sources_override_enabled": "true",
        "sources_off_override": '["dlsite"]',
    }
    choice = compat_check._source_choice_reasons([game], override)["DLsite Game"]
    assert choice.sites == frozenset({"dlsite"})
    old = {"sources": ["dlsite:RJ01"], "latest_site": ""}
    assert compat_check._explained_by({"sources": []}, old, choice)
    assert not compat_check._explained_by(
        {"sources": [], "latest_site": "f95"}, old, choice
    )
    # A source of another site that appears here is not explained.
    assert not compat_check._explained_by({"sources": ["vndb:v1"]}, old, choice)
