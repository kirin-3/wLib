// SPDX-License-Identifier: GPL-3.0-or-later
import { nextTick, onBeforeUnmount, shallowReactive, watch, type Ref } from "vue";

export const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export interface ModalStackEntry {
  container: Readonly<Ref<HTMLElement | null>>;
  onEscape: () => void;
  opener: HTMLElement | null;
}

// Reactive in its length and entries, so the toasts can follow the top dialog.
export const modalStack: ModalStackEntry[] = shallowReactive([]);

// Arrow, Home and End keys in a tablist or radiogroup: the index of the item
// to select next (wrapping), or null when the key does not move the selection.
export const rovingIndex = (key: string, index: number, count: number): number | null => {
  if (count <= 0) return null;
  if (key === "ArrowRight") return (index + 1) % count;
  if (key === "ArrowLeft") return (index + count - 1) % count;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  return null;
};

let keydownAttached = false;

export const handleModalKeydown = (event: KeyboardEvent): void => {
  if (modalStack.length === 0) return;
  const current = modalStack[modalStack.length - 1];
  if (!current) return;
  const root = current.container.value;
  if (!root) return;

  if (event.key === "Escape") {
    event.preventDefault();
    current.onEscape();
    return;
  }
  if (event.key !== "Tab") return;

  // Hidden controls (for example a pill's exclude button that shows on focus
  // only) cannot take focus, so they never count as the first or last stop.
  const items = [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (element) =>
      element.getClientRects().length > 0 &&
      (typeof getComputedStyle !== "function" || getComputedStyle(element).visibility !== "hidden"),
  );
  const first = items[0];
  const last = items[items.length - 1];
  if (!first || !last) return;
  const active = typeof document !== "undefined" ? document.activeElement : null;
  const outside = !root.contains(active);
  if (event.shiftKey && (active === first || active === root || outside)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (active === last || active === root || outside)) {
    event.preventDefault();
    first.focus();
  }
};

const ensureKeydownListener = () => {
  if (!keydownAttached && typeof document !== "undefined") {
    document.addEventListener("keydown", handleModalKeydown);
    keydownAttached = true;
  }
};

const cleanupKeydownListener = () => {
  if (modalStack.length === 0 && keydownAttached && typeof document !== "undefined") {
    document.removeEventListener("keydown", handleModalKeydown);
    keydownAttached = false;
  }
};

// Esc calls onEscape, Tab cycles inside the dialog, and focus returns to the opener on close.
// On open the dialog takes focus, or the element that initialFocus gives (for example
// the selected tab of a dialog with tabs), without a scroll.
export const useModalKeyboard = (
  container: Readonly<Ref<HTMLElement | null>>,
  isOpen: () => boolean,
  onEscape: () => void,
  initialFocus?: () => HTMLElement | null | undefined,
): void => {
  let entry: ModalStackEntry | null = null;

  const close = () => {
    if (!entry) return;
    const index = modalStack.indexOf(entry);
    if (index !== -1) {
      modalStack.splice(index, 1);
    }
    const savedOpener = entry.opener;
    entry = null;
    cleanupKeydownListener();
    savedOpener?.focus();
  };

  watch(
    isOpen,
    async (open) => {
      if (open) {
        if (!entry) {
          entry = {
            container,
            onEscape,
            opener:
              typeof document !== "undefined" &&
              document.activeElement instanceof HTMLElement
                ? document.activeElement
                : null,
          };
          modalStack.push(entry);
          ensureKeydownListener();
        }
        await nextTick();
        if (isOpen()) {
          const start = initialFocus?.();
          if (start) start.focus({ preventScroll: true });
          else container.value?.focus();
        }
      } else {
        close();
      }
    },
    { immediate: true },
  );

  onBeforeUnmount(() => {
    close();
  });
};
