// SPDX-License-Identifier: GPL-3.0-or-later
import { formatFixed, t, tCountPlain } from "../i18n/index.ts";
import type { RpdlSearchResponse, RpdlTorrent, UpdateDownloadJob } from "../services/api";

/** Torrent jobs that still count as "a download is running" for a game. */
export const TORRENT_RUNNING_STAGES = ["fetching", "downloading", "paused"];

export const isTorrentJob = (job: UpdateDownloadJob): boolean => job.kind === "torrent";

const UNITS = ["b", "kib", "mib", "gib", "tib"] as const;

export function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return t("common.size.b", { number: formatFixed(0) });
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return t(`common.size.${UNITS[unit]!}`, { number: unit === 0 ? formatFixed(Math.round(value)) : formatFixed(value, value >= 100 ? 0 : 1) });
}

export const formatSpeed = (bytesPerSecond: number): string => t("common.speed", { size: formatSize(bytesPerSecond) });

export function formatEta(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return "";
  if (seconds < 60) return t("downloads.torrent.under_a_minute");
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return t("stats.time.minutes", { minutes });
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? t("stats.time.hours_minutes", { hours, minutes: rest }) : t("stats.time.hours", { hours });
}

/** YYYY-MM-DD from a Unix time; empty when unknown. */
export function formatUploadDate(unix: number): string {
  if (!unix || unix <= 0) return "";
  return new Date(unix * 1000).toISOString().slice(0, 10);
}

export function torrentPercent(job: UpdateDownloadJob): number | null {
  if (!job.total) return null;
  return Math.min(100, Math.max(0, Math.floor((job.bytes / job.total) * 100)));
}

/** What a torrent job is doing, in one line. */
export function torrentStatusLine(job: UpdateDownloadJob): string {
  if (job.stage === "failed") return job.error || t("downloads.torrent.torrent_download_failed");
  if (job.stage === "fetching") return t("downloads.torrent.fetching_the_torrent");
  if (job.stage === "paused") return job.error || t("downloads.torrent.paused");
  if (job.hint) return job.hint;
  const percent = torrentPercent(job);
  return percent === null ? t("downloads.torrent.downloading") : t("downloads.state.downloading_percent", { percent });
}

/** Speeds, peers and time left, for a downloading torrent. */
export function torrentDetails(job: UpdateDownloadJob): string {
  if (job.stage !== "downloading") return "";
  const parts = [`↓ ${formatSpeed(job.speed)}`, `↑ ${formatSpeed(job.upload_speed ?? 0)}`];
  const peers = job.peers ?? 0;
  parts.push(tCountPlain("downloads.progress.peers", peers));
  const eta = formatEta(job.eta);
  if (eta) parts.push(t("downloads.progress.left", { time: eta }));
  return parts.join(" · ");
}

export const isSeeding = (job: UpdateDownloadJob): boolean =>
  isTorrentJob(job) && job.stage === "done" && job.seed_state === "seeding" && job.seed_suspended !== true;

export const needsSeedAnswer = (job: UpdateDownloadJob): boolean =>
  isTorrentJob(job) &&
  job.stage === "done" &&
  job.seed_state === "awaiting_answer" &&
  job.seed_prompt_suppressed !== true;

/** "Seeding · ratio 0.4 of 1.0 · ↑ 120 KiB/s" for the Updates view. */
export function seedingLabel(job: UpdateDownloadJob): string {
  const values = { ratio: formatFixed(job.ratio ?? 0, 1), speed: formatSpeed(job.upload_speed ?? 0) };
  return job.ratio_target
    ? t("downloads.seeding.label_target", { ...values, target: formatFixed(job.ratio_target, 1) })
    : t("downloads.seeding.label", values);
}

export interface SeedPromptText {
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel: string;
  checkboxLabel: string;
}

/** The seeding question; a game folder costs a second copy until seeding ends. */
export function seedPromptText(job: UpdateDownloadJob): SeedPromptText {
  const title = job.title || t("downloads.seeding.this_game");
  const question = job.ratio_target
    ? t("downloads.seeding.question.message_target", { title, target: formatFixed(job.ratio_target, 1) })
    : t("downloads.seeding.question.message", { title });
  const folderNote = job.payload_kind === "folder"
    ? t("downloads.seeding.question.folder_note", { size: formatSize(job.total ?? 0) })
    : "";
  return {
    title: t("downloads.torrent.seed_prompt_text.title"),
    message: folderNote ? `${question}\n\n${folderNote}` : question,
    confirmLabel: t("downloads.torrent.seed_prompt_text.confirm_button"),
    cancelLabel: t("downloads.torrent.seed_prompt_text.cancel_button"),
    checkboxLabel: t("downloads.torrent.dont_ask_again"),
  };
}

/** What the install dialog should open with for a finished torrent. */
export function torrentInstallSource(job: UpdateDownloadJob): { archivePath: string; sourceKind: "archive" | "folder" } | null {
  if (job.archive_path) return { archivePath: job.archive_path, sourceKind: "archive" };
  if (job.folder_path) return { archivePath: job.folder_path, sourceKind: "folder" };
  return null;
}

