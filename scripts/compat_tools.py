# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared helpers of the compatibility scripts.

A release tree is a temporary `git worktree` of a tag with its own venv,
built from that tag's `uv.lock` (or `requirements.txt` for tags before uv).
`tests/compat/probe.py` from this tree drives each tree's backend in a
temporary home folder, so no run touches a real library or opens a window.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
PROBE = ROOT_DIR / "tests" / "compat" / "probe.py"
FIXTURES_DIR = ROOT_DIR / "tests" / "compat" / "fixtures"
EXPECTED_DIR = ROOT_DIR / "tests" / "compat" / "expected"
# Three references, kept apart (verify-multisource-metadata-integration):
# - BASELINE_TAG: the newest stable release. Compatibility checks run against
#   it. Move it at each release.
# - PRE_MILESTONE_REF: the source revision measured before the multisource
#   metadata milestone. Benchmarks compare candidates against it. It is not a
#   release, and a compatibility check never uses it.
# - DATASET_SEED: the seed of every generated benchmark library and catalog,
#   so baseline and candidate runs measure identical inputs.
BASELINE_TAG = "v2.0.0"
OLDEST_TAG = "v0.4.0"
PRE_MILESTONE_REF = "df961a554039e2dca36ccb56d4316ebba7b1ce8e"
DATASET_SEED = 1

_STABLE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


class TreeBuildError(RuntimeError):
    """A release tree could not be checked out or its venv could not be built."""


@dataclass(frozen=True)
class Tree:
    """One wLib source tree and the Python that runs its backend."""

    name: str
    path: Path
    python: Path


def _version(tag: str) -> tuple[int, int, int] | None:
    match = _STABLE_TAG.match(tag)
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def release_at_least(tag: str, minimum: str) -> bool:
    """Whether `tag` is a stable release at or after `minimum`."""
    version, floor = _version(tag), _version(minimum)
    if floor is None:
        raise ValueError("minimum must be a stable tag like v1.2.3")
    return version is not None and version >= floor


