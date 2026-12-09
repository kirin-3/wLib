# SPDX-License-Identifier: GPL-3.0-or-later
"""Write the old-release backup and sync fixtures of the compatibility suite.

For each stable tag from v0.4.0 to the baseline, check the tag out into a
temporary worktree, build its venv from its own lock file, seed the fixed
library of `tests/compat/probe.py` through that tag's `core/database.py`, and
export `backup-<tag>.json` and `sync-<tag>.json` through that tag's own
export code. A tag that cannot be built is listed in `SKIPPED.md` with the
reason. Run it once per new baseline; the fixtures are committed.

Usage: python scripts/compat_make_fixtures.py [--tags v0.4.0 v1.1.0 ...]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from compat_tools import (  # noqa: E402
    FIXTURES_DIR,
    TreeBuildError,
    new_home,
    probe,
    release_tree,
    stable_tags,
)


def make_fixtures(tag: str, scratch: Path) -> None:
    with release_tree(tag, scratch) as tree:
        home = new_home(scratch, f"seed-{tag}")
        _ = probe(tree, home, "seed")
        backup = home.path / "backup.json"
        sync = home.path / "sync.json"
        _ = probe(tree, home, "export", str(backup), str(sync))
        for kind, source in (("backup", backup), ("sync", sync)):
            data = json.loads(source.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("format_version") != 1:
                raise RuntimeError(f"{tag} {kind} file is not format version 1")
            target = FIXTURES_DIR / f"{kind}-{tag}.json"
            _ = shutil.copyfile(source, target)


def verify_fixtures(tags: list[str]) -> list[str]:
    problems: list[str] = []
    for tag in tags:
        for kind in ("backup", "sync"):
            path = FIXTURES_DIR / f"{kind}-{tag}.json"
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                problems.append(f"{path.name}: not JSON ({exc})")
                continue
            if not isinstance(data, dict) or data.get("format_version") != 1:
                problems.append(f"{path.name}: format version is not 1")
    return problems


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--tags", nargs="*", default=None)
    args = parser.parse_args(argv)
    tags: list[str] = list(args.tags) if args.tags else stable_tags()
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    skipped: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="wlib-compat-fixtures-") as raw:
        scratch = Path(raw)
        for tag in tags:
            print(f"==> {tag}", flush=True)
            try:
                make_fixtures(tag, scratch)
            except (TreeBuildError, RuntimeError, OSError) as exc:
                skipped[tag] = str(exc).strip()
                print(f"    skipped: {skipped[tag].splitlines()[0]}", flush=True)
    lines = [
        "# Skipped fixture tags",
        "",
        "`scripts/compat_make_fixtures.py` could not build these release tags.",
        "",
    ]
    if skipped:
        for tag, reason in skipped.items():
            lines += [f"## {tag}", "", "```text", reason, "```", ""]
    else:
        lines += ["None.", ""]
    (FIXTURES_DIR / "SKIPPED.md").write_text("\n".join(lines), encoding="utf-8")
    problems = verify_fixtures(tags)
    for problem in problems:
        print(f"FAIL {problem}", file=sys.stderr)
    made = [tag for tag in tags if tag not in skipped]
    print(f"Fixtures written for {len(made)} tags; skipped {len(skipped)}.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
