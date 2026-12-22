// SPDX-License-Identifier: GPL-3.0-or-later
// Keeps the toast stack clear of the bars it must not cover: the footer and
// Close button of the top dialog and the controller hints. It measures them
// (utils/toastPlacement.ts), so a footer that wraps, TV mode and every
// interface scale work without a fixed height. Works only while toasts show.
import { nextTick, onBeforeUnmount, ref, watch, type Ref, type WatchSource } from "vue";
import { useEventListener } from "./useEventListener";
import { toCssPx, uiScaleFactor } from "../utils/interfaceScalePreference";
import { modalStack } from "../utils/modalKeyboard";
import { toastPlacement } from "../utils/toastPlacement";

const MARGIN = 20;
const GAP = 12;

const boxes = (root: ParentNode | null | undefined, selector: string): DOMRect[] =>
  [...(root?.querySelectorAll<HTMLElement>(selector) ?? [])].map((element) => element.getBoundingClientRect());

/** `active`: whether toasts show; `changes`: what else can move a bar (a mode, the toast list). */
export function useToastPlacement(
  stack: Readonly<Ref<HTMLElement | null>>,
  active: () => boolean,
  changes: WatchSource[],
): Ref<Record<string, string>> {
  const style = ref<Record<string, string>>({});
  let observer: ResizeObserver | null = null;

  const place = () => {
    const element = stack.value;
    if (!element || !active()) return;
    const dialog = modalStack[modalStack.length - 1]?.container.value;
    const own = element.getBoundingClientRect();
    const { bottom, maxHeight } = toastPlacement({
      viewportHeight: window.innerHeight,
      stack: { left: own.left, right: own.right },
      floors: [...boxes(document, ".controller-hints"), ...boxes(dialog, "[data-toast-floor]")],
      ceilings: boxes(dialog, "[data-toast-ceiling]"),
      margin: MARGIN * uiScaleFactor(),
      gap: GAP * uiScaleFactor(),
    });
    const room = toCssPx(maxHeight);
    // Only a stack that does not fit scrolls: a scroll box cuts off the toast shadows.
    const crowded = element.scrollHeight > Math.ceil(room);
    style.value = {
      bottom: `${toCssPx(bottom)}px`,
      ...(crowded ? { maxHeight: `${room}px`, overflowY: "auto" } : {}),
    };
    // The newest toast is the last one.
    if (crowded) void nextTick(() => { element.scrollTop = element.scrollHeight; });
  };

  const observe = () => {
    observer?.disconnect();
    if (!active()) return;
    observer ??= new ResizeObserver(place);
    const dialog = modalStack[modalStack.length - 1]?.container.value;
    for (const element of [
      stack.value,
      dialog,
      ...(dialog?.querySelectorAll<HTMLElement>("[data-toast-floor], [data-toast-ceiling]") ?? []),
      document.querySelector<HTMLElement>(".controller-hints"),
    ]) {
      if (element) observer.observe(element);
    }
    place();
  };

  watch([active, () => modalStack.length, ...changes], () => { void nextTick(observe); }, { flush: "post" });
  useEventListener(window, "resize", place);
  onBeforeUnmount(() => observer?.disconnect());
  return style;
}
