// SPDX-License-Identifier: GPL-3.0-or-later
/** `wlib-mock-save-backup-missing` = "1": the drive of the chosen save backup folder is not connected. */
export const mockSaveBackupsAvailable = (): boolean =>
  typeof localStorage === "undefined" || localStorage.getItem("wlib-mock-save-backup-missing") !== "1";
