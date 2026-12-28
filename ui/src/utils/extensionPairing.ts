// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type { ExtensionPairingEntry, ExtensionPairingResponse } from "../services/api";
import type { ConfirmOptions } from "./confirm";

export const EXTENSION_PAIRING_EVENT = "wlib-extension-pairing";

export const pairingQuestion = (request: ExtensionPairingEntry): ConfirmOptions => ({
  title: t("extension.pairing.title"),
  message: t("extension.pairing.message", { browser: request.browser, code: request.id }),
  confirmLabel: t("extension.pairing.allow"),
  cancelLabel: t("extension.pairing.refuse"),
});

interface PairingApi {
  getExtensionPairing(): Promise<ExtensionPairingResponse>;
  resolveExtensionPairing(id: string, allow: boolean): Promise<{ success?: boolean }>;
}

const asked = new Set<string>();

/** Ask the user about every pending request; calls made while a question is open skip it. */
export const answerPairingRequests = async (
  api: PairingApi,
  confirm: (options: ConfirmOptions) => Promise<boolean>,
): Promise<void> => {
  const state = await api.getExtensionPairing();
  for (const request of state.pending || []) {
    if (asked.has(request.id)) continue;
    asked.add(request.id);
    try {
      // Another check may have answered this request since the first snapshot.
      const current = (await api.getExtensionPairing()).pending?.find((entry) => entry.id === request.id);
      if (!current) continue;
      const allow = await confirm(pairingQuestion(current));
      await api.resolveExtensionPairing(current.id, allow);
    } finally {
      // An expired or failed request can come back with the same code; ask again then.
      asked.delete(request.id);
    }
  }
};
