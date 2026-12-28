# SPDX-License-Identifier: GPL-3.0-or-later
"""PyWebView bridge methods for download source preferences (configure-game-download-sources).

The global order and purchase preference (Settings) and one game's override
(Game details). A change writes only the policy: the picker and Download
selected rank sites again when they read links. Queued downloads keep the
site and build they were queued with.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from core import database
from core.api_mixins.base import ApiBase
from core.download_policy import (
    DOWNLOAD_POLICY_SETTING,
    DOWNLOAD_SITES,
    DownloadPolicy,
    DownloadPolicyError,
    download_policy_payload,
    download_policy_written,
    effective_download_policy,
    encode_download_policy,
    encode_global_download_policy,
    normalize_download_policy,
    validate_download_policy,
)
from core.download_ranking import SITE_NAMES
from core.messages import msg
from core.source_choices import sites_off


def _error(exc: DownloadPolicyError) -> dict[str, object]:
    return {"success": False, "error": str(exc), "error_code": exc.code}


def _sites() -> list[dict[str, object]]:
    off = sites_off()
    return [
        {
            "site": site,
            "display_name": SITE_NAMES[site],
            # Turned off on this device: kept in an order, skipped here.
            "enabled": site not in off,
        }
        for site in DOWNLOAD_SITES
    ]


def _global() -> DownloadPolicy:
    return normalize_download_policy(database.get_setting(DOWNLOAD_POLICY_SETTING))


def _global_payload(policy: DownloadPolicy) -> dict[str, object]:
    return {
        "order": list(policy.order or ()),
        "prefer_purchases": bool(policy.prefer_purchases),
    }


def _merge(current: DownloadPolicy, wanted: DownloadPolicy) -> DownloadPolicy:
    return DownloadPolicy(
        wanted.order if wanted.order is not None else current.order,
        wanted.prefer_purchases
        if wanted.prefer_purchases is not None
        else current.prefer_purchases,
    )


class DownloadPolicyMixin(ApiBase):
    # ---------------------------------------------------------------------
    # Global policy
    # ---------------------------------------------------------------------

    def get_download_policy(self) -> dict[str, object]:
        """The global download order, the purchase preference and the sites."""
        return {
            "success": True,
            "policy": _global_payload(_global()),
            "sites": _sites(),
        }

    def set_download_policy(self, policy: object) -> dict[str, object]:
        """Change the keys in `policy`; an empty `order` is automatic.

        `previous` is the whole earlier policy: set it again to undo.
        """
        try:
            wanted = validate_download_policy(policy)
        except DownloadPolicyError as exc:
            return _error(exc)
        previous: dict[str, object] = {}

        def change(stored: str | None) -> str | None:
            current = normalize_download_policy(stored)
            previous.update(_global_payload(current))
            value = encode_global_download_policy(_merge(current, wanted))
            return None if value == (stored or "") else value

        _ = database.modify_setting(DOWNLOAD_POLICY_SETTING, change)
        return {
            "success": True,
            "policy": _global_payload(_global()),
            "previous": previous,
        }

    def reset_download_policy(self) -> dict[str, object]:
        """Automatic order, no purchase preference; `previous` is for Undo."""
        previous: dict[str, object] = {}

        def change(stored: str | None) -> str | None:
            previous.update(_global_payload(normalize_download_policy(stored)))
            return None if stored == "{}" else "{}"

        _ = database.modify_setting(DOWNLOAD_POLICY_SETTING, change)
        return {
            "success": True,
            "policy": _global_payload(_global()),
            "previous": previous,
        }

    # ---------------------------------------------------------------------
    # One game
    # ---------------------------------------------------------------------

    def get_game_download_policy(self, game_id: object) -> dict[str, object]:
        """One game's own policy (None when it inherits), the global one and the result."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = database.get_game(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        own = normalize_download_policy(game.get("download_policy"))
        global_policy = _global()
        effective = effective_download_policy(own, global_policy)
        return {
            "success": True,
            "game_id": gid,
            "game_policy": download_policy_payload(own),
            "global_policy": _global_payload(global_policy),
            "effective": {
                "order": list(effective.order),
                "order_from": effective.order_from,
                "prefer_purchases": effective.prefer_purchases,
                "purchases_from": effective.purchases_from,
            },
            "sites": _sites(),
        }

    def set_game_download_policy(
        self, game_id: object, policy: object, replace: object = False
    ) -> dict[str, object]:
        """Set keys of one game's policy; a key set to None inherits again.

        `policy` None (or `"inherit"`) clears the whole game policy. With
        `replace` the stored policy becomes `policy` exactly (None: never
        written), for Undo with `previous`.
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        cleared: set[str] = set()
        wanted = DownloadPolicy()
        clear_all = policy is None or policy == "inherit"
        if not clear_all:
            if not isinstance(policy, Mapping):
                return _error(
                    DownloadPolicyError(
                        "invalid_policy",
                        msg("downloads.message.download_choice_not_valid"),
                    )
                )
            raw = cast(Mapping[object, object], policy)
            cleared = {str(key) for key, value in raw.items() if value is None}
            try:
                wanted = validate_download_policy(
                    {key: value for key, value in raw.items() if value is not None}
                )
            except DownloadPolicyError as exc:
                return _error(exc)
        exact = replace is True

        def change(stored: str) -> str | None:
            if exact:
                if clear_all:
                    return ""
                return encode_download_policy(wanted)
            if clear_all:
                return "{}" if download_policy_written(stored) else None
            current = normalize_download_policy(stored)
            merged = _merge(current, wanted)
            merged = DownloadPolicy(
                None if "order" in cleared else merged.order,
                None if "prefer_purchases" in cleared else merged.prefer_purchases,
            )
            return encode_download_policy(merged)

        written = database.change_download_policy(gid, change)
        if written is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        before, after = written
        return {
            "success": True,
            "changed": before != after,
            "previous": download_policy_payload(normalize_download_policy(before))
            if download_policy_written(before)
            else None,
            "game_policy": download_policy_payload(normalize_download_policy(after)),
            "changed_game_ids": [gid],
        }
