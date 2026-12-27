# SPDX-License-Identifier: GPL-3.0-or-later
"""VNDB's kana API: visual novels with an 18+ release, and adult releases
that link to DLsite or Steam. VNDB data is under the Open Database License.

There is no incremental mode; the whole set is refreshed once a week.

Phases of one sweep: the tag tree, the VN pages, the adult store-link
releases (the canonical subset that `links.py` joins on) and, last, every
release of those VNs (`evidence`, enrich-vndb-metadata). Evidence pages go to
a staging table in `state.sqlite`; only a finished pass replaces the
published generation, so an interrupted pass never retires a release and
never adds a canonical join.
"""

import gzip
import hashlib
import json
import logging
import os
from datetime import timedelta
from typing import cast

from core.vndb_text import MIN_TAG_ID_RATING as MIN_TAG_ID_RATING
from core.vndb_text import clean_vndb_description as _clean_description
from core.vndb_text import vndb_tag_ids

from core.catalog_format import (
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLE_SCREENSHOT_MATURE,
    GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED,
    VNDB_CONTENT_SAFE,
    VNDB_CONTENT_UNCLASSIFIED,
    gallery_url_allowed,
    vndb_image_content,
)

from ..config import DESCRIPTION_MAX_CHARS
from ..net import HttpStatusError
from ..store import VndbTag
from .base import SourceContext, periodic_sweep_due

API_URL = "https://api.vndb.org/kana/{endpoint}"
# VNDB's public tags dump; a redirect to the newest dated file.
TAGS_DUMP_URL = "https://dl.vndb.org/dump/vndb-tags-latest.json.gz"
# kv key (source `vndb`) of the last dump read: {"checked_at", "error"}.
TAGS_DUMP_KEY = "tags_dump"
log = logging.getLogger(__name__)
REFRESH_INTERVAL = timedelta(days=7)
# Tags at or above this score, and without spoilers, are stored by name.
MIN_TAG_RATING = 1.0
# `MIN_TAG_ID_RATING`: tags at or above this score, without spoilers, without
# the "lie" flag and not technical, are stored by ID for the tag map
# (`tag_ids`). The rule lives in `core/vndb_text.py`, shared with the app.

_IMAGE_FIELDS = ("url", "dims", "sexual", "violence", "votecount")
VN_FIELDS = ",".join(
    (
        "id,title,alttitle,released,olang,image.url,developers.name",
        "tags.id,tags.name,tags.rating,tags.spoiler,tags.category,tags.lie",
        "description,rating,votecount,devstatus",
        # enrich-vndb-metadata: names, platforms, length, relations, artwork.
        "aliases,titles.lang,titles.title,titles.latin,titles.official,titles.main",
        "languages,platforms,length,length_minutes,length_votes",
        "relations.id,relations.relation,relations.relation_official",
        *(f"image.{name}" for name in _IMAGE_FIELDS[1:]),
        *(f"screenshots.{name}" for name in _IMAGE_FIELDS),
        "screenshots.release.id",
    )
)
RELEASE_FIELDS = "id,title,released,vns.id,extlinks.name,extlinks.id"
# Every release of an eligible VN (enrich-vndb-metadata), all-ages ones too.
EVIDENCE_FIELDS = ",".join(
    (
        "id,title,alttitle,released,minage,patch,freeware,official,uncensored",
        "has_ero,engine,voiced,platforms",
        "languages.lang,languages.mtl,languages.main,media.medium,media.qty",
        "vns.id,vns.rtype,producers.id,producers.name,producers.developer",
        "producers.publisher",
        *(f"images.{name}" for name in _IMAGE_FIELDS),
        "images.type,images.vn,images.languages,images.photo",
        "extlinks.name,extlinks.id",
    )
)
RELEASE_TYPES = frozenset({"trial", "partial", "complete"})
RELEASE_IMAGE_TYPES = frozenset(
    {"pkgfront", "pkgback", "pkgcontent", "pkgside", "pkgmed", "dig"}
)
# `tags` reads the tag tree once at the start of each weekly sweep.
PHASES = ("tags", "vn", "release", "evidence")
# Set to 0 to roll back: no evidence pass, and no release package (the last
# complete generation stays in state.sqlite for a later return).
EVIDENCE_ENV = "WLIB_CATALOG_VNDB_RELEASES"
# kv keys (source `vndb`): the running pass and the last complete generation.
EVIDENCE_PROGRESS_KEY = "evidence_progress"
EVIDENCE_GENERATION_KEY = "evidence_generation"
RESULTS_PER_PAGE = 100


