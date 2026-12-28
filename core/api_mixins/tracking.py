# SPDX-License-Identifier: GPL-3.0-or-later
"""PyWebView bridge methods for version and status tracking (configure-independent-game-tracking).

Global policies (Settings) and per-game policies (Game details). A change
writes only the policy: the effective result is recomputed from stored
evidence when a game is read, so it sends no request and is never a release
(no notification, no skip change, no installed or finished version change).
"""

from __future__ import annotations

from collections.abc import Mapping
from core import database
from core.api_mixins.base import ApiBase
from core.messages import msg
from core.source_choices import sites_off
from core.sources.registry import get_provider
from core.sources.tracking import (
    derive_tracking,
    game_policy,
    read_global_policy,
)
from core.tracking_policy import (
    ROLE_PROVIDERS,
    TRACKING_POLICY_COLUMN,
    TRACKING_POLICY_SETTING,
    TRACKING_ROLES,
    RolePolicy,
    TrackingPolicyError,
    encode_global_policy,
    normalize_tracking_policy,
    role_payload,
    tracking_policy_payload,
    tracking_policy_written,
    validate_role_policy,
)


def _error(exc: TrackingPolicyError) -> dict[str, object]:
    return {"success": False, "error": str(exc), "error_code": exc.code}


def _providers(role: str) -> list[dict[str, object]]:
    off = sites_off()
    rows: list[dict[str, object]] = []
    for site in ROLE_PROVIDERS[role]:
        provider = get_provider(site)
        rows.append(
            {
                "site": site,
                "display_name": provider.display_name if provider else site,
                # Turned off on this device: kept in a policy, skipped here.
                "enabled": site not in off,
            }
        )
    return rows


def _global_payload(policy: Mapping[str, RolePolicy]) -> dict[str, object]:
    return {
        role: role_payload(policy[role])
        if role in policy
        else {"mode": "automatic", "sources": []}
        for role in TRACKING_ROLES
    }


def _parse(
    role: object, policy: object
) -> tuple[str, RolePolicy] | TrackingPolicyError:
    try:
        return validate_role_policy(role, policy)
    except TrackingPolicyError as exc:
        return exc


class TrackingMixin(ApiBase):
    # ---------------------------------------------------------------------
    # Global policies
    # ---------------------------------------------------------------------

    def get_tracking_policy(self) -> dict[str, object]:
        """The global version and status policies and the sources of each role."""
        return {
            "success": True,
            "policy": _global_payload(read_global_policy()),
            "providers": {role: _providers(role) for role in TRACKING_ROLES},
        }

    def set_tracking_policy(self, role: object, policy: object) -> dict[str, object]:
        """Set one role's global policy; `{"mode": "automatic"}` resets it.

        `previous` is the role's earlier policy: set it again to undo.
        """
        parsed = _parse(role, policy)
        if isinstance(parsed, TrackingPolicyError):
            return _error(parsed)
        name, wanted = parsed
        previous: dict[str, object] = {}

        def change(stored: str | None) -> str | None:
            current = normalize_tracking_policy(stored)
            previous.update(
                role_payload(current[name])
                if name in current
                else {"mode": "automatic", "sources": []}
            )
            updated = {key: value for key, value in current.items() if key != name}
            if not wanted.automatic:
                updated[name] = wanted
            value = encode_global_policy(updated)
            return None if value == (stored or "") else value

        _ = database.modify_setting(TRACKING_POLICY_SETTING, change)
        return {
            "success": True,
            "policy": _global_payload(read_global_policy()),
            "previous": previous,
        }

    def reset_tracking_policy(self) -> dict[str, object]:
        """Make both roles automatic again; `previous` holds both for Undo."""
        previous: dict[str, object] = {}

        def change(stored: str | None) -> str | None:
            previous.update(_global_payload(normalize_tracking_policy(stored)))
            return None if stored == "{}" else "{}"

        _ = database.modify_setting(TRACKING_POLICY_SETTING, change)
        return {
            "success": True,
            "policy": _global_payload(read_global_policy()),
            "previous": previous,
        }

    # ---------------------------------------------------------------------
    # One game
    # ---------------------------------------------------------------------

    def get_game_tracking(self, game_id: object) -> dict[str, object]:
        """One game's policies, what each source reported and the result."""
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
        game["links"] = database.get_game_links(gid)
        rows = database.get_game_source_states([gid]).get(gid, {})
        global_policy = read_global_policy()
        tracking = derive_tracking(game, rows, global_policy)
        own = game_policy(game)
        roles: dict[str, object] = {}
        for role in TRACKING_ROLES:
            result = tracking.version if role == "version" else tracking.status
            roles[role] = {
                **result.payload(),
                "game_policy": role_payload(own[role]) if role in own else None,
                "global_policy": role_payload(global_policy[role])
                if role in global_policy
                else {"mode": "automatic", "sources": []},
                "observations": [item.payload() for item in result.observations],
                "providers": _providers(role),
            }
        return {"success": True, "game_id": gid, "roles": roles}

    def set_game_tracking_policy(
        self, game_id: object, role: object, policy: object
    ) -> dict[str, object]:
        """Set one role's policy for one game; None (or `"inherit"`) inherits again.

        For Undo, pass the previous choice for this role, or None to inherit. The
        stored skip, installed and finished versions do not change.
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        if policy is None or policy == "inherit":
            if not isinstance(role, str) or role not in TRACKING_ROLES:
                return _error(
                    TrackingPolicyError(
                        "invalid_role",
                        msg("updates.message.choose_version_or_status_tracking"),
                    )
                )
            name, wanted = role, None
        else:
            parsed = _parse(role, policy)
            if isinstance(parsed, TrackingPolicyError):
                return _error(parsed)
            name, wanted = parsed
        written = database.change_tracking_role(gid, name, wanted)
        if written is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        stored, changed = written
        previous: dict[str, object] = {
            TRACKING_POLICY_COLUMN: tracking_policy_payload(
                normalize_tracking_policy(stored)
            )
            if tracking_policy_written(stored)
            else None
        }
        return {
            "success": True,
            "changed": changed,
            "previous": previous,
            "changed_game_ids": [gid],
        }
