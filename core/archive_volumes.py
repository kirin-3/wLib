# SPDX-License-Identifier: GPL-3.0-or-later
"""Multi-part archive detection, shared by archive installs and torrent downloads.

Its only wLib import is `core.archive_formats`, so `core.downloads.torrents` can
use it without an import cycle through `core.archive_install`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from dataclasses import dataclass

from core.archive_formats import split_archive_name

# Multi-part archive names, matched against the lowercase file name. The
# number of the first part is what install and offers start from.
RAR_PART_RE = re.compile(r"^(?P<base>.+)\.part(?P<n>\d+)\.rar$")
# DLsite's split format: a self-extracting first part beside `.partN.rar` parts.
RAR_SFX_PART_RE = re.compile(r"^(?P<base>.+)\.part(?P<n>\d+)\.exe$")
SPLIT_RE = re.compile(r"^(?P<base>.+\.(?:7z|zip|rar))\.(?P<n>\d{3})$")
RAR_OLD_RE = re.compile(r"^(?P<base>.+)\.r(?P<n>\d{2,3})$")
ZIP_SPAN_RE = re.compile(r"^(?P<base>.+)\.z(?P<n>\d{2,3})$")


_PART_SUFFIX_RE = re.compile(r"\.part\d+$", re.IGNORECASE)


def archive_stem(archive_path: str) -> str:
    """File name without the archive extension or multi-part suffix.

    `Game-1.0.part1.rar` is the first part of `Game-1.0.rar` and
    `Game-1.0.7z.001` the first of `Game-1.0.7z`; the part number is not part
    of the game's name or version.
    """
    name = os.path.basename(str(archive_path or ""))
    split = SPLIT_RE.match(name.lower())
    if split:
        name = name[: len(split.group("base"))]
    stem, suffix = split_archive_name(name)
    if not suffix:
        stem = os.path.splitext(name)[0]
    return _PART_SUFFIX_RE.sub("", stem)


@dataclass(frozen=True)
class VolumeSet:
    """The files of one multi-part archive.

    `first` is the file to open; `parts` lists every part found, in order;
    `missing` holds the part numbers absent from the run 1..highest (the old
    `.rar` + `.r00` style counts the `.rar` as part 1, and a spanned zip's
    `.zip` is its last part). `ambiguous` names sibling files that differ only
    in letter case, or that give one part number with different zero padding
    (`part01` and `part1`), and could not be told apart; they are never in
    `parts`.
    """

    kind: str
    first: str
    parts: tuple[str, ...]
    missing: tuple[int, ...]
    ambiguous: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.missing and not self.ambiguous


def volume_set(
    archive_path: str, *, siblings: Sequence[str] | None = None
) -> VolumeSet | None:
    """The multi-part set `archive_path` belongs to, or None for one file.

    Part names match without regard to letter case. When the folder holds
    names that differ only in case (possible on a case-sensitive filesystem),
    only files with the chosen file's exact base name count, and the chosen
    file itself always stands for its own part number. A part that still has
    more than one candidate goes to `ambiguous`, so nothing installs or
    deletes a file from another set. Names that give one part number with
    different zero padding (`part01`, `part1`) always go to `ambiguous`, the
    chosen file too: the set they belong to cannot be told.
    """
    path = os.path.abspath(str(archive_path or ""))
    folder, name = os.path.split(path)
    lower = name.lower()
    if siblings is None:
        try:
            siblings = os.listdir(folder)
        except OSError:
            siblings = [name]
    by_lower: dict[str, list[str]] = {}
    for entry in sorted(siblings):
        by_lower.setdefault(entry.lower(), []).append(entry)
    ambiguous: list[str] = []

    def numbered(pattern: re.Pattern[str], base: str) -> dict[int, list[str]]:
        """Part number -> lowercase sibling names, for every part of `base`.

        More than one name for a number means the same part with different
        zero padding (`part01` and `part1`).
        """
        found: dict[int, list[str]] = {}
        for entry_lower in by_lower:
            match = pattern.match(entry_lower)
            if match and match.group("base") == base:
                found.setdefault(int(match.group("n")), []).append(entry_lower)
        return found

    def resolve(keys: dict[int, list[str]], base: str) -> dict[int, str]:
        """Part number -> real path, keeping only files of the chosen set."""

        def exact_base(entry: str) -> str:
            # The part suffix is ASCII, so it has the same length in both cases.
            return entry[: len(entry) - (len(entry.lower()) - len(base))]

        groups = {
            n: [e for key in names for e in by_lower.get(key, [])]
            for n, names in keys.items()
        }
        if any(len(entries) > 1 for entries in groups.values()):
            own = exact_base(name)
            groups = {
                n: [e for e in entries if exact_base(e) == own]
                for n, entries in groups.items()
            }
        resolved: dict[int, str] = {}
        for n, entries in groups.items():
            # The chosen file wins over names that differ only in letter
            # case, never over another padding of its part number.
            if name in entries and len({e.lower() for e in entries}) == 1:
                entries = [name]
            if len(entries) == 1:
                resolved[n] = os.path.join(folder, entries[0])
            elif entries:
                ambiguous.extend(os.path.join(folder, e) for e in entries)
        return resolved

    def build(kind: str, parts: dict[int, str], first_number: int) -> VolumeSet | None:
        if len(parts) < 2 and first_number in parts and not ambiguous:
            return None
        highest = max(parts) if parts else first_number
        missing = tuple(n for n in range(first_number, highest + 1) if n not in parts)
        first = parts.get(first_number, "")
        ordered = tuple(parts[n] for n in sorted(parts))
        return VolumeSet(kind, first, ordered, missing, tuple(sorted(ambiguous)))

    match = RAR_PART_RE.match(lower) or RAR_SFX_PART_RE.match(lower)
    if match:
        base = match.group("base")
        keys = numbered(RAR_PART_RE, base)
        for number, names in numbered(RAR_SFX_PART_RE, base).items():
            keys.setdefault(number, []).extend(names)
        if RAR_SFX_PART_RE.match(lower) and len(keys) < 2:
            return None  # A lone `.part1.exe` is a program, not a volume set.
        return build("rar_parts", resolve(keys, base), 1)
    match = SPLIT_RE.match(lower)
    if match:
        base = match.group("base")
        return build("split", resolve(numbered(SPLIT_RE, base), base), 1)
    rar_old = RAR_OLD_RE.match(lower)
    if lower.endswith(".rar") or rar_old:
        base = rar_old.group("base") if rar_old else lower[: -len(".rar")]
        keys = {n + 2: names for n, names in numbered(RAR_OLD_RE, base).items()}
        if not keys:
            return None
        if base + ".rar" in by_lower:
            keys[1] = [base + ".rar"]
        return build("rar_old", resolve(keys, base), 1)
    zip_span = ZIP_SPAN_RE.match(lower)
    if lower.endswith(".zip") or zip_span:
        base = zip_span.group("base") if zip_span else lower[: -len(".zip")]
        keys = numbered(ZIP_SPAN_RE, base)
        if not keys:
            return None
        # .z01 .. .zNN, then the .zip as the last part; 7-Zip opens the .zip.
        last = max(keys) + 1
        if base + ".zip" in by_lower:
            keys[last] = [base + ".zip"]
        parts = resolve(keys, base)
        span = build("zip_span", parts, 1)
        if span is None:
            return None
        first = parts.get(last, "")
        missing = span.missing + (() if last in parts else (last,))
        return VolumeSet("zip_span", first, span.parts, missing, span.ambiguous)
    return None
