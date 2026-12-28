# SPDX-License-Identifier: GPL-3.0-or-later
"""DLsite account purchases: read, preview and import (design D2, D3)."""

from __future__ import annotations

import logging
import sqlite3
from typing import cast

from core import dlsite_import
from core.api_mixins.base import ApiBase
from core.dlsite_purchases import PurchaseRead
from core.messages import msg

_log = logging.getLogger("wlib.dlsite")


class DlsiteMixin(ApiBase):
    def start_dlsite_purchase_read(
        self, allow_network_once: object = False
    ) -> dict[str, object]:
        """Start reading the signed-in DLsite account's purchases."""
        from core.network_policy import require_explicit_network_action

        if blocked := require_explicit_network_action(
            action=msg("frame.network.action.dlsite_purchase_read"),
            site="dlsite",
            allow_network_once=allow_network_once,
        ):
            return blocked
        return self.dlsite_purchase_reader.start(
            allow_network_once=allow_network_once is True
        )

    def get_dlsite_purchase_read_status(self) -> dict[str, object]:
        return self.dlsite_purchase_reader.status()

    def cancel_dlsite_purchase_read(self) -> dict[str, object]:
        return self.dlsite_purchase_reader.cancel()

    def import_dlsite_purchases(
        self, read_id: object = "", worknos: object = None
    ) -> dict[str, object]:
        """Add the selected new purchases as owned games and link matched games."""
        if not isinstance(read_id, str) or not isinstance(worknos, list):
            return {
                "success": False,
                "error": msg("add.dlsite.choose_purchases_to_import"),
            }
        chosen = [
            item.strip()
            for item in cast(list[object], worknos)
            if isinstance(item, str) and item.strip()
        ][:5000]
        held = self.dlsite_purchase_reader.held(read_id)
        if not isinstance(held, PurchaseRead):
            return held
        try:
            result = dlsite_import.import_purchases(held.games, chosen)
        except sqlite3.Error as exc:
            _log.exception("DLsite purchase import failed")
            return {
                "success": False,
                "error": msg(
                    "add.dlsite.import_could_not_saved_and_library", reason=exc
                ),
                "error_code": "import_failed",
            }
        changed = cast(list[int], result["added_ids"]) + cast(
            list[int], result["linked_ids"]
        )
        if changed:
            _ = dlsite_import.record_purchase_values(held.games, held.read_at)
            self.source_resolver.enqueue(changed)
            self._refresh_synced_library()
        self.dlsite_purchase_reader.set_preview(read_id, self._dlsite_preview(held))
        return {"success": True, **result}
