// SPDX-License-Identifier: GPL-3.0-or-later
// Settings: "Start wLib when I log in" (core/login_entry.py). The switch shows
// what the system really does.
import type { CloseBehavior, LoginEntryReason, LoginEntryState } from "../services/api";

const REASONS: Record<Exclude<LoginEntryReason, "">, string> = {
  tray: "This desktop has no system tray, so wLib could not show that it runs.",
  source: "wLib runs from source here. Only an installed wLib can start by itself.",
  environment: "WLIB_DATA_DIR sets the data folder here. A start at login does not see it and would open another library.",
  path: "The path of this wLib has a character that desktops cannot start at login. Move wLib to a folder without \\, $ or ` in its name.",
  unsupported: "wLib cannot start by itself on this system.",
};

/** An entry of this wLib can always be turned off. */
export const loginSwitchDisabled = (state: LoginEntryState | null): boolean =>
  !state || (!!state.reason && !state.enabled);

/** What the row says under its help text. */
export const loginEntryNotes = (state: LoginEntryState | null, close: CloseBehavior): string[] => {
  if (!state) return [];
  const notes: string[] = [];
  if (state.reason) notes.push(REASONS[state.reason]);
  if (state.other_copy) {
    notes.push(state.reason
      ? "Another copy of wLib starts when you log in."
      : "Another copy of wLib starts when you log in. Turn this on to start this one instead.");
  }
  if (close !== "tray" && !loginSwitchDisabled(state)) {
    notes.push("Closing the window can still quit wLib. Choose “Always keep in the tray” above to keep it running.");
  }
  return notes;
};
