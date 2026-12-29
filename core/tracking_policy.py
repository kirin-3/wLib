# SPDX-License-Identifier: GPL-3.0-or-later
"""Version and development-status tracking policies (configure-independent-game-tracking).

Two independent roles, `version` and `status`, each with a sparse policy:

- `game_tracking_policy` (general setting, exported and synced): a JSON
  object `{role: {"mode": ..., "sources": [...]}}`. A role that is not in the
  object is automatic. Blank means never set; `{}` is an explicit reset, so an
  older file that lacks the key never resets the policy.
- `games.tracking_policy`: the same shape for one game. A role that is not in
  the object inherits the global policy; `{"mode": "automatic"}` keeps the
  game automatic under an explicit global policy. Blank means never set; `{}`
  is an explicit clear.

Modes: `automatic` keeps the built-in rules (the legacy projection), `preferred`
uses the first usable source of an ordered list (the rest are fallbacks) and
`multiple` compares every usable source of the list. A source is a provider
id; F95 and LC follow the thread in `f95_url` and `lc_url`. Only providers
that can give the role are kept: a newer wLib may know more, so unknown ids
are dropped on read and import.

The policies are intent only. What each source reported stays in the
device-local `game_source_state` rows, so a backup or sync file carries the
policies without any observation. Pure value handling: `core.database` and
`core.library_backup` import this module.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import NamedTuple, cast

from core.messages import msg

TRACKING_POLICY_SETTING = "game_tracking_policy"
TRACKING_POLICY_COLUMN = "tracking_policy"
TRACKING_ROLES: tuple[str, ...] = ("version", "status")
TRACKING_MODES: tuple[str, ...] = ("automatic", "preferred", "multiple")
# The providers that can give each role, in built-in order: providers with
# `Capability.VERSION`, and providers with thread states or a dev status
# (`core.sources.registry`; a test keeps them equal).
ROLE_PROVIDERS: dict[str, tuple[str, ...]] = {
    "version": ("f95", "lc", "ryuugames"),
    "status": ("f95", "lc", "vndb"),
}


class RolePolicy(NamedTuple):
    mode: str = "automatic"
    sources: tuple[str, ...] = ()

    @property
    def automatic(self) -> bool:
        return self.mode == "automatic"


AUTOMATIC = RolePolicy()

type TrackingPolicy = dict[str, RolePolicy]


class TrackingPolicyError(ValueError):
    """An invalid policy, with a plain message for the UI."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


def _decode(value: object) -> object:
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            return cast(object, json.loads(value))
        except ValueError:
            return None
    return value


def tracking_policy_written(value: object) -> bool:
    """Whether a stored policy value was ever written (`{}` included)."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, Mapping)


def normalize_role_policy(role: str, value: object) -> RolePolicy | None:
    """One role's policy in stored form, or None when it is unusable.

    Unknown and incapable providers and repeats are dropped. A `preferred` or
    `multiple` policy with no usable provider left is unusable.
    """
    if role not in ROLE_PROVIDERS or not isinstance(value, Mapping):
        return None
    raw = cast(Mapping[object, object], value)
    mode = raw.get("mode")
    mode_text = mode.strip().lower() if isinstance(mode, str) else ""
    if mode_text not in TRACKING_MODES:
        return None
    if mode_text == "automatic":
        return AUTOMATIC
    allowed = ROLE_PROVIDERS[role]
    sources: list[str] = []
    items = raw.get("sources")
    if isinstance(items, list):
        for item in cast(list[object], items):
            if isinstance(item, str):
                site = item.strip().lower()
                if site in allowed and site not in sources:
                    sources.append(site)
    if not sources:
        return None
    return RolePolicy(mode_text, tuple(sources))


def normalize_tracking_policy(value: object) -> TrackingPolicy:
    """`{role: RolePolicy}` of a stored or imported value; unusable roles are left out."""
    decoded = _decode(value)
    if not isinstance(decoded, Mapping):
        return {}
    raw = cast(Mapping[object, object], decoded)
    policy: TrackingPolicy = {}
    for role in TRACKING_ROLES:
        role_policy = normalize_role_policy(role, raw.get(role))
        if role_policy is not None:
            policy[role] = role_policy
    return policy


def role_payload(policy: RolePolicy) -> dict[str, object]:
    return {"mode": policy.mode, "sources": list(policy.sources)}


def tracking_policy_payload(policy: Mapping[str, RolePolicy]) -> dict[str, object]:
    """The JSON object form (exports, the bridge, the stored text)."""
    return {
        role: role_payload(policy[role]) for role in TRACKING_ROLES if role in policy
    }


def encode_tracking_policy(policy: Mapping[str, RolePolicy]) -> str:
    """The stored form; `{}` (an explicit reset or clear) when no role is set."""
    return json.dumps(tracking_policy_payload(policy), separators=(",", ":"))


def encode_global_policy(policy: Mapping[str, RolePolicy]) -> str:
    """The stored global form: an automatic role is the same as no role."""
    return encode_tracking_policy(
        {role: item for role, item in policy.items() if not item.automatic}
    )


def validate_role_policy(role: object, value: object) -> tuple[str, RolePolicy]:
    """Check one submitted role policy; raises `TrackingPolicyError`.

    Nothing is dropped silently: an unknown role or mode, an unknown or
    incapable provider and a repeat are errors, so a bad policy never
    replaces the stored one in part.
    """
    if not isinstance(role, str) or role not in ROLE_PROVIDERS:
        raise TrackingPolicyError(
            "invalid_role", msg("updates.message.choose_version_or_status_tracking")
        )
    if not isinstance(value, Mapping):
        raise TrackingPolicyError(
            "invalid_policy", msg("updates.message.tracking_choice_not_valid")
        )
    raw = cast(Mapping[object, object], value)
    mode = raw.get("mode")
    if not isinstance(mode, str) or mode not in TRACKING_MODES:
        raise TrackingPolicyError(
            "invalid_policy", msg("updates.message.tracking_mode_not_valid")
        )
    if mode == "automatic":
        return role, AUTOMATIC
    items = raw.get("sources")
    if not isinstance(items, list) or not items:
        raise TrackingPolicyError(
            "invalid_policy", msg("common.message.choose_at_least_one_source")
        )
    allowed = ROLE_PROVIDERS[role]
    sources: list[str] = []
    for item in cast(list[object], items):
        if not isinstance(item, str) or item not in allowed:
            raise TrackingPolicyError(
                "incapable_provider",
                msg("updates.message.chosen_source_cannot_give_information"),
            )
        if item in sources:
            raise TrackingPolicyError(
                "duplicate_provider",
                msg("updates.message.each_source_can_chosen_only_once"),
            )
        sources.append(item)
    return role, RolePolicy(mode, tuple(sources))


def effective_role_policy(
    role: str,
    game_policy: Mapping[str, RolePolicy],
    global_policy: Mapping[str, RolePolicy],
) -> tuple[RolePolicy, str]:
    """The policy one game uses for `role`, and where it comes from.

    `game` when the game sets the role, `global` when the global policy does,
    else `default` (automatic).
    """
    if role in game_policy:
        return game_policy[role], "game"
    if role in global_policy and not global_policy[role].automatic:
        return global_policy[role], "global"
    return AUTOMATIC, "default"
