// SPDX-License-Identifier: GPL-3.0-or-later
import { ref, shallowRef } from "vue";
import type { FieldSaveState } from "./useFieldAutosave.ts";
import { errorReason } from "../utils/toast.ts";

/** Runs a failed save again. null: there is nothing to repeat (an invalid value, or no failed save). */
export type SaveRetry = (() => unknown) | null;

/**
 * The save state of a control that saves at once (a switch or a select), in the
 * same shape as useFieldAutosave, so SettingRow shows "Saving…", "Saved" or the
 * error for it. Only the newest save may change the state.
 * While a failed save runs again, the state is "saving" and `error` keeps the
 * last reason, so the error line and its "Try again" button stay in place.
 */
export function useSaveStatus(savedFor = 2000) {
  const state = ref<FieldSaveState>("idle");
  const error = ref("");
  const retry = shallowRef<SaveRetry>(null);
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const stopTimer = () => {
    if (timer) clearTimeout(timer);
    timer = undefined;
  };

  /**
   * Run one save. Returns false (and shows the reason) when it throws.
   * `again` repeats the whole change for "Try again": a caller that puts the old
   * value back after a failure must put the new one in again before it saves.
   */
  const run = async (save: () => Promise<unknown>, again: SaveRetry = null): Promise<boolean> => {
    const current = ++generation;
    stopTimer();
    state.value = "saving";
    try {
      await save();
      if (current !== generation) return true;
      state.value = "saved";
      error.value = "";
      retry.value = null;
      timer = setTimeout(() => {
        if (current === generation && state.value === "saved") state.value = "idle";
      }, savedFor);
      return true;
    } catch (cause) {
      console.error("Save failed:", cause);
      if (current === generation) {
        error.value = errorReason(cause);
        retry.value = again;
        state.value = "error";
      }
      return false;
    }
  };

  /** Show an error without a save, for example an invalid choice or a failed preview. */
  const fail = (message: string, again: SaveRetry = null) => {
    generation++;
    stopTimer();
    error.value = errorReason(message);
    retry.value = again;
    state.value = "error";
  };

  /** Forget the last result, for example when the row's value is set again from outside. */
  const clear = () => {
    generation++;
    stopTimer();
    state.value = "idle";
    error.value = "";
    retry.value = null;
  };

  return { state, error, retry, run, fail, clear };
}
