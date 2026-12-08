// SPDX-License-Identifier: GPL-3.0-or-later
import { copyText } from "./copyText.ts";
import { notify, notifyError } from "./toast.ts";

/** Copies a game link and says if it worked. An empty URL does nothing. */
export async function copyLink(url: string): Promise<boolean> {
  if (!url) return false;
  const copied = await copyText(url);
  if (copied) notify("Link copied.", "success");
  else notifyError("Could not copy the link.");
  return copied;
}
