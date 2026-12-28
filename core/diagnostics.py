# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

from copy import deepcopy
import getpass
import importlib
import os
import platform
import re
import sys
import threading
from collections.abc import Callable
from typing import cast

from core import database, i18n
from core.host_platform import (
    get_data_dir,
    host_which,
    is_flatpak,
    is_linux,
    is_windows,
)

_stages: dict[str, dict[str, object]] = {}
_stage_lock = threading.Lock()


def record_renderer_stage(stage: str, details: dict[str, object]) -> None:
    with _stage_lock:
        _stages[stage] = deepcopy(details)


def get_renderer_stages() -> dict[str, dict[str, object]]:
    with _stage_lock:
        return deepcopy(_stages)


_KIND_LABELS = {
    "appimage": "AppImage",
    "windows-msi": "Windows MSI",
    "windows-portable": "Windows portable",
    "deb": "deb package",
    "rpm": "rpm package",
}


def packaging_label() -> str:
    from core.app_update import detect_install_kind

    if is_flatpak():
        return "Flatpak"
    frozen = bool(getattr(sys, "frozen", False))
    kind = detect_install_kind(
        frozen=frozen,
        platform="win32" if is_windows() else "linux",
        flatpak=False,
    )
    label = _KIND_LABELS.get(kind)
    if label:
        return label
    if os.environ.get("APPIMAGE"):
        return "AppImage"
    if not frozen:
        return "Source"
    if is_windows():
        return "Windows build"
    root = str(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
    if root == "/opt/wlib" or root.startswith("/opt/wlib/"):
        return "Native package"
    return "tar.gz"


def rendering_summary(stages: dict[str, dict[str, object]]) -> dict[str, object]:
    """The rendering mode and its reason, from the startup renderer stage.

    Empty when the startup stage has no rendering decision (an older start
    path, or a test that did not record one).
    """
    startup = stages.get("startup") or {}
    mode = startup.get("render_mode")
    if not mode:
        return {}
    return {
        "mode": str(mode),
        "reason": str(startup.get("render_mode_reason") or ""),
        "detail": str(startup.get("render_mode_detail") or ""),
        "fallback_at": str(startup.get("render_fallback_at") or ""),
    }


def collect_source_status() -> list[dict[str, object]]:
    """Read-only provider health table for Diagnostics (never sends requests)."""
    from core import source_choices
    from core.sources.base import CHECK_CAPABILITIES, Capability, SourceProvider

    # A static import of the registry closes an import cycle through app_log,
    # and tests stub importlib.import_module for the Qt probe.
    registry_mod = cast(
        object, __import__("core.sources.registry", fromlist=("PROVIDERS",))
    )
    providers = cast(tuple[SourceProvider, ...], getattr(registry_mod, "PROVIDERS"))

    sites_off = source_choices.sites_off()
    is_local_only = source_choices.local_only()
    try:
        rows = database.get_source_health()
    except Exception:
        rows = []
    by_site: dict[str, list[database.SourceHealthRow]] = {}
    for row in rows:
        by_site.setdefault(row["site"], []).append(row)

    result: list[dict[str, object]] = []
    for provider in providers:
        site = provider.id
        site_rows = by_site.get(site, [])
        # Only update checks write the record. itch.io and Anime-Sharing give
        # nothing but catalog values; DLsite is read live, but not by checks.
        update_checked = bool(provider.capabilities & CHECK_CAPABILITIES)
        catalog_only = not update_checked and provider.capabilities <= {
            Capability.IDENTIFY,
            Capability.VALUES,
        }
        if site in sites_off:
            access = "off"
        elif is_local_only:
            access = "local_only"
        else:
            access = "on"
        last_success_at = max(
            (r["last_success_at"] for r in site_rows if r["last_success_at"]),
            default="",
        )
        failed_rows = [r for r in site_rows if r["state"]]
        state = ""
        failed_at = ""
        retry_at = ""
        affected_games = 0
        if failed_rows:
            primary = max(
                failed_rows,
                key=lambda r: (
                    r["last_failed_at"],
                    1 if r["operation"] == "versions" else 0,
                ),
            )
            state = primary["state"]
            failed_at = primary["last_failed_at"]
            retry_at = next((r["retry_at"] for r in failed_rows if r["retry_at"]), "")
            affected_games = len({gid for r in failed_rows for gid in r["game_ids"]})
        result.append(
            {
                "site": site,
                "display_name": provider.display_name,
                "access": access,
                "catalog_only": catalog_only,
                "update_checked": update_checked,
                "checked": bool(site_rows),
                "last_success_at": last_success_at,
                "state": state,
                "failed_at": failed_at,
                "retry_at": retry_at,
                "affected_games": affected_games,
            }
        )
    return result


def collect_basic(app_version: str, extension_version: str) -> dict[str, object]:
    os_name = platform.platform()
    if is_linux():
        try:
            release = platform.freedesktop_os_release()
            os_name = release.get("PRETTY_NAME", os_name)
        except OSError:
            pass
    elif is_windows():
        os_name = "Windows " + " ".join(part for part in platform.win32_ver() if part)
    qt_version: str | None = None
    webengine_version: str | None = None
    try:
        qt_core = importlib.import_module("qtpy.QtCore")
        qt_version = cast(Callable[[], str], qt_core.qVersion)()
        webengine = importlib.import_module("qtpy.QtWebEngineCore")
        version = getattr(webengine, "qWebEngineVersion", None)
        if callable(version):
            webengine_version = str(version())
    except (ImportError, RuntimeError, AttributeError):
        pass
    stages = get_renderer_stages()
    count = database.get_game_count()
    size = 0
    for path in (database.DB_PATH, database.DB_PATH + "-wal"):
        try:
            size += os.path.getsize(path)
        except OSError:
            pass
    return {
        "app_version": app_version,
        "extension_version": extension_version,
        "packaging": packaging_label(),
        "os": os_name,
        "platform": sys.platform,
        "language": i18n.language(),
        "python": platform.python_version(),
        "qt": qt_version,
        "webengine": webengine_version,
        "rendering": rendering_summary(stages),
        "renderer_stages": stages,
        "data_path": get_data_dir(),
        "database_path": database.DB_PATH,
        "log_path": os.path.join(get_data_dir(), "logs"),
        "database_bytes": size,
        "game_count": count,
        "source_status": collect_source_status(),
    }


def collect_tools(
    runner_lookup: Callable[[], dict[str, object]],
    extension_lookup: Callable[[], object],
) -> dict[str, object]:
    tools: dict[str, object] = {
        name: host_which(name) for name in ("7zz", "7z", "7za", "bsdtar", "unrar")
    }
    if is_linux():
        tools["wine"] = host_which("wine")
        tools["runners"] = runner_lookup().get("runners", [])
        from core.umu import get_umu_status, runtime_status

        tools["umu"] = {
            **get_umu_status(),
            "runtime": runtime_status(str(database.get_setting("proton_path") or "")),
        }
    tools["extension"] = extension_lookup()
    return tools


def redact_paths(text: str) -> str:
    home = os.path.expanduser("~").rstrip("/\\")
    flags = re.IGNORECASE if is_windows() else 0
    if home:
        pattern = re.escape(home)
        if is_windows():
            pattern = r"[/\\]".join(
                re.escape(part) for part in re.split(r"[/\\]", home)
            )
        text = re.sub(pattern + r"(?=$|[/\\\s\"'])", "~", text, flags=flags)
    username = getpass.getuser()
    if len(username) >= 3:
        text = re.sub(
            r"(?<=[/\\])" + re.escape(username) + r"(?=$|[/\\\s\"'])",
            "<user>",
            text,
            flags=flags,
        )
    return text


def build_report(
    basic: dict[str, object], tools: dict[str, object] | None = None
) -> str:
    # Only collector fields enter reports; callers cannot accidentally include game records.
    allowed = (
        "app_version",
        "extension_version",
        "packaging",
        "os",
        "platform",
        "language",
        "python",
        "qt",
        "webengine",
        "rendering",
        "renderer_stages",
        "data_path",
        "database_path",
        "log_path",
        "database_bytes",
        "game_count",
        "source_status",
    )
    lines = ["wLib diagnostics"]

    def _format_source_status_row(raw: object) -> str | None:
        if not isinstance(raw, dict):
            return None
        row = cast(dict[str, object], raw)
        name = str(row.get("display_name") or row.get("site") or "").strip()
        if not name:
            return None
        access_raw = str(row.get("access") or "on")
        access_label = (
            "off"
            if access_raw == "off"
            else "Local only"
            if access_raw == "local_only"
            else "on"
        )
        if row.get("catalog_only"):
            return f"{name}: {access_label}, catalog only"
        if row.get("update_checked") is False:
            return f"{name}: {access_label}, not read by update checks"
        state = str(row.get("state") or "").strip()
        last_success = str(row.get("last_success_at") or "").strip()
        if state:
            failed_at = str(row.get("failed_at") or "").strip()
            retry_at = str(row.get("retry_at") or "").strip()
            count_raw = row.get("affected_games")
            count = (
                count_raw
                if isinstance(count_raw, int) and not isinstance(count_raw, bool)
                else 0
            )
            parts = [access_label, f"state={state}"]
            if failed_at:
                parts.append(f"failed_at={failed_at}")
            if retry_at:
                parts.append(f"retry_at={retry_at}")
            parts.append(f"{count} {'game' if count == 1 else 'games'}")
            parts.append(f"last_success={last_success or 'never'}")
            return f"{name}: {', '.join(parts)}"
        if row.get("checked") or last_success:
            return (
                f"{name}: {access_label}, ok, last_success={last_success or 'unknown'}"
            )
        return f"{name}: {access_label}, never checked"

    def append(
        label: str, value: object, depth: int = 0, missing: str = "Not available"
    ) -> None:
        prefix = "  " * depth
        if label == "source_status" and isinstance(value, list):
            if not value:
                lines.append(f"{prefix}{label}: {missing}")
                return
            lines.append(f"{prefix}{label}:")
            for item in cast(list[object], value):
                formatted = _format_source_status_row(item)
                if formatted:
                    lines.append(f"{prefix}  {formatted}")
            return
        if isinstance(value, (dict, list)) and not value:
            lines.append(f"{prefix}{label}: {missing}")
        elif isinstance(value, dict):
            lines.append(f"{prefix}{label}:")
            for key, item in cast(dict[str, object], value).items():
                append(key, item, depth + 1, missing)
        elif isinstance(value, list):
            lines.append(f"{prefix}{label}:")
            for item in cast(list[object], value):
                append("runner", item, depth + 1, missing)
        else:
            lines.append(
                f"{prefix}{label}: {value if value is not None and value != '' else missing}"
            )

    for key in allowed:
        append(key, basic.get(key))
    if tools is not None:
        # A tool lookup that ran and found nothing is "Not found", as on the page.
        append("tools", tools, missing="Not found")
    return redact_paths("\n".join(lines))
