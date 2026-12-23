// SPDX-License-Identifier: GPL-3.0-or-later
import { reactive } from "vue";

export interface ConfirmOptions {
  title: string;
  message: string;
  confirmLabel: string;
  danger?: boolean;
  /** Text of the secondary button; defaults to "Cancel". */
  cancelLabel?: string;
  /** Optional middle action for three-way prompts (e.g. Save / Discard / Stay). */
  secondaryLabel?: string;
  secondaryDanger?: boolean;
  /** Disables the confirm button when saving is currently blocked. */
  confirmDisabled?: boolean;
  /** Adds a checkbox (unticked) whose state comes back with the answer. */
  checkboxLabel?: string;
}

export type ConfirmResultAction = "confirm" | "secondary" | "cancel";

export interface ConfirmChoice {
  confirmed: boolean;
  checked: boolean;
}

interface ConfirmRequest extends ConfirmOptions {
  resolve: (choice: ConfirmChoice & { action: ConfirmResultAction }) => void;
}

export const confirmQueue = reactive<ConfirmRequest[]>([]);

/** Ask a question; resolves with the answer and the checkbox state. */
export const confirmChoice = (options: ConfirmOptions): Promise<ConfirmChoice> =>
  new Promise((resolve) => {
    confirmQueue.push({
      ...options,
      resolve: ({ confirmed, checked }) => resolve({ confirmed, checked }),
    });
  });

/** Ask a three-way question (confirm / secondary / cancel). */
export const confirmThreeWay = (options: ConfirmOptions): Promise<ConfirmResultAction> =>
  new Promise((resolve) => {
    confirmQueue.push({
      ...options,
      resolve: ({ action }) => resolve(action),
    });
  });

/** A three-way question with the checkbox state. It comes before a question
 *  that is already open, which shows again after it. */
export const confirmChoiceFirst = (options: ConfirmOptions): Promise<{ action: ConfirmResultAction; checked: boolean }> =>
  new Promise((resolve) => {
    confirmQueue.unshift({
      ...options,
      resolve: ({ action, checked }) => resolve({ action, checked }),
    });
  });

export const confirmAction = async (options: ConfirmOptions): Promise<boolean> =>
  (await confirmChoice(options)).confirmed;

export const resolveConfirmation = (
  confirmed: boolean,
  checked = false,
  action?: ConfirmResultAction,
): void => {
  const request = confirmQueue.shift();
  const resolvedAction: ConfirmResultAction = action ?? (confirmed ? "confirm" : "cancel");
  request?.resolve({
    confirmed: resolvedAction === "confirm",
    checked: Boolean(request.checkboxLabel) && checked,
    action: resolvedAction,
  });
};
