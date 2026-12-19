# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure the VNDB release evidence pass: denominator, requests and bytes.

    python -m catalog_server.tools.bench_vndb_releases [--pages 3]

Asks VNDB's public kana API for the counts the weekly sweep depends on (VNs
with an 18+ release, their adult store-link releases, and all of their
releases), reads `--pages` real evidence pages and one VN page with the old
and the new field list, builds a release package from the pages read, and
prints one JSON report. It sends only these public requests (no key, no
library data), one at a time, at least 2 s apart to respect the builder limit of
150 requests per 5 minutes. The result of 2026-12-19 is in docs/catalog.md, "VNDB release
evidence".
"""

import argparse
import json
import math
import os
import tempfile
import time
import urllib.request
from collections.abc import Callable, Sequence
from http.client import HTTPResponse
from typing import cast

from ..config import USER_AGENT
from ..packages import ReleaseEvidence, build_release_package
from ..sources.vndb import (
    API_URL,
    EVIDENCE_FIELDS,
    RESULTS_PER_PAGE,
    VN_FIELDS,
    _filters,  # pyright: ignore[reportPrivateUsage]
    parse_release_evidence,
)

# The VN field list before enrich-vndb-metadata, to measure what it adds.
OLD_VN_FIELDS = (
    "id,title,alttitle,released,olang,image.url,developers.name,"
    + "tags.id,tags.name,tags.rating,tags.spoiler,tags.category,tags.lie,"
    + "description,rating,votecount,devstatus"
)
# The builder's pacer limits for VNDB (config.SITE_LIMITS["vndb"]).
BUDGET = 150
WINDOW_SECONDS = 300.0
MIN_DELAY = 1.0

Post = Callable[[str, dict[str, object]], bytes]


def _json(body: bytes) -> dict[str, object]:
    payload = cast(object, json.loads(body))
    if not isinstance(payload, dict):
        raise ValueError("VNDB answer is not an object")
    return cast(dict[str, object], payload)


def _count(post: Post, endpoint: str, filters: object) -> int:
    answer = _json(post(endpoint, {"filters": filters, "results": 0, "count": True}))
    count = answer.get("count")
    if not isinstance(count, int):
        raise ValueError(f"VNDB gave no count for {endpoint}")
    return count


def sweep_seconds(requests: int) -> float:
    """The least time `requests` take under the builder's VNDB pacer."""
    if requests <= 0:
        return 0.0
    if requests <= 1:
        return 0.0
    windows, tail = divmod(requests - 1, BUDGET)
    return windows * max(WINDOW_SECONDS, BUDGET * MIN_DELAY) + tail * MIN_DELAY


def measure(
    post: Post,
    pages: int,
    out_dir: str,
    *,
    pause: Callable[[float], None] = lambda seconds: None,
) -> dict[str, object]:
    vns = _count(post, "vn", _filters("vn", None))
    pause(max(MIN_DELAY, WINDOW_SECONDS / BUDGET))
    adult_releases = _count(post, "release", _filters("release", None))
    pause(max(MIN_DELAY, WINDOW_SECONDS / BUDGET))
    releases = _count(post, "release", _filters("evidence", None))
    page_bytes: list[int] = []
    records: list[dict[str, object]] = []
    after: str | None = None
    for _ in range(pages):
        pause(max(MIN_DELAY, WINDOW_SECONDS / BUDGET))
        body = post(
            "release",
            {
                "filters": _filters("evidence", after),
                "fields": EVIDENCE_FIELDS,
                "sort": "id",
                "results": RESULTS_PER_PAGE,
            },
        )
        page_bytes.append(len(body))
        answer = _json(body)
        items = [
            cast(dict[str, object], item)
            for item in cast(list[object], answer.get("results") or [])
            if isinstance(item, dict)
        ]
        records.extend(parse_release_evidence(item) for item in items)
        if answer.get("more") is not True or not items:
            break
        after = str(items[-1]["id"])
    vn_bytes: dict[str, int] = {}
    for name, fields in (("old", OLD_VN_FIELDS), ("new", VN_FIELDS)):
        pause(max(MIN_DELAY, WINDOW_SECONDS / BUDGET))
        vn_bytes[name] = len(
            post(
                "vn",
                {
                    "filters": _filters("vn", None),
                    "fields": fields,
                    "sort": "id",
                    "results": RESULTS_PER_PAGE,
                },
            )
        )
    package = build_release_package(_evidence(records), out_dir)
    package_bytes = package.size if package is not None else 0
    package_installed = package.uncompressed_size if package is not None else 0
    if package is not None:
        os.remove(package.path)
    return summarize(
        vns=vns,
        adult_releases=adult_releases,
        releases=releases,
        page_bytes=page_bytes,
        records=len(records),
        vn_page_bytes=vn_bytes,
        package_bytes=package_bytes,
        package_installed=package_installed,
    )


