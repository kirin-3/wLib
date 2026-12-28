// SPDX-License-Identifier: GPL-3.0-or-later
// The DLsite account tab of Import / Export: preview selection and texts.
import { t, tCountPlain } from "../i18n/index.ts";
import type { DlsitePurchasePreview, DlsitePurchaseReadStatus } from "../services/api.ts";

/** Every new and link-will-be-added purchase is selected at first (design D3). */
export const defaultSelection = (preview: DlsitePurchasePreview): string[] => [
  ...preview.groups.new.map((item) => item.workno),
  ...preview.groups.link.map((item) => item.workno),
];

/** Only new and link rows can be chosen; ambiguous and already linked rows cannot. */
export const selectableWorknos = (preview: DlsitePurchasePreview): Set<string> =>
  new Set(defaultSelection(preview));

export const toggleWorkno = (selected: readonly string[], workno: string, on: boolean): string[] =>
  on ? (selected.includes(workno) ? [...selected] : [...selected, workno]) : selected.filter((item) => item !== workno);

export const readProgressText = (progress: DlsitePurchaseReadStatus["progress"]): string => {
  if (progress.step === "works" && typeof progress.total === "number") {
    return t("add.dlsite.reading_details", { done: Math.min(progress.done ?? 0, progress.total), total: progress.total });
  }
  if (progress.step === "sales") return t("add.dlsite.reading_your_purchase_list");
  return t("add.dlsite.checking_your_dlsite_sign");
};

export const otherWorksText = (count: number): string =>
  count <= 0 ? ""
    : tCountPlain("add.dlsite.other_works", count);

export const importResultText = (added: number, linked: number): string => {
  if (added && linked) return t("add.dlsite.added_and_linked", { added: tCountPlain("add.dlsite.added", added), linked: tCountPlain("add.dlsite.linked", linked) });
  if (added) return tCountPlain("add.dlsite.added_only", added);
  return linked ? tCountPlain("add.dlsite.linked_only", linked) : t("add.dlsite.nothing");
};

export const selectionSummary = (preview: DlsitePurchasePreview, selected: readonly string[]): string => {
  const chosen = new Set(selected);
  const add = preview.groups.new.filter((item) => chosen.has(item.workno)).length;
  const link = preview.groups.link.filter((item) => chosen.has(item.workno)).length;
  return t("add.dlsite.selection", { add, link });
};
