// SPDX-License-Identifier: GPL-3.0-or-later
// Tells a user who had the look before the New style how to get it back. When
// it shows: decideStyleNotice() in whatsNew.ts.
import { watch } from "vue";
import { t } from "../i18n/index.ts";
import { closeForController } from "./controllerNotice.ts";
import { setStylePreference, stylePreference } from "./stylePreference.ts";
import { dismissToast, notify, notifyUndo } from "./toast.ts";

/** Its name for a page that loads again. */
export const STYLE_NOTICE = "new-style";

const switchToClassic = (): void => {
  setStylePreference("classic");
  notifyUndo(t("frame.style_notice.classic"), async () => setStylePreference("ink"));
};

/** It stays until the user closes it or changes the style. */
export const showStyleNotice = (): void => {
  const id = notify(
    t("frame.style_notice.the_old_look_is_still"),
    "info",
    t("frame.style_notice.wlib_has_a_new_look"),
    { label: t("frame.style_notice.switch_to_classic"), run: switchToClassic },
    { key: STYLE_NOTICE, stays: true, again: { name: STYLE_NOTICE } },
  );
  watch(stylePreference, () => dismissToast(id), { once: true });
  closeForController(id);
};
