// SPDX-License-Identifier: GPL-3.0-or-later
import { isNewerVersion } from "./appVersion.ts";

export interface WhatsNewInput {
  /** Running app version ("v1.1.0" or "1.1.0"). */
  running: string;
  /** Versions that have a bundled notes file. */
  notedVersions: readonly string[];
  /** Device-local `whats_new_seen_version`, "" when never recorded. */
  seen: string;
  /** Onboarding was done or skipped when this run started. */
  onboardingFinishedAtStart: boolean;
}

export interface WhatsNewDecision {
  /** Show the "wLib updated to v<version>" toast. */
  show: boolean;
  version: string;
  /** Version to save as seen; "" means save nothing. */
  record: string;
}

const plain = (version: string): string => version.trim().replace(/^v/i, "");

/**
 * Decide the one-time update notice. A fresh install (nothing seen, onboarding
 * not finished at start) only records the version. Otherwise the toast shows
 * when the running version is newer than the seen one and has notes, and the
 * running version is recorded whenever it is newer than the seen one.
 */
export const decideWhatsNew = (input: WhatsNewInput): WhatsNewDecision => {
  const running = plain(input.running);
  const seen = plain(input.seen);
  if (!running) return { show: false, version: "", record: "" };
  if (!seen && !input.onboardingFinishedAtStart) {
    return { show: false, version: running, record: running };
  }
  const newerThanSeen = !seen || isNewerVersion(running, seen);
  if (!newerThanSeen) return { show: false, version: running, record: "" };
  const hasNotes = input.notedVersions.some((version) => plain(version) === running);
  return { show: hasNotes, version: running, record: running };
};
