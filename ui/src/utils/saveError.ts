// SPDX-License-Identifier: GPL-3.0-or-later
// Why a save failed, in plain words with the next step. The raw cause stays in
// the log (core/api_mixins/settings.py prints it, the save composables use console.error).
import { errorReason } from "./toast.ts";

const CAUSES: [RegExp, string][] = [
  [/(?:database|table)(?: \S+)? is locked|database locked|SQLITE_(?:BUSY|LOCKED)/i,
    "Another task is using the wLib database. Wait a few seconds, then try again."],
  [/disk is full|no space left|not enough space|\bENOSPC\b|\[Errno 28\]|\[WinError 112\]/i,
    "The disk is full. Free some space, then try again."],
  [/read-?only (?:database|file ?system)|\bEROFS\b|\[Errno 30\]/i,
    "wLib cannot write here: the folder or disk is read-only. Make it writable, then try again."],
  [/permission denied|access is denied|operation not permitted|\bEACCES\b|\bEPERM\b|\[Errno 13\]|\[WinError 5\]/i,
    "wLib has no permission to write here. Check the folder permissions, then try again."],
];

/** The text after "Not saved." for a raw error. An unknown cause keeps its own words. */
export const saveErrorText = (raw: string): string =>
  CAUSES.find(([pattern]) => pattern.test(raw))?.[1] ?? errorReason(raw);

/**
 * Repeats a failed change of a switch or select: puts the chosen value back in
 * the control (the failed save restored the old one) and runs its handler again.
 * Call it while the control still shows the chosen value.
 */
export const repeatChange = (event: Event, handler: (event: Event) => unknown): (() => unknown) => {
  const control = event.target as HTMLInputElement | HTMLSelectElement;
  const box = "checked" in control && (control.type === "checkbox" || control.type === "radio") ? control : null;
  const chosen = box ? box.checked : control.value;
  return () => {
    if (box) box.checked = chosen as boolean;
    else control.value = chosen as string;
    return handler(event);
  };
};
