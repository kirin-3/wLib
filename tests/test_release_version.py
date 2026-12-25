# SPDX-License-Identifier: GPL-3.0-or-later
import importlib.util
import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "check_release_version", ROOT / "scripts" / "check-release-version.py"
)
assert _spec is not None and _spec.loader is not None
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


def _repo(tmp_path: Path, app_version: str, manifest_version: str) -> Path:
    (tmp_path / "core").mkdir(exist_ok=True)
    (tmp_path / "extension").mkdir(exist_ok=True)
    (tmp_path / "core" / "app_version.py").write_text(
        f'APP_VERSION = "{app_version}"\n'
    )
    (tmp_path / "extension" / "manifest.json").write_text(
        json.dumps({"version": manifest_version})
    )
    return tmp_path


def _git(root: Path, *args: str) -> None:
    _ = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_release_version_check(tmp_path):
    root = _repo(tmp_path, "1.0.0", "2.0.0")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "one")
    _git(root, "tag", "v1.0.0")
    assert check.problems("v1.0.0", root) == []

    # Next release forgot both bumps.
    _ = (root / "README").write_text("x")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "two")
    _git(root, "tag", "v1.0.1")
    found = check.problems("v1.0.1", root)
    assert len(found) == 2
    assert "APP_VERSION 1.0.0" in found[0]
    assert "2.0.0" in found[1] and "v1.0.0" in found[1]

    _ = _repo(root, "1.0.1", "2.0.1")
    assert check.problems("v1.0.1", root) == []


def _name(text: str) -> str:
    return text.strip().lower().replace("_", "-").replace(".", "-")


def test_lock_file_keeps_the_exact_pins():
    # Bumping a pin in pyproject.toml without running `uv lock` (see
    # docs/build.md) would build releases with the old version.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wanted: dict[str, str] = {}
    for requirement in project["project"]["dependencies"]:
        specifier = requirement.split(";", 1)[0]
        if "==" in specifier:
            name, version = specifier.split("==", 1)
            wanted[_name(name)] = version.strip()
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {
        _name(package["name"]): package.get("version") for package in lock["package"]
    }
    assert wanted, "pyproject.toml has no exact pins"
    for name, version in wanted.items():
        assert locked.get(name) == version, (
            f"uv.lock: {name} {locked.get(name)} != {version}"
        )
    for package in lock["package"]:
        for wheel in package.get("wheels", []):
            assert wheel.get("hash", "").startswith("sha256:"), package["name"]


def _dependencies() -> dict[str, str]:
    """Package name to version specifier, from [project].dependencies."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    for requirement in project["project"]["dependencies"]:
        match = re.match(
            r"([\w.-]+)(?:\[[^\]]*\])?\s*([^;]*)", requirement, flags=re.ASCII
        )
        assert match is not None, requirement
        found[_name(match[1])] = match[2].strip()
    return found


@pytest.mark.parametrize(
    ("bindings", "libraries"),
    [("pyqt6", "pyqt6-qt6"), ("pyqt6-webengine", "pyqt6-webengine-qt6")],
)
def test_qt_bindings_and_libraries_have_the_same_minor_version(bindings, libraries):
    # Bindings with libraries of another minor version can fail to load.
    dependencies = _dependencies()
    versions: list[str] = []
    for name in (bindings, libraries):
        exact = re.fullmatch(r"==(\d+\.\d+)\.\d+", dependencies[name])
        assert exact is not None, f"{name} needs an exact pin: {dependencies[name]}"
        versions.append(exact[1])
    assert versions[0] == versions[1], (
        f"{bindings} {versions[0]} and {libraries} {versions[1]} do not belong together"
    )


def test_pywebview_stays_below_the_next_major_version():
    # wlib.sh installs from pyproject.toml, so the limit must be there.
    limits = [
        int(part.strip().removeprefix("<").split(".")[0])
        for part in _dependencies()["pywebview"].split(",")
        if re.fullmatch(r"<\d+(\.0)*", part.strip())
    ]
    assert limits, "pywebview has no upper limit"
    assert min(limits) <= 7


@pytest.mark.parametrize("minor", [12, 13, 14])
def test_every_dependency_installs_on_each_python_that_wlib_sh_takes(minor):
    # wlib.sh accepts a newer system Python than the builds use. A dependency
    # without a wheel for it stops the whole install.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    wheels = {
        _name(package["name"]): [w["url"].rsplit("/", 1)[1] for w in package["wheels"]]
        for package in lock["package"]
        if package.get("wheels")
    }

    def fits(filename: str) -> bool:
        python, abi = filename.removesuffix(".whl").split("-")[-3:-1]
        if "py3" in python.split("."):
            return True
        if python == f"cp3{minor}" and abi in (python, "abi3"):
            return True
        return abi == "abi3" and int(python.removeprefix("cp3")) <= minor

    for text in project["project"]["dependencies"]:
        requirement = Requirement(text)
        environment = {
            "python_version": f"3.{minor}",
            "python_full_version": f"3.{minor}.0",
            "sys_platform": "linux",
        }
        if requirement.marker and not requirement.marker.evaluate(environment):
            continue
        names = wheels[_name(requirement.name)]
        assert any(fits(name) for name in names), f"{text} on Python 3.{minor}"
