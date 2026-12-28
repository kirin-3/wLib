// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type { DownloadReview, DownloadSite, DownloadSiteOption, GameRecord, UpdateBuild, UpdateMirror } from "../services/api";
import { isInstalled } from "./libraryGames.ts";

export const selectableBuild = (build: UpdateBuild, uninstalled: boolean): boolean =>
  !uninstalled || build.kind !== "patch";

export function pickerTargetVersion(game: Pick<GameRecord, "latest_version" | "version" | "exe_path">): string {
  return game.latest_version?.trim() || (!isInstalled(game) ? game.version?.trim() || "" : "");
}

/** A site the picker asked for that the game no longer offers (for example LC after the thread is turned off in Sources). */
export const siteUnavailable = (requested: DownloadSite | "", sites: DownloadSiteOption[] | undefined): boolean =>
  !!requested && !!sites?.length && !sites.some(option => option.site === requested);

export type HostPlatform = "linux" | "windows";
/** Whether wLib downloads this mirror itself: the backend's `in_app` alone. */
export const inAppMirror = (mirror: UpdateMirror): boolean => mirror.in_app === true;
// Preselection prefers these hosts in this order; other in-app hosts come after.
const PREFERRED_HOSTS = ["pixeldrain", "mega", "buzzheavier"];
const hostRank = (mirror: UpdateMirror): number => {
  const index = PREFERRED_HOSTS.indexOf(mirror.host.toLowerCase());
  return index < 0 ? PREFERRED_HOSTS.length : index;
};
/** The picker's site switch label for a download site. */
export const DOWNLOAD_SITE_NAMES: Record<DownloadSite, string> = {
  f95: "F95Zone",
  lc: "LewdCorner",
  dlsite: "DLsite",
  ryuugames: "Ryuugames",
};
export const suitable = (build: UpdateBuild, host: HostPlatform): boolean =>
  (host === "linux" ? ["linux", "windows/linux", "windows", "all", "unknown"] : ["windows", "windows/linux", "all", "unknown"]).includes(build.platform);
export function platformLabel(value: string): string {
  if (value === "unknown") return t("downloads.picker.any_platform");
  if (value === "all") return t("downloads.picker.all_platforms");
  if (value === "ios") return "iOS";
  return value.split("/").map(part => part.charAt(0).toUpperCase() + part.slice(1)).join(" / ");
}
export const visibleArchivePassword = (password: string | null | undefined): string =>
  (password ?? "").trim();
/** The picker's groups: see `orderBuilds()`. */
export interface OrderedBuilds {
  /** Full, compressed and patch builds for this computer; the preselection comes from here. */
  suitable: UpdateBuild[];
  /** Full, compressed and patch builds for other platforms ("Other platforms"). */
  other: UpdateBuild[];
  /** Editions, other episodes and every build of an older part, any platform ("Other builds and episodes"). */
  variants: UpdateBuild[];
  /** Older versions, any platform. */
  old: UpdateBuild[];
  /** Extras, for an installed game in game mode only ("Additional files"). */
  extras: UpdateBuild[];
}
export interface OrderOptions {
  mode?: PickerMode | undefined;
  /** The game is installed (not wishlisted), so it can take mods. */
  installed?: boolean | undefined;
}
const VARIANT_KINDS = ["edition", "episode"];
/** A build of another part than the one with the thread's current release. */
export const isOtherPart = (build: UpdateBuild): boolean => !!build.part && !build.part_current;
const isVariant = (build: UpdateBuild): boolean => VARIANT_KINDS.includes(build.kind) || isOtherPart(build);
// Inside a platform: the full build, then the compressed one, then patches.
const KIND_ORDER = ["full", "compressed", "patch"];
const kindRank = (build: UpdateBuild): number => {
  const index = KIND_ORDER.indexOf(build.kind);
  return index < 0 ? KIND_ORDER.length : index;
};
/**
 * Groups the thread's builds for the picker. Old builds are kept apart whatever
 * their platform. In game mode, editions, episodes and older parts get their own group and
 * extras show only for an installed game; mod mode lists every current build
 * by platform, as `pickerBuilds()` already chose them.
 */
export function orderBuilds(builds: UpdateBuild[], host: HostPlatform, options: OrderOptions = {}): OrderedBuilds {
  const order = host === "linux" ? ["linux", "windows/linux", "windows", "all", "unknown"] : ["windows", "windows/linux", "all", "unknown"];
  const game = (options.mode ?? "game") === "game";
  const current = builds.filter(build => build.kind !== "old"
    && (!game || (!isVariant(build) && build.kind !== "extra")));
  const byKind = (list: UpdateBuild[]) => list.slice().sort((a, b) => kindRank(a) - kindRank(b));
  return {
    suitable: byKind(current.filter(build => suitable(build, host))).sort((a,b) => order.indexOf(a.platform) - order.indexOf(b.platform)),
    other: byKind(current.filter(build => !suitable(build, host))),
    variants: game ? builds.filter(isVariant) : [],
    old: builds.filter(build => build.kind === "old"),
    extras: game && options.installed ? builds.filter(build => build.kind === "extra") : [],
  };
}
const firstInAppMirror = (build: UpdateBuild): UpdateMirror | undefined =>
  build.mirrors.filter(inAppMirror).sort((a,b) => hostRank(a) - hostRank(b))[0];
