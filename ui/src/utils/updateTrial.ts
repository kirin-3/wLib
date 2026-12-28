// SPDX-License-Identifier: GPL-3.0-or-later
/** Pure text and skip-offer helpers for the update-trial question. */
import { t, tEnglish } from "../i18n/index.ts";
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

/** The name of the old version, or "" when it has none of its own. */
const oldVersionName = (oldLabel: string | null | undefined, oldVersion: string | null | undefined): string => {
  const label = String(oldLabel || "").trim();
  // wLib saves this label in English when the user gave none.
  return label && label.toLowerCase() !== tEnglish("common.version.previous").toLowerCase() ? label : formatVersionTag(oldVersion);
};

export const updateTrialCardText = (trial: UpdateTrial): UpdateTrialCardText => {
  const version = formatVersionTag(trial.version);
  const old = oldVersionName(trial.old_label, trial.old_version);
  return {
    heading: version ? t("game.update_trial.question", { version }) : t("game.update_trial.question_unnamed"),
    body: old
      ? version
        ? t("game.update_trial.kept", { old, version })
        : t("game.update_trial.kept_new_unnamed", { old })
      : version
        ? t("game.update_trial.kept_old_unnamed", { version })
        : t("game.update_trial.kept_unnamed"),
    savesNote: t("game.update_trial.saves_note"),
    removeLabel: old ? t("game.update_trial.remove", { old }) : t("game.update_trial.remove_unnamed"),
    rollbackLabel: old ? t("game.update_trial.go_back", { old }) : t("game.update_trial.go_back_unnamed"),
    keepBothLabel: t("game.update_trial.keep_both"),
  };
};

export const updateTrialToastText = (input: UpdateTrialToastInput): UpdateTrialToastText => {
  const version = formatVersionTag(input.version);
  const old = oldVersionName(input.oldLabel, input.oldVersion);
  return {
    title: String(input.title || "").trim(),
    message: old
      ? version
        ? t("game.update_trial.toast", { version, old })
        : t("game.update_trial.toast_new_unnamed", { old })
      : version
        ? t("game.update_trial.toast_old_unnamed", { version })
        : t("game.update_trial.toast_unnamed"),
    actionLabel: t("game.update_trial.open_game"),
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
    label: t("game.update_trial.skip", { version_tag: formatVersionTag(left) }),
  };
};
