// SPDX-License-Identifier: GPL-3.0-or-later
// "Additional files" in the game picker: each extra's mirror has its own action,
// which adds a mod download and keeps the picker open.
import { t } from "../i18n/index.ts";
import type { DownloadErrorHint, UpdateBuild, UpdateMirror } from "../services/api";
import { downloadFailureMessage, downloadsInApp, type HostPlatform } from "./updateDownloads.ts";

/** What a row's button does: an in-app mod download, or the mod browser flow. */
export const extraMirrorAction = (mirror: UpdateMirror, build: UpdateBuild, host: HostPlatform): "download" | "browser" =>
  downloadsInApp(mirror, build, host) ? "download" : "browser";

export type ExtraRowStatus =
  | { state: "idle" }
  | { state: "busy" }
  | { state: "added" }
  | { state: "failed"; message: string };

export const IDLE_ROW: ExtraRowStatus = { state: "idle" };

/** The row's state once its start answers. A refusal or error keeps the reason. */
export async function settleExtraStart(
  request: Promise<{ success?: boolean | undefined; error?: string | undefined; error_hint?: DownloadErrorHint | undefined }>,
): Promise<ExtraRowStatus> {
  try {
    const response = await request;
    if (response.success) return { state: "added" };
    return { state: "failed", message: downloadFailureMessage(response.error || t("downloads.extra.could_not_start_download"), response.error_hint) };
  } catch (e) {
    return { state: "failed", message: downloadFailureMessage(e instanceof Error ? e.message : String(e)) };
  }
}

/** The line a row shows under its mirrors, or "" for none. */
export function extraRowNote(status: ExtraRowStatus): string {
  if (status.state === "added") return t("downloads.extra.added_to_downloads");
  if (status.state === "failed") return status.message;
  return "";
}

/** The line shown instead of the group when the game is not installed. */
export const INSTALL_FIRST_NOTE = t("downloads.extra.install_the_game_first");
