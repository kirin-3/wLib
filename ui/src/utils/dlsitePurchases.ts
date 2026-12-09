// SPDX-License-Identifier: GPL-3.0-or-later
// The DLsite account tab of Import / Export: preview selection and texts.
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

const games = (count: number): string => (count === 1 ? "1 game" : `${count} games`);

export const readProgressText = (progress: DlsitePurchaseReadStatus["progress"]): string => {
  if (progress.step === "works" && typeof progress.total === "number") {
    return `Reading purchase details: ${Math.min(progress.done ?? 0, progress.total)} of ${progress.total}…`;
  }
  if (progress.step === "sales") return "Reading your purchase list…";
  return "Checking your DLsite sign-in…";
};

export const otherWorksText = (count: number): string =>
  count <= 0 ? "" : count === 1
    ? "1 other work, such as voice or manga, is not a game."
    : `${count} other works, such as voice and manga, are not games.`;

export const importResultText = (added: number, linked: number): string => {
  const parts = [];
  if (added) parts.push(`${games(added)} added to your wishlist`);
  if (linked) parts.push(`${games(linked)} got a DLsite link`);
  return parts.length ? `${parts.join(", ")}.` : "Nothing was imported.";
};

export const selectionSummary = (preview: DlsitePurchasePreview, selected: readonly string[]): string => {
  const chosen = new Set(selected);
  const add = preview.groups.new.filter((item) => chosen.has(item.workno)).length;
  const link = preview.groups.link.filter((item) => chosen.has(item.workno)).length;
  return `${add} to add, ${link} to link`;
};
