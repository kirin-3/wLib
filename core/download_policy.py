# SPDX-License-Identifier: GPL-3.0-or-later
"""Download source preferences (configure-game-download-sources).

Which site the build picker and Download selected use first, separately from
field orders and version tracking. Two sparse values of the same shape:

- `download_policy` (general setting, exported and synced): a JSON object
  `{"order": [site, ...], "prefer_purchases": bool}`. A missing or empty
  `order` keeps the automatic choice (the newest version's site). Blank means
  never set; `{}` is an explicit reset, so an older file that lacks the key
  never resets the policy.
- `games.download_policy`: the same shape for one game. A key that is not in
  the object inherits the global value; `"order": []` keeps the game
  automatic under a global order. Blank means never written; `{}` is an
  explicit clear.

Sites are the providers with `Capability.BUILDS` (a test keeps them equal).
Sites left out of an order follow it in the automatic order. Unknown ids are
dropped on read and import: a newer wLib may know more.

The policy is intent only. DLsite sign-in, the purchase cache and file links
stay on the device: a backup or sync file carries the policy without any of
them. Pure value handling: `core.database` and `core.library_backup` import
this module.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import NamedTuple, cast

from core.messages import msg

DOWNLOAD_POLICY_SETTING = "download_policy"
DOWNLOAD_POLICY_COLUMN = "download_policy"
# The build sites in their switch order (`core.sources.registry`).
DOWNLOAD_SITES: tuple[str, ...] = ("f95", "lc", "dlsite", "ryuugames")


class DownloadPolicy(NamedTuple):
    """A stored policy; None means the key is not set (inherit or automatic)."""

    order: tuple[str, ...] | None = None
    prefer_purchases: bool | None = None

    @property
    def empty(self) -> bool:
        return self.order is None and self.prefer_purchases is None


class EffectiveDownloadPolicy(NamedTuple):
    """The policy one game uses, and where each part comes from.

    `order_from` and `purchases_from` are `game`, `global` or `default`.
    An empty order is automatic.
    """

    order: tuple[str, ...] = ()
    order_from: str = "default"
    prefer_purchases: bool = False
    purchases_from: str = "default"

    @property
    def automatic(self) -> bool:
        return not self.order and not self.prefer_purchases


class DownloadPolicyError(ValueError):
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


def download_policy_written(value: object) -> bool:
    """Whether a stored policy value was ever written (`{}` included)."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, Mapping)


def _order(value: object) -> tuple[str, ...] | None:
    """Known sites in order, no repeats; None when the list is unusable.

    An empty list is an explicit automatic order. A list with items but no
    known site (only a newer wLib's sites) is unusable, so it never replaces
    a working order.
    """
    if not isinstance(value, list):
        return None
    items = cast(list[object], value)
    sites: list[str] = []
    for item in items:
        if isinstance(item, str):
            site = item.strip().lower()
            if site in DOWNLOAD_SITES and site not in sites:
                sites.append(site)
    if items and not sites:
        return None
    return tuple(sites)


def normalize_download_policy(value: object) -> DownloadPolicy:
    """The stored form of a stored or imported value; unusable keys are left out."""
    decoded = _decode(value)
    if not isinstance(decoded, Mapping):
        return DownloadPolicy()
    raw = cast(Mapping[object, object], decoded)
    prefer = raw.get("prefer_purchases")
    return DownloadPolicy(
        _order(raw.get("order")),
        prefer if isinstance(prefer, bool) else None,
    )


def download_policy_payload(policy: DownloadPolicy) -> dict[str, object]:
    """The JSON object form (exports, the bridge, the stored text)."""
    payload: dict[str, object] = {}
    if policy.order is not None:
        payload["order"] = list(policy.order)
    if policy.prefer_purchases is not None:
        payload["prefer_purchases"] = policy.prefer_purchases
    return payload


def encode_download_policy(policy: DownloadPolicy) -> str:
    """The stored form; `{}` (an explicit reset or clear) when nothing is set."""
    return json.dumps(download_policy_payload(policy), separators=(",", ":"))


def encode_global_download_policy(policy: DownloadPolicy) -> str:
    """The stored global form: an empty order and False are the same as unset."""
    return encode_download_policy(
        DownloadPolicy(
            policy.order or None,
            True if policy.prefer_purchases else None,
        )
    )


def validate_download_policy(value: object) -> DownloadPolicy:
    """Check a submitted policy; raises `DownloadPolicyError`.

    Nothing is dropped silently: an unknown site, a repeat or a wrong type is
    an error, so a bad policy never replaces the stored one in part. A key
    that is not in the object stays unset.
    """
    if not isinstance(value, Mapping):
        raise DownloadPolicyError(
            "invalid_policy", msg("downloads.message.download_choice_not_valid")
        )
    raw = cast(Mapping[object, object], value)
    unknown = [key for key in raw if key not in ("order", "prefer_purchases")]
    if unknown:
        raise DownloadPolicyError(
            "invalid_policy", msg("downloads.message.download_choice_not_valid")
        )
    order: tuple[str, ...] | None = None
    if "order" in raw:
        items = raw.get("order")
        if not isinstance(items, list):
            raise DownloadPolicyError(
                "invalid_policy", msg("downloads.message.download_order_not_valid")
            )
        sites: list[str] = []
        for item in cast(list[object], items):
            if not isinstance(item, str) or item not in DOWNLOAD_SITES:
                raise DownloadPolicyError(
                    "unknown_site",
                    msg("downloads.message.chosen_site_does_not_offer_downloads"),
                )
            if item in sites:
                raise DownloadPolicyError(
                    "duplicate_site",
                    msg("downloads.message.each_site_can_chosen_only_once"),
                )
            sites.append(item)
        order = tuple(sites)
    prefer: bool | None = None
    if "prefer_purchases" in raw:
        flag = raw.get("prefer_purchases")
        if not isinstance(flag, bool):
            raise DownloadPolicyError(
                "invalid_policy", msg("downloads.message.purchase_choice_not_valid")
            )
        prefer = flag
    return DownloadPolicy(order, prefer)


def effective_download_policy(
    game_policy: DownloadPolicy, global_policy: DownloadPolicy
) -> EffectiveDownloadPolicy:
    """The game's own keys over the global ones over automatic."""
    if game_policy.order is not None:
        order, order_from = game_policy.order, "game"
    elif global_policy.order:
        order, order_from = global_policy.order, "global"
    else:
        order, order_from = (), "default"
    if game_policy.prefer_purchases is not None:
        prefer, prefer_from = game_policy.prefer_purchases, "game"
    elif global_policy.prefer_purchases:
        prefer, prefer_from = True, "global"
    else:
        prefer, prefer_from = False, "default"
    return EffectiveDownloadPolicy(order, order_from, prefer, prefer_from)