def evidence_enabled() -> bool:
    return os.environ.get(EVIDENCE_ENV, "").strip() not in ("0", "false", "off")


def _filters(phase: str, after: str | None) -> list[object]:
    if phase == "vn":
        base: list[object] = ["release", "=", ["minage", "=", 18]]
    elif phase == "evidence":
        # Releases linked to a VN that has an 18+ release: the same works
        # the `vn` phase reads, with all of their releases.
        base = ["vn", "=", ["release", "=", ["minage", "=", 18]]]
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
    return _clean_description(value, DESCRIPTION_MAX_CHARS)


def _tag_ids(tags: list[dict[str, object]]) -> list[str]:
    """IDs of the tags that clearly apply, highest level first, then by ID."""
    return vndb_tag_ids(tags)


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _flag(value: object) -> bool | None:
    """A VNDB boolean; None when VNDB gave none (unknown, never "no")."""
    return value if isinstance(value, bool) else None


def _strings(value: object) -> list[str] | None:
    """Distinct non-empty strings in order; None when the field is missing."""
    if not isinstance(value, list):
        return None
    found: list[str] = []
    for item in cast(list[object], value):
        text = _text(item)
        if text and text not in found:
            found.append(text)
    return found


def _dims(value: object) -> list[int] | None:
    if not isinstance(value, list) or len(cast(list[object], value)) != 2:
        return None
    width, height = (_int(part) for part in cast(list[object], value))
    if width is None or height is None or width <= 0 or height <= 0:
        return None
    return [width, height]


def _vndb_id(value: object, prefix: str) -> str | None:
    text = _text(value)
    if text and text[0] == prefix and text[1:].isdigit():
        return text
    return None


def _titles(value: object) -> list[dict[str, object]] | None:
    """Each title with its language and role; the chosen `title` stays."""
    if not isinstance(value, list):
        return None
    titles: list[dict[str, object]] = []
    for entry in _dicts(cast(object, value)):
        lang, title = _text(entry.get("lang")), _text(entry.get("title"))
        if not lang or not title:
            continue
        kept: dict[str, object] = {"lang": lang, "title": title}
        if latin := _text(entry.get("latin")):
            kept["latin"] = latin
        if (official := _flag(entry.get("official"))) is not None:
            kept["official"] = official
        kept["main"] = entry.get("main") is True
        titles.append(kept)
    return titles


def _relations(value: object) -> list[dict[str, object]] | None:
    """Typed relations to other VNs, as VNDB states them."""
    if not isinstance(value, list):
        return None
    relations: list[dict[str, object]] = []
    for entry in _dicts(cast(object, value)):
        vn_id, relation = _vndb_id(entry.get("id"), "v"), _text(entry.get("relation"))
        if not vn_id or not relation:
            continue
        kept: dict[str, object] = {"vn_id": vn_id, "relation": relation}
        if (official := _flag(entry.get("relation_official"))) is not None:
            kept["official"] = official
        relations.append(kept)
    return relations


def image_facts(image: dict[str, object]) -> dict[str, object]:
    """Dimensions and VNDB's content scores of one image; a missing value is
    left out, so "not classified" is never read as "safe"."""
    facts: dict[str, object] = {}
    if dims := _dims(image.get("dims")):
        facts["width"], facts["height"] = dims
    for name in ("sexual", "violence"):
        if (score := _number(image.get(name))) is not None and 0 <= score <= 2:
            facts[name] = score
    if (votes := _int(image.get("votecount"))) is not None and votes >= 0:
        facts["votecount"] = votes
    return facts