def _evidence(records: Sequence[dict[str, object]]) -> ReleaseEvidence | None:
    """Every work a read release names counts as eligible here."""
    rows: list[tuple[str, str, str | None]] = []
    data: dict[str, str] = {}
    for record in records:
        release_id = str(record["release_id"])
        data[release_id] = json.dumps(
            record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        for link in cast(list[dict[str, object]], record.get("vns") or []):
            rtype = link.get("rtype")
            rows.append(
                (
                    str(link["vn_id"]),
                    release_id,
                    rtype if isinstance(rtype, str) else None,
                )
            )
    if not data:
        return None
    return ReleaseEvidence(data, sorted(set(rows)), "bench")


def summarize(
    *,
    vns: int,
    adult_releases: int,
    releases: int,
    page_bytes: Sequence[int],
    records: int,
    vn_page_bytes: dict[str, int],
    package_bytes: int,
    package_installed: int,
) -> dict[str, object]:
    """The report: counts, measured per-page bytes, and the weekly sweep
    they give at the builder's pacing."""
    vn_pages = math.ceil(vns / RESULTS_PER_PAGE)
    adult_pages = math.ceil(adult_releases / RESULTS_PER_PAGE)
    evidence_pages = math.ceil(releases / RESULTS_PER_PAGE)
    per_page = sum(page_bytes) / len(page_bytes) if page_bytes else 0.0
    per_release = package_bytes / records if records else 0.0
    before = 1 + vn_pages + adult_pages
    after = before + evidence_pages
    old_vn, new_vn = vn_page_bytes.get("old", 0), vn_page_bytes.get("new", 0)
    return {
        "eligible_vns": vns,
        "adult_store_link_releases": adult_releases,
        "releases_of_eligible_vns": releases,
        "pages": {"vn": vn_pages, "release": adult_pages, "evidence": evidence_pages},
        "measurement_requests": 5 + len(page_bytes),
        "measured_evidence_pages": len(page_bytes),
        "measured_releases": records,
        "bytes_per_evidence_page": round(per_page),
        "evidence_bytes_per_sweep": round(per_page * evidence_pages),
        "vn_page_bytes": {"old": old_vn, "new": new_vn},
        "vn_bytes_per_sweep": {"old": old_vn * vn_pages, "new": new_vn * vn_pages},
        "requests_per_sweep": {"before": before, "after": after},
        "minimum_minutes_per_sweep": {
            "before": round(sweep_seconds(before) / 60, 1),
            "after": round(sweep_seconds(after) / 60, 1),
        },
        "package_bytes_per_release": round(per_release, 1),
        "package_estimate_bytes": round(per_release * releases),
        "package_installed_per_release": round(
            package_installed / records if records else 0.0, 1
        ),
    }


def _post(endpoint: str, body: dict[str, object]) -> bytes:
    request = urllib.request.Request(
        API_URL.format(endpoint=endpoint),
        data=json.dumps(body).encode(),
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
        method="POST",
    )
    opened = cast(HTTPResponse, urllib.request.urlopen(request, timeout=60))  # noqa: S310
    with opened as response:
        return response.read()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0] if __doc__ else None
    )
    _ = parser.add_argument("--pages", type=int, default=3)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as folder:
        report = measure(_post, max(1, cast(int, args.pages)), folder, pause=time.sleep)
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