/** A suitable full build with an in-app mirror; else a suitable compressed one. Never an edition, episode, older part, extra, old build or patch. */
export function preselect(builds: UpdateBuild[], host: HostPlatform): { build: UpdateBuild; mirror: UpdateMirror } | null {
  const ordered = orderBuilds(builds, host).suitable;
  for (const kind of ["full", "compressed"]) {
    for (const build of ordered) {
      if (build.kind !== kind) continue;
      const mirror = firstInAppMirror(build);
      if (mirror) return {build, mirror};
    }
  }
  return null;
}
// Download selected: what happens to one game, given the picker's preselection rule.
export type BulkDownloadDecision =
  | { kind: "start"; build: UpdateBuild; mirror: UpdateMirror }
  | { kind: "needs-choice"; reason: string };
export function bulkDownloadDecision(
  links: { success?: boolean; error?: string; builds?: UpdateBuild[]; review?: DownloadReview | null | undefined },
  host: HostPlatform,
): BulkDownloadDecision {
  if (!links.success) return { kind: "needs-choice", reason: t("downloads.bulk.links_not_loaded", { reason: links.error || t("downloads.bulk.unknown_error") }) };
  // The same ranking as the picker chose this site; a build that is not a
  // verified match of the tracked version waits for the user's choice.
  if (links.review) return { kind: "needs-choice", reason: t("downloads.bulk.needs_review", { reason: links.review.message }) };
  const builds = links.builds || [];
  const choice = preselect(builds, host);
  if (choice) return { kind: "start", ...choice };
  const ordered = orderBuilds(builds, host);
  const usable = ordered.suitable;
  if (!builds.length) return { kind: "needs-choice", reason: t("downloads.picker.no_builds_were_found") };
  if (!usable.length && ordered.old.some(build => suitable(build, host))) return { kind: "needs-choice", reason: t("downloads.picker.only_older_versions_were_found") };
  if (!usable.length) return { kind: "needs-choice", reason: t("downloads.picker.no_build_for_this_platform") };
  if (!usable.some(build => build.kind !== "patch")) return { kind: "needs-choice", reason: t("downloads.picker.only_patch_builds_were_found") };
  return { kind: "needs-choice", reason: t("downloads.picker.no_full_build") };
}
const LC_DOWNLOAD_SWITCH_HINT = t("downloads.picker.turn_on_lewdcorner_downloads");
const buzzheavierSwitchMessage = (error: string): string => t("downloads.error.buzzheavier_switch", { error });

/** python-text: recognizes the backend's English errors (core/downloads/), for all sites and for LewdCorner. */
export function lcDownloadFailureMessage(error: string, site?: DownloadSite): string | undefined {
  const lower = error.toLowerCase();
  if (lower.includes("lewdcorner check") || (site === "lc" && lower.includes("timed out"))) return t("downloads.picker.finish_the_lewdcorner_check");
  if (lower.includes("lc_login_required") || lower.includes("sign in to lewdcorner")) return t("downloads.picker.sign_in_to_lewdcorner");
  if (lower.includes("lewdcorner downloads")) return LC_DOWNLOAD_SWITCH_HINT;
  if (lower.includes("lc_plus_required") || lower.includes("lc plus thread")) return t("downloads.picker.this_is_an_lc_plus");
  if (lower.includes("lewdcorner switch")) return error;
}

export function downloadFailureMessage(error: string, site?: DownloadSite): string {
  const lcMessage = lcDownloadFailureMessage(error, site);
  if (lcMessage) return lcMessage;
  const lower = error.toLowerCase();
  // Local only: the user cancelled the one-time prompt, or turned a site off. No hint about mirrors.
  if (lower.includes("local only") || lower.includes("turned off in settings")) return error;
  // Most specific first: several messages also mention the browser or extension.
  if (lower.includes("disk space")) return t("downloads.error.disk_space", { error });
  if (lower.includes("could not save the download")) return t("downloads.error.not_saved", { error });
  if (lower.includes("quota")) return t("downloads.error.quota", { error });
  if (lower.includes("permission") || lower.includes("buzzheavier downloads")) return buzzheavierSwitchMessage(error);
  if (lower.includes("sign in") || lower.includes("login")) return t("downloads.error.f95_sign_in", { error });
  if (lower.includes("challenge") || lower.includes("timed out")) return `${error}.`;
  if (lower.includes("unsupported") || lower.includes("open in browser") || lower.includes("split archive")) return t("downloads.error.open_in_browser", { error });
  if (lower.includes("extension") || lower.includes("open a browser")) return t("downloads.error.extension", { error });
  return t("downloads.error.other", { error });
}