def _screenshot_role(facts: dict[str, object]) -> str:
    content = vndb_image_content(
        facts.get("sexual"), facts.get("violence"), facts.get("votecount")
    )
    if content == VNDB_CONTENT_SAFE:
        return GALLERY_ROLE_SCREENSHOT
    if content == VNDB_CONTENT_UNCLASSIFIED:
        return GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED
    return GALLERY_ROLE_SCREENSHOT_MATURE


def parse_vn_screenshots(
    item: dict[str, object],
) -> list[tuple[str, str, dict[str, object]]]:
    """(role, url, facts) of each screenshot on VNDB's image host, in VNDB's
    order. `facts` keeps dimensions, scores and the release it shows."""
    shots: list[tuple[str, str, dict[str, object]]] = []
    for shot in _dicts(item.get("screenshots")):
        url = _text(shot.get("url"))
        if not url or not gallery_url_allowed("vndb", url):
            continue
        if any(url == seen for _role, seen, _facts in shots):
            continue
        facts = image_facts(shot)
        release = shot.get("release")
        if isinstance(release, dict) and (
            release_id := _vndb_id(cast(dict[str, object], release).get("id"), "r")
        ):
            facts["release_id"] = release_id
        shots.append((_screenshot_role(facts), url, facts))
    return shots


