# SPDX-License-Identifier: GPL-3.0-or-later
"""The verification references stay apart, and no check passes without its
baseline or outside its temporary data folder."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _load(name: str) -> ModuleType:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        f"{name}_under_test", SCRIPTS / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tools() -> ModuleType:
    return _load("compat_tools")


@pytest.fixture(scope="module")
def compat_check() -> ModuleType:
    return _load("compat_check")


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=SCRIPTS.parent,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()


def test_references_are_separate_values(tools: ModuleType) -> None:
    assert tools.BASELINE_TAG.startswith("v")
    assert len(tools.PRE_MILESTONE_REF) == 40
    assert tools.PRE_MILESTONE_REF != tools.BASELINE_TAG
    assert isinstance(tools.DATASET_SEED, int)


def test_references_name_real_revisions(tools: ModuleType) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    if _git("rev-parse", "--is-shallow-repository") != "false":
        pytest.skip("a shallow clone has no history to resolve")
    baseline = _git("rev-parse", f"{tools.BASELINE_TAG}^{{commit}}")
    if not baseline:
        pytest.skip("this clone has no release tags")
    reference = _git("rev-parse", f"{tools.PRE_MILESTONE_REF}^{{commit}}")
    assert reference == tools.PRE_MILESTONE_REF
    # The reference is no release: it lies between v1.3.0 and v2.0.0.
    assert reference != baseline
    before = _git("rev-parse", "v1.3.0^{commit}")
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", before, reference],
        cwd=SCRIPTS.parent,
        check=False,
    )
    assert result.returncode == 0


def test_release_at_least(tools: ModuleType) -> None:
    assert tools.release_at_least("v2.0.0", "v2.0.0")
    assert tools.release_at_least("v2.10.0", "v2.9.0")
    assert not tools.release_at_least("v1.3.0", "v2.0.0")
    assert not tools.release_at_least("current", "v2.0.0")


def test_json_columns_compare_by_value(compat_check: ModuleType) -> None:
    same = compat_check._same
    assert same('{"title":"f95"}', '{"title": "f95"}')
    assert same('["a","b"]', '["a", "b"]')
    assert not same('["a","b"]', '["b", "a"]')
    assert not same('{"title":"f95"}', '{"title": "lc"}')
    assert not same('{"title":"f95"}', "")
    assert not same("a b", "ab")


def test_missing_baseline_fails_the_run(
    compat_check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    @contextmanager
    def no_tree(tag: str, scratch: Path) -> Iterator[object]:
        raise compat_check.TreeBuildError("the tag does not exist")
        yield  # pragma: no cover

    ran: list[str] = []
    monkeypatch.setattr(compat_check, "release_tree", no_tree)
    monkeypatch.setattr(
        compat_check,
        "CHECKS",
        {"probe": lambda *args: ran.append("probe") or []},
    )
    assert compat_check.main(["--baseline", "v0.0.0"]) == 1
    assert ran == []
    assert "FAIL could not build v0.0.0" in capsys.readouterr().err


def test_check_outside_its_data_folder_fails_the_run(
    compat_check: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    @contextmanager
    def this_tree(tag: str, scratch: Path) -> Iterator[object]:
        yield compat_check.current_tree()

    def leaks(tree: object, home: object) -> None:
        raise compat_check.NotIsolated("current uses the data folder /real")

    ran: list[str] = []
    monkeypatch.setattr(compat_check, "release_tree", this_tree)
    monkeypatch.setattr(compat_check, "check_isolated", leaks)
    monkeypatch.setattr(
        compat_check,
        "CHECKS",
        {"probe": lambda *args: ran.append("probe") or []},
    )
    assert compat_check.main([]) == 1
    assert ran == []
    assert "data folder /real" in capsys.readouterr().err


def test_isolation_check_reads_the_backend_data_folder(
    tools: ModuleType, tmp_path: Path
) -> None:
    tree = tools.current_tree()
    home = tools.new_home(tmp_path, "where")
    tools.check_isolated(tree, home)

    @dataclass
    class Elsewhere(tools.Home):
        other: Path = tmp_path

        def env(self) -> dict[str, str]:
            env = super().env()
            env["WLIB_DATA_DIR"] = str(self.other / "elsewhere")
            return env

    with pytest.raises(tools.NotIsolated):
        tools.check_isolated(tree, Elsewhere(home.path, tmp_path))


def test_optional_regressions_and_incomplete_samples_block_verification():
    bench = _load("bench_compare")
    metric = "disk.package_bytes"
    base = {metric: {"median": 0, "min": 0, "max": 0}}
    current = {metric: {"median": 500, "min": 400, "max": 600}}
    args = {"tolerance": 0.1, "floor": 2}
    steady = bench.compare(base, base, accepted={}, **args)
    for accepted in ({}, {metric: "  "}):
        optional = bench.compare(base, current, accepted=accepted, **args)
        assert bench.gate_status(steady, optional) == 2
    assert bench.gate_status(steady, []) == 1
    with pytest.raises(ValueError, match="Incomplete"):
        bench._summary([{metric: 123}, {}])


@pytest.mark.parametrize("stage", ["prepare", "measure"])
def test_benchmark_refuses_a_real_library(stage, tmp_path):
    bench = _load("bench_library_scale")
    folder = tmp_path / "data"
    folder.mkdir()
    db = folder / "wlib.db"
    db.write_bytes(b"untouched")
    with pytest.raises(SystemExit, match="benchmark"):
        bench.main(
            ["--profile", "source-rich", "--stage", stage, "--data-dir", str(folder)]
        )
    assert db.read_bytes() == b"untouched"
