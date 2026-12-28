// SPDX-License-Identifier: GPL-3.0-or-later
// The site switches of Settings → Sources and the setup's Information sources step
// (`sources_off`, design D11).
import { formatList, t } from "../i18n/index.ts";
import { PROVIDER_ORDER } from "./gameSources.ts";

export interface SiteSwitch {
  id: string;
  label: string;
  help: string;
}

const SITE_HELP: Record<string, string> = {
  f95: t("settings.sources.game_threads_versions_on_hold"),
  lc: t("settings.sources.lewd_corner_threads_versions"),
  dlsite: t("settings.sources.titles_circles_covers_and_tags"),
  vndb: t("settings.sources.titles_covers_tags_and_completed"),
  ryuugames: t("settings.sources.versions_of_games_without"),
  steam: t("settings.sources.titles_covers_descriptions_and_ratings"),
  itch: t("settings.sources.titles_covers_and_tags"),
  animesharing: t("settings.sources.anime_sharing_release_threads"),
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
  return names.length ? formatList(names, "conjunction", "en") : "";
};

export const F95_OFF_CONFIRM = {
  title: t("settings.sources.turn_off_f95_zone"),
  message:
    t("settings.sources.wlib_stops_checking_f95_zone"),
  confirmLabel: t("settings.sources.turn_off"),
  danger: true,
} as const;