def screenshot_revision(shots: list[tuple[str, str, dict[str, object]]]) -> str | None:
    """A digest of the staged screenshots: the revision the optional gallery
    binds them to. The same screenshots give the same revision."""
    if not shots:
        return None
    payload = json.dumps(
        [[role, url, facts] for role, url, facts in shots],
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def parse_vn(item: dict[str, object]) -> dict[str, object]:
    vn_id = str(item["id"])
    image = item.get("image")
    all_tags = _dicts(item.get("tags"))
    tags = sorted(
        (
            tag
            for tag in all_tags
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
        "tag_ids": _tag_ids(all_tags),
        "description": clean_vndb_description(item.get("description")),
        "rating": item.get("rating"),
        "votecount": item.get("votecount"),
        "devstatus": item.get("devstatus")
        if isinstance(item.get("devstatus"), int)
        and not isinstance(item.get("devstatus"), bool)
        and item.get("devstatus") in (0, 1, 2)
        else None,
        "cover_url": cast(dict[str, object], image).get("url")
        if isinstance(image, dict)
        else None,
        "url": f"https://vndb.org/{vn_id}",
        **_work_fields(item),
    }


def _work_fields(item: dict[str, object]) -> dict[str, object]:
    """The enrich-vndb-metadata columns of one VN. None means VNDB gave
    nothing; an empty list means VNDB gave an empty list."""
    image = item.get("image")
    cover = (
        image_facts(cast(dict[str, object], image)) if isinstance(image, dict) else {}
    )
    length = _int(item.get("length"))
    minutes = _int(item.get("length_minutes"))
    votes = _int(item.get("length_votes"))
    return {
        "aliases": _strings(item.get("aliases")),
        "titles": _titles(item.get("titles")),
        # The languages VNDB lists the VN as available in (no machine
        # translations), next to the original language `olang`.
        "languages": _strings(item.get("languages")),
        "platforms": _strings(item.get("platforms")),
        # VNDB's 1 (very short) to 5 (very long) category, its fallback.
        "length": length if length is not None and 1 <= length <= 5 else None,
        "length_minutes": minutes if minutes is not None and minutes > 0 else None,
        "length_votes": votes if votes is not None and votes >= 0 else None,
        "relations": _relations(item.get("relations")),
        "cover_width": cover.get("width"),
        "cover_height": cover.get("height"),
        "cover_sexual": cover.get("sexual"),
        "cover_violence": cover.get("violence"),
        "cover_votecount": cover.get("votecount"),
        "asset_revision": screenshot_revision(parse_vn_screenshots(item)),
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


def _producers(value: object) -> list[dict[str, object]] | None:
    if not isinstance(value, list):
        return None
    producers: list[dict[str, object]] = []
    for entry in _dicts(cast(object, value)):
        name = _text(entry.get("name"))
        if not name:
            continue
        kept: dict[str, object] = {"name": name}
        if producer_id := _vndb_id(entry.get("id"), "p"):
            kept["id"] = producer_id
        for role in ("developer", "publisher"):
            if (flag := _flag(entry.get(role))) is not None:
                kept[role] = flag
        producers.append(kept)
    return producers


def _release_languages(value: object) -> list[dict[str, object]] | None:
    """Each language of one release with its own machine-translation flag."""
    if not isinstance(value, list):
        return None
    languages: list[dict[str, object]] = []
    for entry in _dicts(cast(object, value)):
        lang = _text(entry.get("lang"))
        if not lang:
            continue
        kept: dict[str, object] = {"lang": lang}
        if (mtl := _flag(entry.get("mtl"))) is not None:
            kept["mtl"] = mtl
        kept["main"] = entry.get("main") is True
        languages.append(kept)
    return languages


def _release_images(value: object) -> list[dict[str, object]] | None:
    """Package and digital images with their role (`pkgfront`, `dig`, ...),
    scores, and the VN and languages they belong to when VNDB says."""
    if not isinstance(value, list):
        return None
    images: list[dict[str, object]] = []
    for entry in _dicts(cast(object, value)):
        url = _text(entry.get("url"))
        kind = _text(entry.get("type"))
        if not url or kind not in RELEASE_IMAGE_TYPES:
            continue
        if not gallery_url_allowed("vndb", url):
            continue
        kept: dict[str, object] = {"type": kind, "url": url, **image_facts(entry)}
        if vn_id := _vndb_id(entry.get("vn"), "v"):
            kept["vn"] = vn_id
        if (languages := _strings(entry.get("languages"))) is not None:
            kept["languages"] = languages
        if (photo := _flag(entry.get("photo"))) is not None:
            kept["photo"] = photo
        images.append(kept)
    return images


def parse_release_evidence(item: dict[str, object]) -> dict[str, object]:
    """One release as evidence of its own scope: every value belongs to this
    release, never to the work. A value VNDB did not give stays None."""
    release_id = str(item["id"])
    links = _dicts(item.get("extlinks"))
    voiced = _int(item.get("voiced"))
    minage = _int(item.get("minage"))
    vns: list[dict[str, object]] = []
    for entry in _dicts(item.get("vns")):
        vn_id = _vndb_id(entry.get("id"), "v")
        if not vn_id:
            continue
        rtype = _text(entry.get("rtype"))
        vns.append({"vn_id": vn_id, "rtype": rtype if rtype in RELEASE_TYPES else None})
    return {
        "release_id": release_id,
        "title": _text(item.get("title")) or "",
        "alttitle": _text(item.get("alttitle")),
        "released": _text(item.get("released")),
        "minage": minage if minage is not None and 0 <= minage <= 18 else None,
        "patch": _flag(item.get("patch")),
        "freeware": _flag(item.get("freeware")),
        "official": _flag(item.get("official")),
        "uncensored": _flag(item.get("uncensored")),
        "has_ero": _flag(item.get("has_ero")),
        "engine": _text(item.get("engine")),
        "voiced": voiced if voiced in (1, 2, 3, 4) else None,
        "platforms": _strings(item.get("platforms")),
        "languages": _release_languages(item.get("languages")),
        "media": [
            {"medium": medium, "qty": _int(entry.get("qty"))}
            for entry in _dicts(item.get("media"))
            if (medium := _text(entry.get("medium")))
        ],
        "vns": vns,
        "producers": _producers(item.get("producers")),
        "images": _release_images(item.get("images")),
        "dlsite_ids": [
            str(link.get("id")) for link in links if link.get("name") == "dlsite"
        ],
        "steam_ids": [
            str(link.get("id")) for link in links if link.get("name") == "steam"
        ],
    }


def parse_tags_dump(data: bytes) -> list[VndbTag]:
    """The tags of a gzip-compressed tags dump; ValueError for a bad file."""
    try:
        payload = cast(object, json.loads(gzip.decompress(data)))
    except (OSError, EOFError) as exc:
        raise ValueError(f"not a gzip file: {exc}") from exc
    if not isinstance(payload, list) or not payload:
        raise ValueError("expected a list of tags")
    tags: list[VndbTag] = []
    for item in cast(list[object], payload):
        if not isinstance(item, dict):
            raise ValueError("expected each tag to be an object")
        tag = cast(dict[str, object], item)
        tag_id, name, parents = tag.get("id"), tag.get("name"), tag.get("parents")
        if not isinstance(tag_id, int) or isinstance(tag_id, bool):
            raise ValueError(f"tag without a numeric id: {str(tag)[:80]}")
        if not isinstance(name, str):
            raise ValueError(f"tag g{tag_id} has no name")
        category = tag.get("cat")
        tags.append(
            VndbTag(
                tag_id=f"g{tag_id}",
                name=name,
                category=category if isinstance(category, str) else "",
                meta=tag.get("meta") is True,
                applicable=tag.get("applicable") is not False,
                parents=tuple(
                    f"g{parent}"
                    for parent in cast(list[object], parents)
                    if isinstance(parent, int) and not isinstance(parent, bool)
                )
                if isinstance(parents, list)
                else (),
            )
        )
    return tags


def refresh_tag_tree(ctx: SourceContext) -> None:
    """Replace the stored tag tree from the dump. A failed download or a bad
    file keeps the old tree and records the error; it never fails the sweep."""
    error: str | None = None
    try:
        response = ctx.pacer.request(VndbSource.name, TAGS_DUMP_URL)
        count = ctx.state.replace_vndb_tags(parse_tags_dump(response.body))
        log.info("vndb: stored %d tags from the tags dump", count)
    except (HttpStatusError, ConnectionError, ValueError) as exc:
        error = f"{type(exc).__name__}: {exc}"
        log.warning("vndb: the tags dump was not read; kept the old tree: %s", error)
    ctx.state.put(
        VndbSource.name, TAGS_DUMP_KEY, {"checked_at": ctx.now(), "error": error}
    )


def _stage_screenshots(ctx: SourceContext, items: list[dict[str, object]]) -> None:
    """Stage each VN's screenshots for the optional gallery package, bound to
    the revision its core row now holds."""
    for item in items:
        shots = parse_vn_screenshots(item)
        revision = screenshot_revision(shots)
        if revision is None:
            continue
        ctx.state.put_provider_gallery(
            VndbSource.name,
            str(item["id"]),
            revision,
            [(role, url) for role, url, _facts in shots],
            ctx.now(),
            facts={url: facts for _role, url, facts in shots if facts},
        )


def _count_evidence_page(ctx: SourceContext, size: int) -> None:
    progress = ctx.state.get(VndbSource.name, EVIDENCE_PROGRESS_KEY)
    record = (
        cast(dict[str, object], progress)
        if isinstance(progress, dict)
        else {"started_at": ctx.now(), "requests": 0, "bytes": 0, "pages": 0}
    )
    for key, step in (("requests", 1), ("pages", 1), ("bytes", size)):
        value = record.get(key)
        record[key] = (value if isinstance(value, int) else 0) + step
    ctx.state.put(VndbSource.name, EVIDENCE_PROGRESS_KEY, record)


def _finish_evidence(ctx: SourceContext) -> None:
    """The last page is read: the staged pass becomes the generation."""
    progress = ctx.state.get(VndbSource.name, EVIDENCE_PROGRESS_KEY)
    record = cast(dict[str, object], progress) if isinstance(progress, dict) else {}
    count = ctx.state.promote_vndb_release_staging(
        {
            "started_at": record.get("started_at"),
            "completed_at": ctx.now(),
            "requests": record.get("requests", 0),
            "bytes": record.get("bytes", 0),
        },
    )
    log.info("vndb: release evidence generation complete, %d releases", count)


class VndbSource:
    name: str = "vndb"

    def incremental(self, ctx: SourceContext) -> None:
        del ctx

    def sweep_due(self, ctx: SourceContext) -> bool:
        return periodic_sweep_due(ctx, self.name, REFRESH_INTERVAL)

    def sweep_step(self, ctx: SourceContext) -> bool:
        cursor = ctx.state.get(self.name, "sweep_cursor")
        phase, after = (
            cast(list[str | None], cursor)
            if isinstance(cursor, list)
            else ["tags", None]
        )
        if phase == "complete":
            return True
        phase = phase if phase in PHASES else "vn"
        if phase == "tags":
            refresh_tag_tree(ctx)
            ctx.state.put(self.name, "sweep_cursor", ["vn", None])
            ctx.checkpoint()
            return False
        if phase == "evidence" and not evidence_enabled():
            return True
        if phase == "evidence" and after is None:
            # A new pass: earlier staged pages belong to an abandoned pass.
            ctx.state.clear_vndb_release_staging()
            ctx.state.put(
                self.name,
                EVIDENCE_PROGRESS_KEY,
                {"started_at": ctx.now(), "requests": 0, "bytes": 0, "pages": 0},
            )
        fields = {"vn": VN_FIELDS, "release": RELEASE_FIELDS}.get(
            phase, EVIDENCE_FIELDS
        )
        response = ctx.pacer.request(
            self.name,
            API_URL.format(endpoint="vn" if phase == "vn" else "release"),
            method="POST",
            json_body={
                "filters": _filters(phase, after),
                "fields": fields,
                "sort": "id",
                "results": RESULTS_PER_PAGE,
            },
        )
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("VNDB response is not an object")
        body = cast(dict[str, object], payload)
        raw = body.get("results")
        items = _dicts(raw)
        if (
            not isinstance(raw, list)
            or len(items) != len(cast(list[object], raw))
            or not isinstance(body.get("more"), bool)
        ):
            raise ValueError(f"Invalid VNDB {phase} page")
        if phase == "evidence":
            previous = int(after[1:]) if after else 0
            for item in items:
                release_id = _vndb_id(item.get("id"), "r")
                if not release_id or int(release_id[1:]) <= previous:
                    raise ValueError("Invalid or non-advancing VNDB release cursor")
                previous = int(release_id[1:])
                vns = _dicts(item.get("vns"))
                if not vns or any(not _vndb_id(vn.get("id"), "v") for vn in vns):
                    raise ValueError("VNDB release lacks a valid work reference")
        if body.get("more") is True and not items:
            # The API promised another page but sent none. Treat it as a
            # failed request instead of moving on with a half-read sweep.
            raise ValueError(
                f"VNDB returned no results for {phase} while more was promised"
            )
        if phase == "vn":
            ctx.upsert("vndb_vns", "vn_id", [parse_vn(item) for item in items])
            _stage_screenshots(ctx, items)
        elif phase == "release":
            ctx.upsert(
                "vndb_releases", "release_id", [parse_release(item) for item in items]
            )
        else:
            _ = ctx.state.stage_vndb_releases(
                [parse_release_evidence(item) for item in items], ctx.now()
            )
            _count_evidence_page(ctx, len(response.body))
        if body.get("more") is True and items:
            ctx.state.put(self.name, "sweep_cursor", [phase, str(items[-1]["id"])])
            ctx.checkpoint()
            return False
        if phase == "vn":
            ctx.state.put(self.name, "sweep_cursor", ["release", None])
            ctx.checkpoint()
            return False
        if phase == "release":
            if not evidence_enabled():
                return True
            ctx.state.put(self.name, "sweep_cursor", ["evidence", None])
            ctx.checkpoint()
            return False
        _finish_evidence(ctx)
        return True

    def reset_sweep(self, ctx: SourceContext) -> None:
        ctx.state.put(self.name, "sweep_cursor", None)
        # A reset abandons a running evidence pass; the complete one stays.
        ctx.state.clear_vndb_release_staging()
        ctx.state.put(self.name, EVIDENCE_PROGRESS_KEY, None)
