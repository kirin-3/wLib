// SPDX-License-Identifier: GPL-3.0-or-later
import { computed, watch } from "vue";
import { inputModality } from "./inputModality.ts";
import { closeToastIn } from "./toast.ts";
import { tvModeActive } from "./tvMode.ts";

const CONTROLLER_MS = 20_000;

/** For a notice that stays until the user closes it. With a controller its buttons are hard to reach and it covers
    games, so it closes by itself there. */
export const closeForController = (id: number): void => {
  watch(computed(() => tvModeActive.value || inputModality.value === "controller"), (controller) => {
    if (controller) closeToastIn(id, CONTROLLER_MS);
  }, { immediate: true });
};
