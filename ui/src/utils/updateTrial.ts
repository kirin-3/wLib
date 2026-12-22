// SPDX-License-Identifier: GPL-3.0-or-later
/** Pure text and skip-offer helpers for the update-trial question. */
import type { UpdateTrial } from "../services/api";
import { sameVersion } from "./versionOrder.ts";

export interface UpdateTrialCardText {
  heading: string;
  body: string;
  savesNote: string;
  removeLabel: string;
  rollbackLabel: string;
  keepBothLabel: string;
}

export interface UpdateTrialToastInput {
  title?: string | null | undefined;
  version?: string | null | undefined;
  oldVersion?: string | null | undefined;
  oldLabel?: string | null | undefined;
}

export interface UpdateTrialToastText {
  title: string;
  message: string;
  actionLabel: string;
}

/** Format a raw version string as `v<version>`, keeping a leading `v` before digits. */
export const formatVersionTag = (version: string | null | undefined): string => {
  const clean = String(version || "").trim();
  if (!clean) return "";
  return /^v(?=\d)/i.test(clean) ? `v${clean.slice(1)}` : `v${clean}`;
};

const oldVersionNames = (
  oldLabel: string | null | undefined,
  oldVersion: string | null | undefined,
): { subject: string; actionName: string } => {
  const label = String(oldLabel || "").trim();
  if (label && label.toLowerCase() !== "previous version") {
    return { subject: label, actionName: label };
  }
  const tag = formatVersionTag(oldVersion);
  if (tag) {
    return { subject: tag, actionName: tag };
  }
  return { subject: "The previous version", actionName: "previous version" };
};

export const updateTrialCardText = (trial: UpdateTrial): UpdateTrialCardText => {
  const newTag = formatVersionTag(trial.version);
  const newDisplay = newTag || "the new version";
  const { subject, actionName } = oldVersionNames(trial.old_label, trial.old_version);
  return {
    heading: `Does ${newDisplay} work?`,
    body: `${subject} is still kept on disk while you try ${newDisplay}.`,
    savesNote: "Saves made inside the new version's folder do not move back if you go back.",
    removeLabel: `Remove ${actionName}…`,
    rollbackLabel: `Go back to ${actionName}`,
    keepBothLabel: "Keep both",
  };
};

export const updateTrialToastText = (input: UpdateTrialToastInput): UpdateTrialToastText => {
  const title = String(input.title || "").trim();
  const newTag = formatVersionTag(input.version);
  const newDisplay = newTag || "the new version";
  const { subject, actionName } = oldVersionNames(input.oldLabel, input.oldVersion);
  const oldInSentence = subject === "The previous version" ? "the previous version" : actionName;
  return {
    title,
    message: `Does ${newDisplay} work? You can remove ${oldInSentence}, go back to it, or keep both.`,
    actionLabel: "Open game",
  };
};

/**
 * Version to offer skipping after rolling back from `leftVersion`, or null when
 * no skip offer applies (not the latest version, already skipped, or update checks off).
 */
export const rollbackSkipCandidate = (
  game: {
    latest_version?: string | null | undefined;
    skipped_version?: string | null | undefined;
    update_checks_off?: boolean | number | null | undefined;
  } | null | undefined,
  leftVersion: string | null | undefined,
): { version: string; label: string } | null => {
  if (!game || game.update_checks_off) return null;
  const left = String(leftVersion || "").trim();
  const latest = String(game.latest_version || "").trim();
  if (!left || !latest) return null;
  if (!sameVersion(left, latest)) return null;
  const skipped = String(game.skipped_version || "").trim();
  if (skipped && sameVersion(left, skipped)) return null;
  return {
    version: left,
    label: `Skip ${formatVersionTag(left)}`,
  };
};
