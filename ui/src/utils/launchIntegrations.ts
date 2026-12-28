// SPDX-License-Identifier: GPL-3.0-or-later
// Launch tab > Integrations holds Steam, Custom tools and Launch commands. It
// is collapsed, so its summary line says what is set for this game.
import { t, tCountPlain } from "../i18n/index.ts";

export interface IntegrationsSummaryInput {
  /** True when the game is marked for Steam. Null when the Steam row does not show. */
  steamShown: boolean | null;
  /** Custom tools shown for this game. Null when the tools do not show or still load. */
  toolsShown: number | null;
  beforeLaunch: string;
  afterExit: string;
  /** Commands from a backup that wait for Allow or Clear. */
  commandsUnderReview: boolean;
}

export function integrationsSummary(input: IntegrationsSummaryInput): string {
  const parts: string[] = [];
  const before = !!input.beforeLaunch.trim();
  const after = !!input.afterExit.trim();
  if (input.commandsUnderReview && (before || after)) parts.push(t("game.integrations.commands_wait_for_review"));
  if (input.steamShown) parts.push(t("game.integrations.shown_in_steam"));
  if (input.toolsShown) parts.push(tCountPlain("game.integrations.custom_tools", input.toolsShown));
  if (!input.commandsUnderReview) {
    if (before && after) parts.push(t("game.integrations.before_launch_and_after_exit"));
    else if (before) parts.push(t("game.integrations.before_launch_command"));
    else if (after) parts.push(t("game.integrations.after_exit_command"));
  }
  return parts.length ? parts.join(" · ") : t("game.integrations.nothing_set");
}
