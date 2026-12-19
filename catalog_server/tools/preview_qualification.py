# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare two saved looks at Anime-Sharing list pages for the preview check.

    python -m catalog_server.tools.preview_qualification FIRST_DIR SECOND_DIR
        --now 2026-12-10T00:00:00Z [--seed SEED] [--host anime-sharing.com ...]

FIRST_DIR and SECOND_DIR hold list pages (`*.html`) saved at the first look
and at least 30 days later. Nothing is requested: the tool reads the files,
takes the age-stratified sample from the first look (`preview_sample`, the
same seed and `--now` give the same sample) and prints one JSON report with
the stable, paired and refused counts. `--host` names the hosts to test
every hop against; without one every reference is refused. Cover role and
rights are reviewed by a person; record the result in
`PREVIEW_QUALIFICATION` only when docs/catalog.md's conditions all hold.
"""

import argparse
import json
import os
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast

from ..sources.animesharing import (
    compare_preview_checks,
    parse_list_page,
    preview_sample,
)


def _read_pages(folder: str) -> list[dict[str, object]]:
    threads: list[dict[str, object]] = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".html"):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                threads.extend(parse_list_page(handle.read()))
    return threads


def _previews(
    threads: Sequence[dict[str, object]],
) -> dict[int, list[dict[str, str]]]:
    found: dict[int, list[dict[str, str]]] = {}
    for thread in threads:
        thread_id = thread.get("thread_id")
        if isinstance(thread_id, int) and thread_id not in found:
            found[thread_id] = cast(list[dict[str, str]], thread.get("previews") or [])
    return found


def report(
    first_dir: str,
    second_dir: str,
    now: datetime,
    *,
    seed: str = "",
    hosts: tuple[str, ...] = (),
) -> dict[str, object]:
    first = _read_pages(first_dir)
    second = _read_pages(second_dir)
    sample = preview_sample(first, now, seed=seed)
    result = compare_preview_checks(sample, _previews(first), _previews(second), hosts)
    return {"seed": seed, "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"), **result}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    _ = parser.add_argument("first_dir")
    _ = parser.add_argument("second_dir")
    _ = parser.add_argument("--now", required=True)
    _ = parser.add_argument("--seed", default="")
    _ = parser.add_argument("--host", action="append", default=[])
    args = parser.parse_args(argv)
    now = datetime.strptime(cast(str, args.now), "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=UTC
    )
    print(
        json.dumps(
            report(
                cast(str, args.first_dir),
                cast(str, args.second_dir),
                now,
                seed=cast(str, args.seed),
                hosts=tuple(cast(list[str], args.host)),
            ),
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
