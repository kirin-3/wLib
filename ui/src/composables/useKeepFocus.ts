// SPDX-License-Identifier: GPL-3.0-or-later
// Keeps keyboard and controller focus on a control that turns off while its own
// save runs. The browser moves the focus of a disabled control to the page, and
// the next Tab or arrow would then start at the top.
import { onMounted, onUnmounted, type Ref } from "vue";
import { useEventListener } from "./useEventListener";

export function useKeepFocus(root: Readonly<Ref<HTMLElement | null>>) {
  let waiting: HTMLElement | null = null;
  // The user went on, also with a click on an empty place: do not take the focus back.
  const forget = () => { waiting = null; };
  useEventListener(document, "focusin", forget);
  useEventListener(document, "pointerdown", forget);

  let observer: MutationObserver | null = null;
  onMounted(() => {
    if (!root.value) return;
    observer = new MutationObserver(() => {
      // This runs before the browser moves the focus away.
      const active = document.activeElement;
      if (active instanceof HTMLElement && active.matches(":disabled")) waiting = active;
      else if (waiting?.isConnected && !waiting.matches(":disabled")) {
        if (!active || active === document.body) waiting.focus({ preventScroll: true });
        waiting = null;
      }
    });
    observer.observe(root.value, { attributes: true, attributeFilter: ["disabled"], subtree: true });
  });
  onUnmounted(() => observer?.disconnect());
}
