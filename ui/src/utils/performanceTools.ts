// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type { LaunchMode } from "./launchMode";

export type PerformanceTool = "gamemode" | "mangohud" | "gamescope";

const TOOL_NAMES: Record<PerformanceTool, string> = { gamemode: "GameMode", mangohud: "MangoHud", gamescope: "Gamescope" };

export function performanceToolName(tool: PerformanceTool): string {
  return TOOL_NAMES[tool];
}

export function performanceToolState(tool: PerformanceTool, installed: boolean, sandboxEnabled: boolean, launchMode?: LaunchMode): { disabled: boolean; note: string } {
  if (!installed) return { disabled: true, note: t("game.performance.is_not_installed", { tool: TOOL_NAMES[tool] }) };
  if (tool === "gamemode" && sandboxEnabled) return { disabled: true, note: t("game.performance.gamemode_does_not_work") };
  // Not greyed out: launch targets in other modes still use the setting.
  if (tool === "mangohud" && launchMode === "rpgmaker_linux") return { disabled: false, note: t("game.performance.mangohud_is_not_used") };
  return { disabled: false, note: "" };
}
