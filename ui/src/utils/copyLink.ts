// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import { copyText } from "./copyText.ts";
import { notify, notifyError } from "./toast.ts";

/** Copies a game link and says if it worked. An empty URL does nothing. */
export async function copyLink(url: string): Promise<boolean> {
  if (!url) return false;
  const copied = await copyText(url);
  if (copied) notify(t("frame.copy_link.link_copied"), "success");
  else notifyError(t("frame.copy_link.could_not_copy_the_link"));
  return copied;
}
