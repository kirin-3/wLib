// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";

export type GameOwnership = "owned" | "wishlist" | "unknown";
export type StoredGameOwnership = "" | GameOwnership;

export const OWNERSHIP_VALUES: readonly GameOwnership[] = [
  "owned",
  "wishlist",
  "unknown",
] as const;

export const OWNERSHIP_LABELS: Record<GameOwnership, string> = {
  owned: t("common.ownership.owned"),
  wishlist: t("common.ownership.wishlist"),
  unknown: t("common.ownership.unknown"),
};

export const parseOwnership = (value: unknown): StoredGameOwnership => {
  if (typeof value !== "string") return "";
  const cleaned = value.trim().toLowerCase();
  if (cleaned === "owned" || cleaned === "wishlist" || cleaned === "unknown") {
    return cleaned;
  }
  return "";
};

export const isInstalledPath = (exePath: unknown): boolean =>
  typeof exePath === "string" && exePath.trim().length > 0;

export const isInstalled = (game: { exe_path?: unknown }): boolean =>
  isInstalledPath(game.exe_path);

export const resolveOwnership = (
  ownership: unknown,
  exePath: unknown,
): GameOwnership => {
  const parsed = parseOwnership(ownership);
  if (parsed) return parsed;
  return isInstalledPath(exePath) ? "owned" : "wishlist";
};

export const gameOwnership = (game: {
  ownership?: unknown;
  exe_path?: unknown;
}): GameOwnership => resolveOwnership(game.ownership, game.exe_path);

export const isWishlisted = (game: {
  ownership?: unknown;
  exe_path?: unknown;
}): boolean => gameOwnership(game) === "wishlist";

export const isOwned = (game: {
  ownership?: unknown;
  exe_path?: unknown;
}): boolean => gameOwnership(game) === "owned";

export const isOwnershipUnknown = (game: {
  ownership?: unknown;
  exe_path?: unknown;
}): boolean => gameOwnership(game) === "unknown";
