// SPDX-License-Identifier: GPL-3.0-or-later
// The site switches of Settings → Sources and the setup's Information sources step
// (`sources_off`, design D11).
import { PROVIDER_ORDER } from "./gameSources.ts";

export interface SiteSwitch {
  id: string;
  label: string;
  help: string;
}

const SITE_HELP: Record<string, string> = {
  f95: "Game threads, versions, On Hold and Abandoned, ratings and tags.",
  lc: "LewdCorner threads, versions and downloads.",
  dlsite: "Titles, circles, covers and tags of DLsite works.",
  vndb: "Titles, covers, tags and Completed or Cancelled status of visual novels.",
  ryuugames: "Versions of games without an F95 or LC thread.",
  steam: "Titles, covers, descriptions and ratings of Steam games.",
  itch: "Titles, covers and tags of itch.io games.",
  animesharing: "Anime-Sharing release threads of Japanese adult games, opened in your browser.",
};

/** One switch per provider, in provider order. */
export const siteSwitches = (
  providers: readonly { id: string; display_name: string }[],
): SiteSwitch[] =>
  [...providers]
    .filter((provider) => provider.id in SITE_HELP)
    .sort((left, right) => PROVIDER_ORDER.indexOf(left.id as never) - PROVIDER_ORDER.indexOf(right.id as never))
    .map((provider) => ({ id: provider.id, label: provider.display_name, help: SITE_HELP[provider.id] ?? "" }));

/** The `sources_off` list after one switch changes, in provider order. */
export const withSiteOn = (off: readonly string[], site: string, on: boolean): string[] => {
  const next = new Set(off);
  if (on) next.delete(site);
  else next.add(site);
  return PROVIDER_ORDER.filter((id) => next.has(id));
};

/** Names of the turned-off sites for a summary ("DLsite and VNDB"), or "". */
export const sitesOffSummary = (
  off: readonly string[],
  providers: readonly { id: string; display_name: string }[],
): string => {
  const names = siteSwitches(providers).filter((item) => off.includes(item.id)).map((item) => item.label);
  return names.length ? new Intl.ListFormat("en", { type: "conjunction" }).format(names) : "";
};

export const F95_OFF_CONFIRM = {
  title: "Turn off F95Zone",
  message:
    "wLib stops checking F95Zone threads for updates and stops using their values. Games with a LewdCorner thread use it instead. Thread links stay on your games.",
  confirmLabel: "Turn off",
  danger: true,
} as const;
