# SPDX-License-Identifier: GPL-3.0-or-later
"""Best-effort decensor packs for Windows Unity games.

wLib offers two community BepInEx plugin packs, downloaded on request from the
authors' GitHub releases (never bundled):

- ``sw``: SW_Decensor (trimmerpop), BepInEx 5 Mono, 6 Mono and 6 IL2CPP.
- ``uud``: UniversalUnityDemosaics (ManlyMarco, GPL-3.0), BepInEx 5 Mono
  plugins and a BepInEx 6 IL2CPP plugin.

The pack goes to ``BepInEx/plugins/wLib-Decensor/``. One option (a set of the
pack's plugin DLLs) is on at a time; the DLLs of the other options carry the
suffix ``.wlib-off``, which BepInEx does not load. ``wlib-decensor.json`` in
that folder records what wLib installed, so the state moves with the game
folder and needs no database, backup or sync rule.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import cast

from core.messages import msg, msg_list
from core.unity_decensor_scan import ScanResult

PLUGIN_FOLDER = "wLib-Decensor"
MANIFEST = "wlib-decensor.json"
OFF_SUFFIX = ".wlib-off"
_PART_SUFFIX = ".wlib-part"
RELEASE_TTL = 600.0
# A failed lookup is retried sooner than a good one expires.
_FAILURE_TTL = 60.0
_MAX_PLUGIN_SIZE = 32 * 1024 * 1024
LOG_TAIL = 4 * 1024 * 1024

TARGET_BE5_MONO = "be5-mono"
TARGET_BE6_MONO = "be6-mono"
TARGET_BE6_IL2CPP = "be6-il2cpp"
TARGET_BE6_IL2CPP_PRE1 = "be6-il2cpp-pre1"

TARGET_LABELS = {
    TARGET_BE5_MONO: "BepInEx 5 Mono",
    TARGET_BE6_MONO: "BepInEx 6 Mono",
    TARGET_BE6_IL2CPP: "BepInEx 6 IL2CPP",
    TARGET_BE6_IL2CPP_PRE1: "BepInEx 6 IL2CPP (pre.1)",
}


@dataclass(frozen=True)
class Pack:
    id: str
    name: str
    author: str
    repo: str
    license: str

    @property
    def repo_url(self) -> str:
        return f"https://github.com/{self.repo}"

    @property
    def api_url(self) -> str:
        return f"https://api.github.com/repos/{self.repo}/releases/latest"


PACKS: dict[str, Pack] = {
    "sw": Pack("sw", "SW_Decensor", "trimmerpop", "trimmerpop/SW_Decensor", ""),
    "uud": Pack(
        "uud",
        "UniversalUnityDemosaics",
        "ManlyMarco",
        "ManlyMarco/UniversalUnityDemosaics",
        "GPL-3.0",
    ),
}
PACK_ORDER = ("sw", "uud")


@dataclass(frozen=True)
class Plugin:
    file: str  # DLL base name in the release zip
    name: str  # BepInPlugin display name, as BepInEx logs it
    label: str  # short name for the card


@dataclass(frozen=True)
class PackBuild:
    pack: str
    target: str
    asset: re.Pattern[str]
    plugins: tuple[Plugin, ...]
    options: tuple[tuple[str, ...], ...]  # plugin files per option, in order

    def plugin(self, file: str) -> Plugin | None:
        return next((p for p in self.plugins if p.file == file), None)


_SW_ASSET = re.compile(r"^SW_Decensor_v(?P<version>[\w.+-]+)\.zip$", re.I)
_SW_BE5 = Plugin("SW_Decensor_BE5.dll", "SW_Decensor", "SW_Decensor")
_SW_BE6 = Plugin("SW_Decensor_BE6.dll", "SW_Decensor", "SW_Decensor")
_SW_IL2CPP = Plugin("SW_Decensor_il2cpp.dll", "SW_Decensor_il2cpp", "SW_Decensor")

_DUMB = Plugin(
    "DumbRendererDemosaic.dll", "Dumb Renderer Demosaic", "DumbRenderer"
)  # i18n-ignore: names of plugins
_COMBINED = Plugin(
    "CombinedMeshDemosaic.dll", "Combined Mesh Demosaic", "CombinedMesh"
)  # i18n-ignore: names of plugins
_SHADER = Plugin(
    "ShaderReplaceDemosaic.dll",
    "Shader Replace Demosaic",  # i18n-ignore: names of plugins
    "ShaderReplace",
)
_MATERIAL = Plugin(
    "MaterialReplaceDemosaic.dll",
    "Material Replace Demosaic",  # i18n-ignore: names of plugins
    "MaterialReplace",
)
_CUBISM = Plugin(
    "CubismModelDemosaic.dll", "CubismModel Demosaic", "CubismModel"
)  # i18n-ignore: names of plugins
_DUMB_TYPE = Plugin(
    "DumbTypeDemosaic.dll", "Dumb Type Demosaic", "DumbType"
)  # i18n-ignore: names of plugins
_UUD_NET6 = Plugin(
    "DumbRendererDemosaic_Il2Cpp_net6.dll", "DumbRendererDemosaic", "DumbRenderer"
)
_UUD_PRE1 = Plugin(
    "DumbRendererDemosaic_Il2Cpp_pre1.dll", "DumbRendererDemosaic", "DumbRenderer"
)

# BepInEx 5 Mono order; the pairs follow the UUD README ("use together with
# DumbRendererDemosaic").
UUD_BE5_OPTIONS: tuple[tuple[str, ...], ...] = (
    (_DUMB.file,),
    (_COMBINED.file, _DUMB.file),
    (_SHADER.file, _DUMB.file),
    (_MATERIAL.file,),
    (_CUBISM.file,),
    (_DUMB_TYPE.file,),
)
UUD_CUBISM_OPTION = 4
UUD_DUMB_TYPE_OPTION = 5


def _build(
    pack: str,
    target: str,
    asset: str | re.Pattern[str],
    plugins: tuple[Plugin, ...],
    options: tuple[tuple[str, ...], ...] | None = None,
) -> PackBuild:
    pattern = asset if isinstance(asset, re.Pattern) else re.compile(asset, re.I)
    return PackBuild(pack, target, pattern, plugins, options or ((plugins[0].file,),))


CATALOG: dict[tuple[str, str], PackBuild] = {
    (b.pack, b.target): b
    for b in (
        _build("sw", TARGET_BE5_MONO, _SW_ASSET, (_SW_BE5,)),
        _build("sw", TARGET_BE6_MONO, _SW_ASSET, (_SW_BE6,)),
        _build("sw", TARGET_BE6_IL2CPP, _SW_ASSET, (_SW_IL2CPP,)),
        _build("sw", TARGET_BE6_IL2CPP_PRE1, _SW_ASSET, (_SW_IL2CPP,)),
        _build(
            "uud",
            TARGET_BE5_MONO,
            r"^UniversalUnityDemosaics_BepInEx5_v(?P<version>[\w.+-]+)\.zip$",
            (_DUMB, _COMBINED, _SHADER, _MATERIAL, _CUBISM, _DUMB_TYPE),
            UUD_BE5_OPTIONS,
        ),
        _build(
            "uud",
            TARGET_BE6_IL2CPP,
            r"^UniversalUnityDemosaics_BepInEx6_IL2CPP_net6_v(?P<version>[\w.+-]+)\.zip$",
            (_UUD_NET6,),
        ),
        _build(
            "uud",
            TARGET_BE6_IL2CPP_PRE1,
            r"^UniversalUnityDemosaics_BepInEx6_IL2CPP_pre1_v(?P<version>[\w.+-]+)\.zip$",
            (_UUD_PRE1,),
        ),
    )
}
_KNOWN_FILES = frozenset(p.file for b in CATALOG.values() for p in b.plugins)

# UniversalUnityDemosaics logs each object it changes at Info level.
UUD_ACTIONS = (
    "Removing mozaic material",  # i18n-ignore: words of the log of a plugin
    "Disabling mozaic renderer",  # i18n-ignore: words of the log of a plugin
    "Disabling mozaic behaviour",  # i18n-ignore: words of the log of a plugin
    "Replacing shader",  # i18n-ignore: words of the log of a plugin
    "Replacing material",  # i18n-ignore: words of the log of a plugin
    "Replacing shared material",  # i18n-ignore: words of the log of a plugin
)


class DecensorExhausted(Exception):
    """Every option of both packs has been tried."""


# ── Target selection ──


@dataclass(frozen=True)
class Target:
    id: str
    # True when BepInEx must be installed (missing, incomplete or wrong backend).
    needs_bepinex: bool


def select_target(backend: str, installed: dict[str, object] | None) -> Target | None:
    """The BepInEx build the pack must fit: the installed one, or the one wLib
    would preselect (5 for Mono, 6 bleeding edge for IL2CPP)."""
    if backend not in ("mono", "il2cpp"):
        return None
    usable = (
        installed is not None
        and installed.get("complete") is True
        and installed.get("backend") == backend
        and (backend == "mono" or installed.get("major") == 6)
    )
    if not usable or installed is None:
        return Target(
            TARGET_BE6_IL2CPP if backend == "il2cpp" else TARGET_BE5_MONO, True
        )
    if backend == "il2cpp":
        version = str(installed.get("version") or "")
        pre1 = version.startswith("6.0.0-pre.1")
        return Target(TARGET_BE6_IL2CPP_PRE1 if pre1 else TARGET_BE6_IL2CPP, False)
    major = installed.get("major")
    return Target(TARGET_BE6_MONO if major == 6 else TARGET_BE5_MONO, False)


# ── Releases ──


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    sha256: str


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    assets: tuple[ReleaseAsset, ...]


def parse_release(value: object) -> Release:
    if not isinstance(value, dict):
        raise ValueError(msg("internal.unity_decensor.invalid_release_data"))
    data = cast(dict[str, object], value)
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not tag:
        raise ValueError(msg("internal.unity_decensor.release_has_no_tag"))
    raw_assets = data.get("assets")
    assets: list[ReleaseAsset] = []
    if isinstance(raw_assets, list):
        for raw in cast(list[object], raw_assets):
            if not isinstance(raw, dict):
                continue
            item = cast(dict[str, object], raw)
            name, url = item.get("name"), item.get("browser_download_url")
            if not isinstance(name, str) or not isinstance(url, str):
                continue
            if not url.startswith("https://"):
                continue
            digest = str(item.get("digest") or "")
            sha = digest[7:] if digest.lower().startswith("sha256:") else ""
            assets.append(ReleaseAsset(name, url, sha.lower()))
    html = data.get("html_url")
    return Release(
        tag[1:] if tag[:1] in ("v", "V") else tag,
        html if isinstance(html, str) and html.startswith("https://") else "",
        tuple(assets),
    )


_release_lock = threading.Lock()
_release_cache: dict[str, tuple[float, Release | None, str]] = {}


def clear_release_cache() -> None:
    with _release_lock:
        _release_cache.clear()


def get_release(
    pack: str,
    fetcher: Callable[[str], object] | None = None,
    now: Callable[[], float] = time.monotonic,
) -> tuple[Release | None, str]:
    """(release, error) for a pack's newest GitHub release, cached 10 minutes."""
    from core.unity_tools import fetch_json

    with _release_lock:
        cached = _release_cache.get(pack)
        if cached is not None:
            stamp, release, error = cached
            ttl = RELEASE_TTL if release is not None else _FAILURE_TTL
            if now() - stamp < ttl:
                return release, error
    try:
        release = parse_release((fetcher or fetch_json)(PACKS[pack].api_url))
        error = ""
    except (OSError, HTTPException, ValueError, TypeError, KeyError) as exc:
        release, error = (
            None,
            msg("tools.message.release_could_not_loaded_reason", reason=exc),
        )
    with _release_lock:
        _release_cache[pack] = (now(), release, error)
    return release, error


