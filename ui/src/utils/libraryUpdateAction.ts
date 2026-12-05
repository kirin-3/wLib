// SPDX-License-Identifier: GPL-3.0-or-later
// Pure helpers for starting or following an update download from the Library
// (card/row Update tag button and game context menu).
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

const CLOSE_FOR_DOWNLOAD = "Close the game before you download an update";
const CLOSE_FOR_INSTALL = "Close the game before installing its update";

const withVersion = (verb: string, version: string): string => (version ? `${verb} ${version}` : verb);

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
        tagAriaLabel: withVersion("Install update", version),
        tagTitle: input.running ? CLOSE_FOR_INSTALL : "Ready to install. Click to install the downloaded update",
        menuLabel: "Install downloaded update",
        menuDisabledReason: input.running ? CLOSE_FOR_INSTALL : "",
        blockedMessage: input.running ? `${CLOSE_FOR_INSTALL}.` : "",
      };
    }
    if (isUnfinished(job) || awaitsSeedAnswer(job)) {
      const label = statusText || "Downloading";
      return {
        intent: "open-downloads",
        downloading: job.state === "running",
        statusText: label,
        tagAriaLabel: `${label}. Open Downloads`,
        tagTitle: `${label}. Open Downloads`,
        menuLabel: `${label} — Open Downloads`,
        menuDisabledReason: "",
        blockedMessage: "",
      };
    }
  }

  if (input.canDownload) {
    const label = withVersion("Download update", version);
    return {
      intent: input.running ? "blocked-running" : "download",
      downloading: false,
      statusText: "",
      tagAriaLabel: label,
      tagTitle: input.running ? CLOSE_FOR_DOWNLOAD : label,
      menuLabel: "Download update",
      menuDisabledReason: input.running ? CLOSE_FOR_DOWNLOAD : "",
      blockedMessage: input.running ? `${CLOSE_FOR_DOWNLOAD}.` : "",
    };
  }

  const label = withVersion("Install update", version);
  return {
    intent: input.running ? "blocked-running" : "install-file",
    downloading: false,
    statusText: "",
    tagAriaLabel: label,
    tagTitle: input.running ? CLOSE_FOR_INSTALL : "Install the new version from a downloaded archive",
    menuLabel: "Install update",
    menuDisabledReason: input.running ? CLOSE_FOR_INSTALL : "",
    blockedMessage: input.running ? `${CLOSE_FOR_INSTALL}.` : "",
  };
}

export interface UpdateTagPresentationInput {
  version?: string | undefined;
  gameTitle: string;
  canDownload: boolean;
  running: boolean;
  downloadStatus: string;
  downloadRunning: boolean;
  downloadReady: boolean;
  selectionMode: boolean;
  selected: boolean;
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
    const selectVerb = input.selected ? "Deselect" : "Select";
    const updatePart = showStatus ? statusText : withVersion("Update", version);
    return {
      ariaLabel: `${updatePart}, ${selectVerb.toLowerCase()} ${input.gameTitle}`,
      title: `${selectVerb} ${input.gameTitle}`,
      showStatus,
      statusText,
      downloading: input.downloadRunning,
    };
  }

  if (showStatus) {
    if (input.downloadReady) {
      return {
        ariaLabel: withVersion("Install update", version),
        title: input.running ? CLOSE_FOR_INSTALL : "Ready to install. Click to install the downloaded update",
        showStatus: true,
        statusText,
        downloading: false,
      };
    }
    return {
      ariaLabel: `${statusText}. Open Downloads`,
      title: `${statusText}. Open Downloads`,
      showStatus: true,
      statusText,
      downloading: input.downloadRunning,
    };
  }

  if (input.canDownload) {
    const label = withVersion("Download update", version);
    return {
      ariaLabel: label,
      title: input.running ? CLOSE_FOR_DOWNLOAD : label,
      showStatus: false,
      statusText: "",
      downloading: false,
    };
  }

  const label = withVersion("Install update", version);
  return {
    ariaLabel: label,
    title: input.running ? CLOSE_FOR_INSTALL : "Install the new version from a downloaded archive",
    showStatus: false,
    statusText: "",
    downloading: false,
  };
}
