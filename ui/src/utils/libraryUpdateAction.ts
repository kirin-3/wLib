// SPDX-License-Identifier: GPL-3.0-or-later
// Pure helpers for starting or following an update download from the Library
// (card/row Update tag button and game context menu).
import { t } from "../i18n/index.ts";
import type { DownloadQueueJob } from "../services/api.ts";
import { awaitsSeedAnswer, gameDownloadStatus, isUnfinished } from "./downloadQueue.ts";

export type LibraryUpdateIntent =
  | "download"
  | "install-file"
  | "install-ready"
  | "open-downloads"
  | "blocked-running";

export interface LibraryUpdateActionInput {
  version?: string | undefined;
  canDownload: boolean;
  running: boolean;
  downloadJob?: DownloadQueueJob | undefined;
}

export interface LibraryUpdateAction {
  intent: LibraryUpdateIntent;
  downloading: boolean;
  statusText: string;
  tagAriaLabel: string;
  tagTitle: string;
  menuLabel: string;
  menuDisabledReason: string;
  blockedMessage: string;
}

const CLOSE_FOR_DOWNLOAD = t("library.update_action.close_the_game_before");
const CLOSE_FOR_INSTALL = t("library.update_action.close_the_game_before_installing");

const installLabel = (version: string): string =>
  version ? t("library.update_action.install_version", { version }) : t("library.update_action.install_update");
const downloadLabel = (version: string): string =>
  version ? t("library.update_action.download_version", { version }) : t("library.update_action.download_update");

export function resolveLibraryUpdateAction(input: LibraryUpdateActionInput): LibraryUpdateAction {
  const version = (input.version ?? "").trim();
  const job = input.downloadJob;

  if (job) {
    const statusText = gameDownloadStatus(job);
    const readyToInstall = job.state === "ready" && !awaitsSeedAnswer(job);
    if (readyToInstall) {
      return {
        intent: input.running ? "blocked-running" : "install-ready",
        downloading: false,
        statusText,
        tagAriaLabel: installLabel(version),
        tagTitle: input.running ? CLOSE_FOR_INSTALL : t("library.update_action.ready_to_install_click"),
        menuLabel: t("library.update_action.install_downloaded_update"),
        menuDisabledReason: input.running ? CLOSE_FOR_INSTALL : "",
        blockedMessage: input.running ? `${CLOSE_FOR_INSTALL}.` : "",
      };
    }
    if (isUnfinished(job) || awaitsSeedAnswer(job)) {
      const label = statusText || t("library.update_action.downloading");
      return {
        intent: "open-downloads",
        downloading: job.state === "running",
        statusText: label,
        tagAriaLabel: t("library.update_action.open_downloads", { label }),
        tagTitle: t("library.update_action.open_downloads", { label }),
        menuLabel: t("library.update_action.open_downloads_menu", { label }),
        menuDisabledReason: "",
        blockedMessage: "",
      };
    }
  }

  if (input.canDownload) {
    const label = downloadLabel(version);
    return {
      intent: input.running ? "blocked-running" : "download",
      downloading: false,
      statusText: "",
      tagAriaLabel: label,
      tagTitle: input.running ? CLOSE_FOR_DOWNLOAD : label,
      menuLabel: t("library.update_action.download_update"),
      menuDisabledReason: input.running ? CLOSE_FOR_DOWNLOAD : "",
      blockedMessage: input.running ? `${CLOSE_FOR_DOWNLOAD}.` : "",
    };
  }

  const label = installLabel(version);
  return {
    intent: input.running ? "blocked-running" : "install-file",
    downloading: false,
    statusText: "",
    tagAriaLabel: label,
    tagTitle: input.running ? CLOSE_FOR_INSTALL : t("library.update_action.install_the_new_version"),
    menuLabel: t("library.update_action.install_update"),
    menuDisabledReason: input.running ? CLOSE_FOR_INSTALL : "",
    blockedMessage: input.running ? `${CLOSE_FOR_INSTALL}.` : "",
  };
}

export interface UpdateTagPresentationInput {
  version?: string | undefined;
  canDownload: boolean;
  running: boolean;
  downloadStatus: string;
  downloadRunning: boolean;
  downloadReady: boolean;
  selectionMode: boolean;
}

export interface UpdateTagPresentation {
  ariaLabel: string;
  title: string;
  showStatus: boolean;
  statusText: string;
  downloading: boolean;
}

/**
 * Computes the accessible name, tooltip and content mode for the Update tag
 * button from primitive card/row props.
 */
export function updateTagPresentation(input: UpdateTagPresentationInput): UpdateTagPresentation {
  const version = (input.version ?? "").trim();
  const statusText = input.downloadStatus.trim();
  const showStatus = statusText.length > 0;

  if (input.selectionMode) {
    const updatePart = showStatus ? statusText : (version ? t("library.update_action.update_to", { version }) : t("library.update_action.update"));
    return {
      ariaLabel: updatePart,
      title: updatePart,
      showStatus,
      statusText,
      downloading: input.downloadRunning,
    };
  }

  if (showStatus) {
    if (input.downloadReady) {
      return {
        ariaLabel: installLabel(version),
        title: input.running ? CLOSE_FOR_INSTALL : t("library.update_action.update_tag_presentation.title"),
        showStatus: true,
        statusText,
        downloading: false,
      };
    }
    return {
      ariaLabel: t("library.update_action.open_downloads", { label: statusText }),
      title: t("library.update_action.open_downloads", { label: statusText }),
      showStatus: true,
      statusText,
      downloading: input.downloadRunning,
    };
  }

  if (input.canDownload) {
    const label = downloadLabel(version);
    return {
      ariaLabel: label,
      title: input.running ? CLOSE_FOR_DOWNLOAD : label,
      showStatus: false,
      statusText: "",
      downloading: false,
    };
  }

  const label = installLabel(version);
  return {
    ariaLabel: label,
    title: input.running ? CLOSE_FOR_INSTALL : t("library.update_action.update_tag_presentation.install_the_new_version"),
    showStatus: false,
    statusText: "",
    downloading: false,
  };
}