def find_asset(release: Release, build: PackBuild) -> ReleaseAsset | None:
    return next((a for a in release.assets if build.asset.fullmatch(a.name)), None)


# ── Recommendation ──


def _reason(code: str, detail: str = "") -> dict[str, str]:
    return {"code": code, "detail": detail}


def uud_start(scan: ScanResult | None, target: str) -> int:
    """The first UniversalUnityDemosaics option for this game."""
    if target != TARGET_BE5_MONO or scan is None:
        return 0
    if scan.live2d:
        return UUD_CUBISM_OPTION
    if scan.code_names and not scan.asset_names:
        return UUD_DUMB_TYPE_OPTION
    return 0


def recommend(
    scan: ScanResult, backend: str, installed: dict[str, object] | None
) -> dict[str, object]:
    """Pick the pack more likely to work; the first rule that applies wins."""
    names = scan.asset_names or scan.code_names
    found = [_reason("name", n) for n in scan.asset_names[:3]]
    found += [_reason("code_name", n) for n in scan.code_names[: 3 - len(found)]]
    installed_major = installed.get("major") if installed else None
    installed_backend = installed.get("backend") if installed else None
    if backend == "il2cpp":
        pack, reasons = "sw", [_reason("il2cpp"), *found]
    elif installed_major == 6 and installed_backend == "mono":
        pack, reasons = "sw", [_reason("bepinex6_mono"), *found]
    elif scan.live2d:
        pack, reasons = "uud", [_reason("live2d"), *found]
    elif names and not scan.uud_keyword:
        pack, reasons = "sw", [_reason("romaji"), *found]
    elif names:
        pack, reasons = "uud", [_reason("uud_log"), *found]
    else:
        pack, reasons = "sw", [_reason("wider_search")]
    target = select_target(backend, installed)
    return {
        "pack": pack,
        "reasons": reasons,
        "uud_start": uud_start(scan, target.id if target else ""),
    }


