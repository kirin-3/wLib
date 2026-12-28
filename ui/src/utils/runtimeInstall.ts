// SPDX-License-Identifier: GPL-3.0-or-later
// What Settings says about a cancelled Winetricks or RTP install.
import { t } from "../i18n/index.ts";
import type { RuntimeInstallStatus } from "../services/api";

/** The note under a cancelled install, or "" when there is nothing to say. */
export function cancelledInstallNote(status: RuntimeInstallStatus, defaultPrefix: string): string {
  if (status.running || !status.cancelled) return "";
  if (!status.prefix_changed) return t("settings.runtime_installers.cancelled_before_anything_was_installed");
  const partly = status.prefix ? t("settings.runtime_installers.cancelled_the_wine_prefix", { prefix: status.prefix }) : t("settings.runtime_installers.cancelled_the_wine_prefix_can_be_partly");
  return canInstallAgain(status, defaultPrefix)
    ? `${partly} ${t("settings.runtime_installers.to_finish_run_again")}`
    // Started from a game with its own prefix: the button here installs somewhere else.
    : `${partly} ${t("settings.runtime_installers.to_finish_run_there")}`;
}

/** The button of this page repeats the cancelled install: same prefix, and it changed something. */
export function canInstallAgain(status: RuntimeInstallStatus, defaultPrefix: string): boolean {
  return !status.running && !!status.cancelled && !!status.prefix_changed
    && (!status.prefix || !defaultPrefix || status.prefix === defaultPrefix);
}
