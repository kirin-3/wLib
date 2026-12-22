// SPDX-License-Identifier: GPL-3.0-or-later
// What Settings says about a cancelled Winetricks or RTP install.
import type { RuntimeInstallStatus } from "../services/api";

/** The note under a cancelled install, or "" when there is nothing to say. */
export function cancelledInstallNote(status: RuntimeInstallStatus, defaultPrefix: string): string {
  if (status.running || !status.cancelled) return "";
  if (!status.prefix_changed) return "Cancelled before anything was installed.";
  const partly = `Cancelled. The Wine prefix${status.prefix ? ` ${status.prefix}` : ""} can be partly changed.`;
  return canInstallAgain(status, defaultPrefix)
    ? `${partly} To finish it, run the install again.`
    // Started from a game with its own prefix: the button here installs somewhere else.
    : `${partly} To finish it, run the install again from the place where you started it.`;
}

/** The button of this page repeats the cancelled install: same prefix, and it changed something. */
export function canInstallAgain(status: RuntimeInstallStatus, defaultPrefix: string): boolean {
  return !status.running && !!status.cancelled && !!status.prefix_changed
    && (!status.prefix || !defaultPrefix || status.prefix === defaultPrefix);
}