# ── Manifest ──


def plugin_dir(folder: str) -> Path:
    return Path(folder) / "BepInEx" / "plugins" / PLUGIN_FOLDER


def _check_no_links(folder: str) -> Path:
    from core.game_tools import GameToolError

    root = Path(folder)
    target = plugin_dir(folder)
    for path in (root / "BepInEx", root / "BepInEx" / "plugins", target):
        if path.is_symlink():
            raise GameToolError(
                msg("tools.message.refusing_symbolic_link", name=path.name)
            )
    return target


@dataclass
class Manifest:
    pack: str
    version: str
    target: str
    files: list[dict[str, str]]  # {"name", "sha256"}
    options: list[list[str]]
    option: int
    tried: list[tuple[str, int]]
    changed_at: float

    def to_json(self) -> dict[str, object]:
        return {
            "pack": self.pack,
            "version": self.version,
            "target": self.target,
            "files": self.files,
            "options": self.options,
            "option": self.option,
            "tried": [[pack, index] for pack, index in self.tried],
            "changed_at": self.changed_at,
        }


def _valid_file_name(name: object) -> bool:
    return isinstance(name, str) and Path(name).name == name and name in _KNOWN_FILES


def read_manifest(folder: str) -> Manifest | None:
    path = plugin_dir(folder) / MANIFEST
    try:
        if path.is_symlink():
            return None
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    data = cast(dict[str, object], raw)
    pack, target = data.get("pack"), data.get("target")
    if not isinstance(pack, str) or not isinstance(target, str):
        return None
    if (pack, target) not in CATALOG:
        return None
    files: list[dict[str, str]] = []
    raw_files = data.get("files")
    if not isinstance(raw_files, list):
        return None
    for raw_item in cast(list[object], raw_files):
        if not isinstance(raw_item, dict):
            return None
        item = cast(dict[str, object], raw_item)
        name, sha = item.get("name"), item.get("sha256")
        if not _valid_file_name(name) or not isinstance(sha, str):
            return None
        files.append({"name": str(name), "sha256": sha})
    raw_options = data.get("options")
    if not isinstance(raw_options, list) or not raw_options:
        return None
    names = {f["name"] for f in files}
    options: list[list[str]] = []
    for raw_option in cast(list[object], raw_options):
        if not isinstance(raw_option, list):
            return None
        option = [str(n) for n in cast(list[object], raw_option) if isinstance(n, str)]
        if not option or any(n not in names for n in option):
            return None
        options.append(option)
    index = data.get("option")
    if not isinstance(index, int) or isinstance(index, bool):
        return None
    if not 0 <= index < len(options):
        return None
    tried: list[tuple[str, int]] = []
    raw_tried = data.get("tried")
    if isinstance(raw_tried, list):
        for entry in cast(list[object], raw_tried):
            if isinstance(entry, list) and len(cast(list[object], entry)) == 2:
                tried_pack, tried_index = cast(list[object], entry)
                if (
                    isinstance(tried_pack, str)
                    and tried_pack in PACKS
                    and isinstance(tried_index, int)
                    and not isinstance(tried_index, bool)
                ):
                    tried.append((tried_pack, tried_index))
    changed_at = data.get("changed_at")
    version = data.get("version")
    return Manifest(
        pack,
        version if isinstance(version, str) else "",
        target,
        files,
        options,
        index,
        tried,
        float(changed_at) if isinstance(changed_at, (int, float)) else 0.0,
    )


