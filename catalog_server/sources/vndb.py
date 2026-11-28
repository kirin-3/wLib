# SPDX-License-Identifier: GPL-3.0-or-later
"""VNDB's kana API: visual novels with an 18+ release, and adult releases
that link to DLsite or Steam. VNDB data is under the Open Database License.

There is no incremental mode; the whole set is refreshed once a week.
"""

import re
from datetime import timedelta
from typing import cast

from .base import SourceContext, cap_description, periodic_sweep_due

API_URL = "https://api.vndb.org/kana/{endpoint}"
REFRESH_INTERVAL = timedelta(days=7)
# Tags at or above this score, and without spoilers, are stored by name.
MIN_TAG_RATING = 1.0
_DESCRIPTION_MARKUP = re.compile(
    r"\[(/?)(spoiler|url|quote|code|raw|b|i|u|s)(?:=[^\]\r\n]*)?\]|</?[a-z][^<>]*>",
    re.IGNORECASE,
)
# Removed spoilers and codes can leave doubled spaces and empty paragraphs.
_SPACE_RUN_RE = re.compile(r"[ \t]{2,}")
_LINE_EDGE_RE = re.compile(r"[ \t]*\n[ \t]*")
_BLANK_LINES_RE = re.compile(r"\n{3,}")

VN_FIELDS = (
    "id,title,alttitle,released,olang,image.url,developers.name,"
    "tags.name,tags.rating,tags.spoiler,description,rating,votecount"
)
RELEASE_FIELDS = "id,title,released,vns.id,extlinks.name,extlinks.id"
PHASES = ("vn", "release")


def _filters(phase: str, after: str | None) -> list[object]:
    if phase == "vn":
        base: list[object] = ["release", "=", ["minage", "=", 18]]
    else:
        base = [
            "and",
            ["minage", "=", 18],
            ["or", ["extlink", "=", "dlsite"], ["extlink", "=", "steam"]],
        ]
    if after is None:
        return base
    return ["and", base, ["id", ">", after]]


def _dicts(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [
        cast(dict[str, object], item)
        for item in cast(list[object], value)
        if isinstance(item, dict)
    ]


def clean_vndb_description(value: object) -> str | None:
    """Remove formatting and spoiler contents while preserving paragraph breaks."""
    if not isinstance(value, str):
        return None
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    parts: list[str] = []
    cursor = 0
    spoiler_depth = 0
    for match in _DESCRIPTION_MARKUP.finditer(text):
        if spoiler_depth == 0:
            parts.append(text[cursor : match.start()])
        if (match.group(2) or "").lower() == "spoiler":
            spoiler_depth = (
                max(0, spoiler_depth - 1) if match.group(1) else spoiler_depth + 1
            )
        cursor = match.end()
    if spoiler_depth == 0:
        parts.append(text[cursor:])
    description = _SPACE_RUN_RE.sub(" ", "".join(parts))
    description = _BLANK_LINES_RE.sub("\n\n", _LINE_EDGE_RE.sub("\n", description))
    return cap_description(description) or None


def parse_vn(item: dict[str, object]) -> dict[str, object]:
    vn_id = str(item["id"])
    image = item.get("image")
    tags = sorted(
        (
            tag
            for tag in _dicts(item.get("tags"))
            if tag.get("spoiler") == 0
            and isinstance(tag.get("rating"), (int, float))
            and cast(float, tag["rating"]) >= MIN_TAG_RATING
        ),
        key=lambda tag: -cast(float, tag["rating"]),
    )
    return {
        "vn_id": vn_id,
        "title": str(item.get("title") or ""),
        "alttitle": item.get("alttitle")
        if isinstance(item.get("alttitle"), str)
        else None,
        "developers": [str(dev.get("name")) for dev in _dicts(item.get("developers"))],
        "released": item.get("released")
        if isinstance(item.get("released"), str)
        else None,
        "olang": item.get("olang") if isinstance(item.get("olang"), str) else None,
        "tags": [str(tag.get("name")) for tag in tags],
        "description": clean_vndb_description(item.get("description")),
        "rating": item.get("rating"),
        "votecount": item.get("votecount"),
        "cover_url": cast(dict[str, object], image).get("url")
        if isinstance(image, dict)
        else None,
        "url": f"https://vndb.org/{vn_id}",
    }


def parse_release(item: dict[str, object]) -> dict[str, object]:
    release_id = str(item["id"])
    links = _dicts(item.get("extlinks"))
    return {
        "release_id": release_id,
        "title": str(item.get("title") or ""),
        "released": item.get("released")
        if isinstance(item.get("released"), str)
        else None,
        "vn_ids": [str(vn.get("id")) for vn in _dicts(item.get("vns"))],
        "dlsite_ids": [
            str(link.get("id")) for link in links if link.get("name") == "dlsite"
        ],
        "steam_ids": [
            str(link.get("id")) for link in links if link.get("name") == "steam"
        ],
        "url": f"https://vndb.org/{release_id}",
    }


class VndbSource:
    name: str = "vndb"

    def incremental(self, ctx: SourceContext) -> None:
        del ctx

    def sweep_due(self, ctx: SourceContext) -> bool:
        return periodic_sweep_due(ctx, self.name, REFRESH_INTERVAL)

    def sweep_step(self, ctx: SourceContext) -> bool:
        cursor = ctx.state.get(self.name, "sweep_cursor")
        phase, after = (
            cast(list[str | None], cursor) if isinstance(cursor, list) else ["vn", None]
        )
        phase = phase if phase in PHASES else "vn"
        response = ctx.pacer.request(
            self.name,
            API_URL.format(endpoint=phase),
            method="POST",
            json_body={
                "filters": _filters(phase, after),
                "fields": VN_FIELDS if phase == "vn" else RELEASE_FIELDS,
                "sort": "id",
                "results": 100,
            },
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("VNDB response is not an object")
        body = cast(dict[str, object], payload)
        items = _dicts(body.get("results"))
        if body.get("more") is True and not items:
            # The API promised another page but sent none. Treat it as a
            # failed request instead of moving on with a half-read sweep.
            raise ValueError(
                f"VNDB returned no results for {phase} while more was promised"
            )
        if phase == "vn":
            ctx.upsert("vndb_vns", "vn_id", [parse_vn(item) for item in items])
        else:
            ctx.upsert(
                "vndb_releases", "release_id", [parse_release(item) for item in items]
            )
        if body.get("more") is True and items:
            ctx.state.put(self.name, "sweep_cursor", [phase, str(items[-1]["id"])])
            ctx.checkpoint()
            return False
        if phase == "vn":
            ctx.state.put(self.name, "sweep_cursor", ["release", None])
            ctx.checkpoint()
            return False
        return True

    def reset_sweep(self, ctx: SourceContext) -> None:
        ctx.state.put(self.name, "sweep_cursor", None)
