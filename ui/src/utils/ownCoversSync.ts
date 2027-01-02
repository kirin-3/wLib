// SPDX-License-Identifier: GPL-3.0-or-later
// What the Sync page says about "Sync your own covers".
import { t, tCountPlain } from "../i18n/index.ts";
import type { OwnCoversAmount, OwnCoversStatus } from "../services/api.ts";
import { formatBytes } from "./gameFiles.ts";

/** The state of the covers, one sentence for each thing that is left. */
export function ownCoversLines(covers: OwnCoversStatus): string[] {
  const total = covers.total ?? 0;
  const lines: string[] = [];
  if (covers.waiting) return [t("sync.covers.waiting")];
  if (!covers.checked && !covers.problem) return [t("sync.covers.checking")];
  if (covers.checked) {
    if (covers.to_upload) lines.push(tCountPlain("sync.covers.to_upload", total, { left: covers.to_upload }));
    if (covers.to_download) lines.push(tCountPlain("sync.covers.to_download", total, { left: covers.to_download }));
    if (covers.not_there) lines.push(tCountPlain("sync.covers.not_there", covers.not_there));
    if (!lines.length && !covers.problem) lines.push(total ? t("sync.covers.all_synced") : t("sync.covers.none_yet"));
  }
  if (covers.problem) lines.push(covers.problem);
  return lines;
}

/** What the question before the switch turns on says. */
export function ownCoversQuestion(amount: OwnCoversAmount): string[] {
  const { count = 0, bytes = 0, paths = 0 } = amount;
  return [
    count ? tCountPlain("sync.covers.amount", count, { size: formatBytes(bytes) }) : t("sync.covers.no_covers_here"),
    ...(paths ? [tCountPlain("sync.covers.paths_become", paths)] : []),
    t("sync.covers.newest_wins"),
    t("sync.covers.each_computer"),
  ];
}