def _write_manifest(folder: str, manifest: Manifest) -> None:
    target = plugin_dir(folder) / MANIFEST
    temporary = target.with_name(MANIFEST + _PART_SUFFIX)
    _ = temporary.write_text(json.dumps(manifest.to_json(), indent=2), encoding="utf-8")
    os.replace(temporary, target)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _apply_option(folder: str, manifest: Manifest, index: int) -> None:
    """Rename the pack's DLLs so only the files of option `index` load."""
    from core.game_tools import GameToolError

    base = plugin_dir(folder)
    wanted = set(manifest.options[index])
    for entry in manifest.files:
        name = entry["name"]
        on, off = base / name, base / (name + OFF_SUFFIX)
        if on.is_symlink() or off.is_symlink():
            raise GameToolError(msg("tools.message.refusing_symbolic_link", name=name))
        if name in wanted:
            if not on.is_file():
                if not off.is_file():
                    raise GameToolError(
                        msg(
                            "tools.message.missing_install_decensor_pack_again",
                            name=name,
                        )
                    )
                os.replace(off, on)
        elif on.is_file():
            if off.exists():
                off.unlink()
            os.replace(on, off)
        elif not off.is_file():
            raise GameToolError(
                msg("tools.message.missing_install_decensor_pack_again", name=name)
            )