def stable_tags(oldest: str = OLDEST_TAG, newest: str = BASELINE_TAG) -> list[str]:
    """Stable release tags from `oldest` to `newest`, oldest first."""
    low, high = _version(oldest), _version(newest)
    if low is None or high is None:
        raise ValueError("oldest and newest must be stable tags like v1.2.3")
    output = subprocess.run(
        ["git", "tag", "--list", "v*"],
        cwd=ROOT_DIR,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    tags: list[tuple[tuple[int, int, int], str]] = []
    for tag in output.split():
        version = _version(tag)
        if version is not None and low <= version <= high:
            tags.append((version, tag))
    return [tag for _version_key, tag in sorted(tags)]


def _run(
    command: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    timeout: float = 1800,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=dict(env) if env is not None else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _tail(text: str, lines: int = 15) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def _build_env() -> dict[str, str]:
    env = dict(os.environ)
    # Never install into or reuse the caller's active venv.
    env.pop("VIRTUAL_ENV", None)
    env.pop("UV_PROJECT_ENVIRONMENT", None)
    return env


def build_venv(path: Path) -> Path:
    """Build `path/.venv` from the tree's own lock file; return its Python."""
    env = _build_env()
    venv = path / ".venv"
    python = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if (path / "uv.lock").is_file():
        result = _run(
            ["uv", "sync", "--frozen", "--no-dev", "--python", "3.12"],
            cwd=path,
            env=env,
        )
        if result.returncode != 0:
            raise TreeBuildError(
                "uv sync --frozen failed:\n" + _tail(result.stderr or result.stdout)
            )
        return python
    requirements = path / "requirements.txt"
    if not requirements.is_file():
        raise TreeBuildError("the tag has neither uv.lock nor requirements.txt")
    result = _run(["uv", "venv", "--python", "3.12", str(venv)], cwd=path, env=env)
    if result.returncode != 0:
        raise TreeBuildError("uv venv failed:\n" + _tail(result.stderr))
    result = _run(
        ["uv", "pip", "install", "--python", str(python), "-r", str(requirements)],
        cwd=path,
        env=env,
    )
    if result.returncode != 0:
        raise TreeBuildError(
            "uv pip install -r requirements.txt failed:\n" + _tail(result.stderr)
        )
    return python


@contextmanager
def release_tree(tag: str, scratch: Path) -> Iterator[Tree]:
    """Check out `tag` into a temporary worktree with its own venv."""
    path = scratch / f"tree-{tag}"
    result = _run(
        ["git", "worktree", "add", "--detach", "--force", str(path), tag],
        cwd=ROOT_DIR,
    )
    if result.returncode != 0:
        raise TreeBuildError("git worktree add failed:\n" + _tail(result.stderr))
    try:
        python = build_venv(path)
        yield Tree(tag, path, python)
    finally:
        _ = _run(["git", "worktree", "remove", "--force", str(path)], cwd=ROOT_DIR)
        shutil.rmtree(path, ignore_errors=True)
        _ = _run(["git", "worktree", "prune"], cwd=ROOT_DIR)


def current_tree() -> Tree:
    """This checkout, run with the Python that runs this script."""
    return Tree("current", ROOT_DIR, Path(sys.executable))


@dataclass
class Home:
    """A temporary home and data folder for one simulated wLib device."""

    path: Path

    @property
    def data_dir(self) -> Path:
        return self.path / "data"

    def env(self) -> dict[str, str]:
        env = _build_env()
        home = str(self.path / "home")
        env.update(
            {
                "HOME": home,
                "USERPROFILE": home,
                "WLIB_DATA_DIR": str(self.data_dir),
                "QT_QPA_PLATFORM": "offscreen",
                # Imports store times in local time; every device runs in UTC.
                "TZ": "UTC",
                "PYTHONDONTWRITEBYTECODE": "1",
                # Every request a backend makes by mistake fails at once.
                "http_proxy": "http://127.0.0.1:9",
                "https_proxy": "http://127.0.0.1:9",
                "HTTP_PROXY": "http://127.0.0.1:9",
                "HTTPS_PROXY": "http://127.0.0.1:9",
                "no_proxy": "",
            }
        )
        env.pop("XDG_DATA_HOME", None)
        return env


def new_home(scratch: Path, name: str) -> Home:
    path = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=scratch))
    (path / "home").mkdir()
    (path / "data").mkdir()
    return Home(path)


class NotIsolated(RuntimeError):
    """A tree's backend would use a data folder outside its temporary home."""


def check_isolated(tree: Tree, home: Home) -> None:
    """Fail unless `tree` puts its database inside `home`'s data folder."""
    where = probe_json(tree, home, "where")
    if not isinstance(where, dict):
        raise NotIsolated(f"{tree.name} gave no data folder")
    data_dir = Path(str(where.get("data_dir") or "")).resolve()
    expected = home.data_dir.resolve()
    if data_dir != expected:
        raise NotIsolated(
            f"{tree.name} uses the data folder {data_dir}, not its temporary "
            + f"folder {expected}"
        )


def probe(tree: Tree, home: Home, *args: str, timeout: float = 600) -> str:
    """Run one probe command in `tree` for `home`; raise with its output on failure."""
    result = _run(
        [str(tree.python), str(PROBE), *args],
        cwd=tree.path,
        env=home.env(),
        timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"probe {' '.join(args[:1])} failed in {tree.name}:\n"
            + _tail(result.stderr or result.stdout, 30)
        )
    return result.stdout


def probe_json(tree: Tree, home: Home, command: str, *args: str) -> object:
    """Run a probe command that writes JSON to its last argument and read it."""
    out = home.path / f"{command}-{len(list(home.path.iterdir()))}.json"
    _ = probe(tree, home, command, *args, str(out))
    return json.loads(out.read_text(encoding="utf-8"))
