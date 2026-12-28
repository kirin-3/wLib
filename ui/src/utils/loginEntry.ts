// SPDX-License-Identifier: GPL-3.0-or-later
// Settings: "Start wLib when I log in" (core/login_entry.py). The switch shows
// what the system really does.
import { t } from "../i18n/index.ts";
import type { CloseBehavior, LoginEntryReason, LoginEntryState } from "../services/api";

const REASONS: Record<Exclude<LoginEntryReason, "">, string> = {
  tray: t("settings.login_entry.this_desktop_has_no_system"),
  source: t("settings.login_entry.wlib_runs_from_source_here"),
  environment: t("settings.login_entry.wlib_data_dir_sets"),
  path: t("settings.login_entry.path_of_this_wlib"),
  unsupported: t("settings.login_entry.wlib_cannot_start_by_itself"),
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
      ? t("settings.login_entry.another_copy_of_wlib_starts")
      : t("settings.login_entry.another_copy_of_wlib_starts_when_you_log"));
  }
  if (close !== "tray" && !loginSwitchDisabled(state)) {
    notes.push(t("settings.login_entry.closing_the_window_can_still"));
  }
  return notes;
};