def _remove_files(folder: str, manifest: Manifest | None) -> None:
    base = plugin_dir(folder)
    if manifest is not None:
        for entry in manifest.files:
            for name in (entry["name"], entry["name"] + OFF_SUFFIX):
                path = base / name
                if path.is_symlink():
                    continue
                if path.is_file() and (
                    not entry["sha256"] or _sha256(path) == entry["sha256"]
                ):
                    path.unlink()
    for name in (MANIFEST, MANIFEST + _PART_SUFFIX):
        path = base / name
        if path.is_file() and not path.is_symlink():
            path.unlink()


# ── Install, switch, remove ──


def install_pack(
    folder: str,
    pack: str,
    target: str,
    zip_path: str,
    version: str,
    start: int = 0,
    tried: list[tuple[str, int]] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, object]:
    """Put a pack's DLLs for `target` in the plugin folder with option `start` on.

    Only the expected DLL base names are taken from the zip, from any folder in
    it; no path from the zip is used. A pack wLib installed before is replaced.
    """
    import zipfile

    from core.game_tools import GameToolError

    build = CATALOG.get((pack, target))
    if build is None:
        raise GameToolError(msg("tools.message.pack_not_available_for_bepinex_build"))
    if not 0 <= start < len(build.options):
        start = 0
    base = _check_no_links(folder)
    wanted = {p.file.lower(): p.file for p in build.plugins}
    picked: dict[str, zipfile.ZipInfo] = {}
    with zipfile.ZipFile(zip_path) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                continue  # symbolic link
            leaf = entry.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
            name = wanted.get(leaf)
            if name and name not in picked:
                if entry.file_size > _MAX_PLUGIN_SIZE:
                    raise GameToolError(
                        msg("tools.message.in_pack_too_large", name=name)
                    )
                picked[name] = entry
        missing = [p.file for p in build.plugins if p.file not in picked]
        if missing:
            raise GameToolError(
                msg(
                    "tools.message.downloaded_pack_does_not_contain",
                    names=msg_list(missing),
                )
            )
        base.mkdir(parents=True, exist_ok=True)
        parts: list[Path] = []
        try:
            files: list[dict[str, str]] = []
            for plugin in build.plugins:
                if cancelled and cancelled():
                    raise GameToolError(msg("tools.message.installation_cancelled"))
                part = base / (plugin.file + _PART_SUFFIX)
                if part.is_symlink():
                    raise GameToolError(
                        msg("tools.message.refusing_symbolic_link", name=part.name)
                    )
                parts.append(part)
                digest = hashlib.sha256()
                with (
                    archive.open(picked[plugin.file]) as source,
                    part.open("wb") as out,
                ):
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
                        _ = out.write(chunk)
                files.append({"name": plugin.file, "sha256": digest.hexdigest()})
            for plugin in build.plugins:
                for name in (plugin.file, plugin.file + OFF_SUFFIX):
                    if (base / name).is_symlink():
                        raise GameToolError(
                            msg("tools.message.refusing_symbolic_link", name=name)
                        )
            # Every new file is in place: now replace the earlier pack.
            _remove_files(folder, read_manifest(folder))
            on = set(build.options[start])
            for plugin, part in zip(build.plugins, parts, strict=True):
                name = plugin.file if plugin.file in on else plugin.file + OFF_SUFFIX
                other = base / (
                    plugin.file + OFF_SUFFIX if plugin.file in on else plugin.file
                )
                if other.is_file():
                    other.unlink()
                os.replace(part, base / name)
            parts.clear()
            history = [entry for entry in (tried or []) if entry != (pack, start)]
            manifest = Manifest(
                pack,
                version,
                target,
                files,
                [list(option) for option in build.options],
                start,
                [*history, (pack, start)],
                time.time(),
            )
            _write_manifest(folder, manifest)
        finally:
            for part in parts:
                part.unlink(missing_ok=True)
    return {"pack": pack, "option": start, "files": len(files)}