export function needsExtensionSwitch(error: string, code?: string, site?: DownloadSite): boolean {
  if (code === "permission") return true;
  const message = downloadFailureMessage(error, site);
  return message === LC_DOWNLOAD_SWITCH_HINT || message === buzzheavierSwitchMessage(error);
}

/** What the build picker does once a download start answers. */
export interface PickerStartEffects {
  /** True while the picker that started the download is still open (not closed, not reopened). */
  stillOpen(): boolean;
  refresh(): void;
  close(): void;
  notify(): void;
  showError(message: string): void;
}

/**
 * Settles a picker's download start. A queued download always refreshes the queue
 * and says so; closing the picker or showing a refusal applies only to the picker
 * that started it, so a late answer never closes or marks another game's picker.
 */
export async function settlePickerStart(
  request: Promise<{ success?: boolean | undefined; error?: string | undefined }>,
  effects: PickerStartEffects,
): Promise<void> {
  try {
    const response = await request;
    // On a refusal the picker stays open and shows why.
    if (!response.success) throw new Error(response.error || t("downloads.picker.could_not_start_download"));
    effects.refresh();
    if (effects.stillOpen()) effects.close();
    effects.notify();
  } catch (e) {
    if (effects.stillOpen()) effects.showError(String(e instanceof Error ? e.message : e));
  }
}

/** The labelled version line under the picker title: "Installed 1.0 → 2.0", or "Version 2.0" for a first download. */
export interface PickerVersionLine {
  label: string;
  /** The installed version; empty when the line names one version only. */
  from: string;
  to: string;
}

/**
 * What the picker header says about versions. `threadVersion` is the version
 * the loaded thread gives (empty before the links load); without it the line
 * uses the version the picker searches for.
 */
export function pickerVersionLine(
  game: Pick<GameRecord, "latest_version" | "version" | "exe_path">,
  threadVersion: string,
): PickerVersionLine | null {
  const target = threadVersion.trim() || pickerTargetVersion(game);
  const installed = !isInstalled(game) ? "" : game.version?.trim() || "";
  if (!installed) return target ? { label: t("downloads.picker.version"), from: "", to: target } : null;
  if (!target || target === installed) return { label: t("downloads.picker.installed"), from: "", to: installed };
  return { label: t("downloads.picker.installed"), from: installed, to: target };
}

/**
 * The picker's title. An installed game gets "Download update" only when its
 * version line shows a newer version; otherwise it is a reinstall.
 */
export function pickerTitle(mode: PickerMode, uninstalled: boolean, line: PickerVersionLine | null): string {
  if (mode === "mod") return t("downloads.picker.get_mod_from_thread");
  if (uninstalled) return t("downloads.picker.download_game");
  return line?.from ? t("downloads.picker.download_update") : t("downloads.picker.download_again");
}

/** Whether wLib downloads this mirror of the build itself. */
export const downloadsInApp = (mirror: UpdateMirror, build: UpdateBuild, host: HostPlatform): boolean =>
  !mirror.split && suitable(build, host) && inAppMirror(mirror);

/** The line under a mirror's name: whether wLib can download it or only the browser can. */
export function mirrorSubtitle(mirror: UpdateMirror, build: UpdateBuild, host: HostPlatform): string {
  if (mirror.split) return t("downloads.picker.mirror.part", { part: mirror.part });
  return downloadsInApp(mirror, build, host) ? t("downloads.picker.in_app_download") : t("downloads.picker.browser_only");
}

/** "Get mod from thread": which builds the picker lists. */
export type PickerMode = "game" | "mod";

// A section heading of extras: "Extras", "Bonus", "Mods", "Translations".
const EXTRAS_SECTION = /\b(?:extras?|bonus(?:es)?|mods?|translations?)\b/i;

/** Whether the picker in mod mode lists a build: extras, patches, and builds under an extras heading. */
export const isModBuild = (build: Pick<UpdateBuild, "kind" | "section">): boolean =>
  build.kind !== "old" && (build.kind === "extra" || build.kind === "patch" || EXTRAS_SECTION.test(build.section));

/** The builds the picker lists in `mode`. */
export const pickerBuilds = (builds: UpdateBuild[], mode: PickerMode): UpdateBuild[] =>
  mode === "mod" ? builds.filter(isModBuild) : builds;
