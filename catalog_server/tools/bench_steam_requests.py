# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure Steam GetItems costs: first pass, wider first pass, second pass.

    python -m catalog_server.tools.bench_steam_requests SAMPLE.json

SAMPLE.json is `{"general": [app IDs], "kept": [app IDs]}`: `general` are
listed games the adult filter rejects, `kept` are current `steam_apps` rows.
The tool asks GetItems for each sample in builder-sized batches with each
data request and prints one JSON report: requests, URL characters, response
bytes, seconds, and how many returned items Steam marks adult. Every returned
item counts, also the rejected ones. It sends only the public GetItems
request (no key, no library data) and waits 2 s between requests. The
result of 2026-12-19 is in docs/catalog.md, "Steam store facts".
"""

import argparse
import json
import time
import urllib.request
from http.client import HTTPResponse
from collections.abc import Callable, Mapping, Sequence
from typing import cast

from ..sources.steam import (
    _DATA_REQUEST,  # pyright: ignore[reportPrivateUsage]
    ADULT_DESCRIPTOR,
    EXTRAS_REQUEST,
    first_batch,
    items_url,
)

# The modes measured: what one batch asks for.
MODES: dict[str, Mapping[str, object]] = {
    "first_pass": _DATA_REQUEST,
    "first_pass_wider": {**_DATA_REQUEST, **EXTRAS_REQUEST},
    "second_pass": EXTRAS_REQUEST,
}

Fetch = Callable[[str], bytes]


def _items(body: bytes) -> list[dict[str, object]]:
    payload = cast(object, json.loads(body))
    response = (
        cast(dict[str, object], payload).get("response")
        if isinstance(payload, dict)
        else None
    )
    items = (
        cast(dict[str, object], response).get("store_items")
        if isinstance(response, dict)
        else None
    )
    if not isinstance(items, list):
        return []
    return [
        cast(dict[str, object], item)
        for item in cast(list[object], items)
        if isinstance(item, dict)
    ]


def measure(
    fetch: Fetch,
    samples: Mapping[str, Sequence[int]],
    *,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = lambda seconds: None,
) -> dict[str, dict[str, int | float]]:
    """`{"<sample>/<mode>": {requests, url_chars, bytes, seconds, items, adult}}`."""
    report: dict[str, dict[str, int | float]] = {}
    for name, ids in samples.items():
        for mode, data_request in MODES.items():
            totals: dict[str, int | float] = {
                "requests": 0,
                "url_chars": 0,
                "bytes": 0,
                "seconds": 0.0,
                "items": 0,
                "adult": 0,
            }
            queue = list(dict.fromkeys(ids))
            while queue:
                batch = first_batch(queue, data_request)
                url = items_url(batch, data_request)
                started = clock()
                body = fetch(url)
                totals["seconds"] = round(
                    float(totals["seconds"]) + clock() - started, 3
                )
                items = _items(body)
                totals["requests"] = int(totals["requests"]) + 1
                totals["url_chars"] = max(int(totals["url_chars"]), len(url))
                totals["bytes"] = int(totals["bytes"]) + len(body)
                totals["items"] = int(totals["items"]) + len(items)
                totals["adult"] = int(totals["adult"]) + sum(
                    1
                    for item in items
                    if isinstance(
                        descriptors := item.get("content_descriptorids"), list
                    )
                    and ADULT_DESCRIPTOR in cast(list[object], descriptors)
                )
                queue = queue[len(batch) :]
                pause(2.0)
            report[f"{name}/{mode}"] = totals
    return report


def _fetch(url: str) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": "wLib-catalog-builder/1"}
    )
    opened = cast(HTTPResponse, urllib.request.urlopen(request, timeout=120))  # noqa: S310
    with opened as response:
        return response.read()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0] if __doc__ else None
    )
    _ = parser.add_argument("sample", help="JSON file: {general: [...], kept: [...]}")
    args = parser.parse_args(argv)
    with open(cast(str, args.sample), encoding="utf-8") as handle:
        raw = cast(dict[str, list[int]], json.load(handle))
    samples = {name: [int(app_id) for app_id in ids] for name, ids in raw.items()}
    print(json.dumps(measure(_fetch, samples, pause=time.sleep), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