def set_option(folder: str, index: int) -> Manifest:
    from core.game_tools import GameToolError

    _ = _check_no_links(folder)
    manifest = read_manifest(folder)
    if manifest is None:
        raise GameToolError(msg("tools.message.no_decensor_pack_installed"))
    if not 0 <= index < len(manifest.options):
        raise GameToolError(msg("internal.unity_decensor.unknown_decensor_option"))
    _apply_option(folder, manifest, index)
    manifest.option = index
    if (manifest.pack, index) not in manifest.tried:
        manifest.tried.append((manifest.pack, index))
    manifest.changed_at = time.time()
    _write_manifest(folder, manifest)
    return manifest


def remove(folder: str) -> dict[str, object]:
    """Delete only what wLib installed; keep BepInEx, other plugins and config."""
    _ = _check_no_links(folder)
    base = plugin_dir(folder)
    manifest = read_manifest(folder)
    _remove_files(folder, manifest)
    leftovers: list[Path] = list(base.glob("*" + _PART_SUFFIX)) if base.is_dir() else []
    for part in leftovers:
        if part.is_file() and not part.is_symlink():
            part.unlink()
    removed = False
    if base.is_dir() and not any(base.iterdir()):
        base.rmdir()
        removed = True
    return {"removed": manifest is not None, "folder_removed": removed}


# ── "Didn't work" ladder ──


@dataclass(frozen=True)
class OtherPack:
    pack: str
    start: int
    count: int


def _walk(start: int, count: int) -> list[int]:
    return [(start + step) % count for step in range(count)]


def plan_next(manifest: Manifest, other: OtherPack | None) -> tuple[str, str, int]:
    """("switch", pack, index) or ("move", other pack, index); raises when done."""
    tried = set(manifest.tried) | {(manifest.pack, manifest.option)}
    count = len(manifest.options)
    for index in _walk(manifest.option + 1, count):
        if (manifest.pack, index) not in tried:
            return "switch", manifest.pack, index
    if other is not None and other.count > 0:
        for index in _walk(other.start, other.count):
            if (other.pack, index) not in tried:
                return "move", other.pack, index
    raise DecensorExhausted