/** Marks for one RPDL result row. */
export function rpdlMarks(torrent: RpdlTorrent): Array<{ text: string; tone: "warn" | "good" }> {
  const marks: Array<{ text: string; tone: "warn" | "good" }> = [];
  if (torrent.version_match === true) marks.push({ text: t("downloads.torrent.matches_version"), tone: "good" });
  if (torrent.version_match === false) marks.push({ text: t("downloads.torrent.different_version"), tone: "warn" });
  if (torrent.no_seeders) marks.push({ text: t("downloads.torrent.no_seeders"), tone: "warn" });
  return marks;
}

/** Whether a clear RPDL match replaces the file-host preselection (needs a signed-in account). */
export function rpdlPreselected(response: RpdlSearchResponse | null): RpdlTorrent | null {
  if (!response?.success || !response.signed_in || response.preselected_id == null) return null;
  return response.results?.find((torrent) => torrent.id === response.preselected_id) ?? null;
}

/** The settings row where the user signs in to RPDL. */
export const RPDL_SETTINGS_ROUTE = "/settings#file-hosts-rpdl";

/** True when the user can pick an RPDL torrent: the search worked and the account is signed in. */
export function rpdlCanChoose(response: RpdlSearchResponse | null): boolean {
  return !!response?.success && !!response.signed_in && !!response.results?.length;
}

/** True when a picked torrent is still a usable choice after a new RPDL answer. */
export function keepTorrentChoice(response: RpdlSearchResponse | null, torrentId: number): boolean {
  return rpdlCanChoose(response) && !!response?.results?.some((torrent) => torrent.id === torrentId);
}

/** The note above the RPDL list. */
export function rpdlNote(response: RpdlSearchResponse | null): string {
  if (!response?.success || !response.results?.length) return "";
  if (!response.signed_in) return t("downloads.torrent.sign_in_to_rpdl");
  if (response.needs_choice) return t("downloads.torrent.several_torrents_match_closely_choose");
  return "";
}

export type RpdlPrimaryAction = "download" | "send";

/** "send" hands the torrent to the external client's watch folder; "download" uses the built-in client. */
export function rpdlPrimaryAction(watchFolder: string | null | undefined): RpdlPrimaryAction {
  return (watchFolder ?? "").trim() ? "send" : "download";
}

export const rpdlPrimaryLabel = (action: RpdlPrimaryAction): string => action === "send" ? t("downloads.torrent.send_to_client") : t("downloads.torrent.download");

/** The callout text after Send to client wrote the `.torrent` file. */
export function torrentSentMessage(folder: string): string {
  return folder.trim()
    ? t("downloads.rpdl.sent_to_folder", { folder: folder.trim() })
    : t("downloads.rpdl.sent");
}

/** What the picker knows when it decides whether the RPDL section starts open. */
export interface RpdlOpenState {
  response: RpdlSearchResponse | null;
  /** A torrent is the current choice. */
  torrentChosen: boolean;
  /** The thread links finished loading (with builds or with an error). */
  linksSettled: boolean;
  /** The thread has an in-app mirror for a suitable full build (`preselect` found one). */
  inAppBuild: boolean;
  wishlisted: boolean;
}

/**
 * True when RPDL is the best source, so its section opens by itself: a torrent
 * is chosen, the thread has no in-app download for this computer (also when
 * signed out: the sign-in note is then the way forward), or a wishlisted game
 * (a full download) has a torrent that matches the version and the user is
 * signed in.
 */
export function rpdlOpenByDefault(state: RpdlOpenState): boolean {
  if (state.torrentChosen) return true;
  const results = state.response?.success ? state.response.results ?? [] : [];
  if (!results.length) return false;
  // Signed out, a wishlisted game's matching torrent waits behind "Sign in needed" when a mirror works.
  if (state.wishlisted && state.response?.signed_in && results.some((torrent) => torrent.version_match === true)) return true;
  return state.linksSettled && !state.inAppBuild;
}

export interface RpdlSummary {
  /** Torrents found; 0 while searching, after a failure or without matches. */
  count: number;
  /** A short state after the count; empty when there is nothing to add. */
  state: string;
  tone: "muted" | "warn" | "good";
}

/** The closed RPDL section's summary line: "RPDL torrents (2)" and a short state. */
export function rpdlSummary(
  response: RpdlSearchResponse | null,
  status: { loading: boolean; error: string; chosen: boolean; localOnly?: boolean | undefined },
): RpdlSummary {
  if (status.loading) return { count: 0, state: t("downloads.torrent.searching"), tone: "muted" };
  if (status.error && status.localOnly) return { count: 0, state: t("downloads.torrent.not_searched"), tone: "muted" };
  if (status.error) return { count: 0, state: t("downloads.torrent.search_failed"), tone: "warn" };
  const results = response?.success ? response.results ?? [] : [];
  if (!results.length) return { count: 0, state: t("downloads.torrent.no_matches"), tone: "muted" };
  const count = results.length;
  if (!response?.signed_in) return { count, state: t("downloads.torrent.sign_in_needed"), tone: "warn" };
  if (status.chosen) return { count, state: t("downloads.torrent.selected"), tone: "good" };
  if (results.some((torrent) => torrent.version_match === true)) return { count, state: t("downloads.torrent.matches_version"), tone: "good" };
  if (response.needs_choice) return { count, state: t("downloads.torrent.choose"), tone: "muted" };
  return { count, state: "", tone: "muted" };
}
