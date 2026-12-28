// SPDX-License-Identifier: GPL-3.0-or-later
// Tells a user who had the look before the New style how to get it back. When
// it shows: decideStyleNotice() in whatsNew.ts.
import { computed, watch } from "vue";
import { t } from "../i18n/index.ts";
import { inputModality } from "./inputModality.ts";
import { setStylePreference, stylePreference } from "./stylePreference.ts";
import { closeToastIn, dismissToast, notify, notifyUndo } from "./toast.ts";
import { tvModeActive } from "./tvMode.ts";

const CONTROLLER_MS = 20_000;

const switchToClassic = (): void => {
  setStylePreference("classic");
  notifyUndo(t("frame.style_notice.classic"), async () => setStylePreference("ink"));
};

/** It stays until the user closes it or changes the style. With a controller its buttons are hard to reach and it
    covers games, so it closes by itself there. */
export const showStyleNotice = (): void => {
  const id = notify(
    t("frame.style_notice.the_old_look_is_still"),
    "info",
    t("frame.style_notice.wlib_has_a_new_look"),
    { label: t("frame.style_notice.switch_to_classic"), run: switchToClassic },
    { key: "new-style", stays: true },
  );
  watch(stylePreference, () => dismissToast(id), { once: true });
  watch(computed(() => tvModeActive.value || inputModality.value === "controller"), (controller) => {
    if (controller) closeToastIn(id, CONTROLLER_MS);
  }, { immediate: true });
};