# ── Log summary ──

_LOG_LINE = re.compile(
    r"^\[(?P<level>[A-Za-z]+)\s*:\s*(?P<source>[^\]]*?)\s*\]\s?(?P<message>.*)$"
)


def log_summary(folder: str, manifest: Manifest) -> dict[str, object]:
    """What BepInEx/LogOutput.log says about the option that is on."""
    log = Path(folder) / "BepInEx" / "LogOutput.log"
    try:
        stat = log.stat()
    except OSError:
        return {"state": "not_played", "changed": None, "errors": []}
    if stat.st_mtime <= manifest.changed_at:
        return {"state": "not_played", "changed": None, "errors": []}
    try:
        with log.open("rb") as stream:
            _ = stream.seek(max(0, stat.st_size - LOG_TAIL))
            text = stream.read(LOG_TAIL).decode("utf-8", errors="replace")
    except OSError:
        return {"state": "not_played", "changed": None, "errors": []}
    build = CATALOG.get((manifest.pack, manifest.target))
    names = {
        plugin.name
        for file in manifest.options[manifest.option]
        if build is not None and (plugin := build.plugin(file)) is not None
    }
    loaded: set[str] = set()
    changed = 0
    errors: list[str] = []
    for line in text.splitlines():
        match = _LOG_LINE.match(line.strip())
        if match is None:
            continue
        level, source = match.group("level").lower(), match.group("source")
        message = match.group("message")
        for name in names:
            if f"Loading [{name} " in message:
                loaded.add(name)
        if source in names and any(message.startswith(a) for a in UUD_ACTIONS):
            changed += 1
        if level in ("error", "fatal") and (
            source in names or any(f"[{name} " in message for name in names)
        ):
            if len(errors) < 3:
                errors.append(message.strip()[:300])
    is_loaded = bool(names) and loaded == names
    return {
        "state": "loaded" if is_loaded else "not_loaded",
        "changed": changed if manifest.pack == "uud" else None,
        "errors": errors,
    }


# ── State for the card ──


def option_labels(manifest: Manifest) -> list[str]:
    build = CATALOG.get((manifest.pack, manifest.target))
    labels: list[str] = []
    for file in manifest.options[manifest.option]:
        plugin = build.plugin(file) if build else None
        labels.append(plugin.label if plugin else file)
    return labels


def pack_rows(
    target: Target | None,
    releases: dict[str, tuple[Release | None, str]],
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for pack_id in PACK_ORDER:
        pack = PACKS[pack_id]
        release, error = releases.get(pack_id, (None, ""))
        row: dict[str, object] = {
            "id": pack_id,
            "name": pack.name,
            "author": pack.author,
            "license": pack.license,
            "repo_url": pack.repo_url,
            "version": release.version if release else "",
            "release_url": release.url if release else "",
            "available": False,
            "reason_code": "",
            "reason": "",
            "options": 0,
        }
        build = CATALOG.get((pack_id, target.id)) if target else None
        if target is None:
            row["reason_code"] = "unknown_build"
            row["reason"] = msg("tools.message.unity_backend_must_known")
        elif build is None:
            row["reason_code"] = "needs_bepinex5"
            row["reason"] = msg("tools.message.needs_bepinex_5_for_mono_games")
        elif release is None:
            row["reason_code"] = "release_unavailable"
            row["reason"] = error or msg("tools.message.release_could_not_loaded")
        elif find_asset(release, build) is None:
            row["reason_code"] = "asset_missing"
            row["reason"] = msg("tools.message.release_has_no_file_for_bepinex")
        else:
            row["available"] = True
            row["options"] = len(build.options)
        rows.append(row)
    return rows


def low_chance(scan: ScanResult) -> bool:
    return (
        not scan.asset_names
        and not scan.code_names
        and not scan.unreadable_bundles
        and not scan.live2d
        and not scan.cancelled
    )
