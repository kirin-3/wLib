// SPDX-License-Identifier: GPL-3.0-or-later
// Launch tab > Integrations holds Steam, Custom tools and Launch commands. It
// is collapsed, so its summary line says what is set for this game.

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
  if (input.commandsUnderReview && (before || after)) parts.push("Commands wait for review");
  if (input.steamShown) parts.push("Shown in Steam");
  if (input.toolsShown) parts.push(input.toolsShown === 1 ? "1 custom tool" : `${input.toolsShown} custom tools`);
  if (!input.commandsUnderReview) {
    if (before && after) parts.push("Before launch and after exit commands");
    else if (before) parts.push("Before launch command");
    else if (after) parts.push("After exit command");
  }
  return parts.length ? parts.join(" · ") : "Nothing set";
}
