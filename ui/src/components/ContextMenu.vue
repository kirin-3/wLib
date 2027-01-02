<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script lang="ts">
export interface ContextMenuItem {
  id: string;
  label: string;
  disabled?: boolean;
  /** Draws a separator line above this item. */
  separatorBefore?: boolean;
}
</script>

<script setup lang="ts">
// An actions menu at the pointer or under its trigger, used by the Discover
// cards and the Discover preview. The parent mounts it with v-if and unmounts it on `close`. It looks
// like the Library game menu (.game-context-menu in style.css). Controller up,
// down, A and B work through the `role="menu"` overlay handling in
// spatialFocus.ts and controllerActions.ts. `data-controller-select` lets a
// controller reach the menu while it is open above a dialog.
import { nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef } from "vue";
import { t } from "../i18n";
import { followGlide } from "../utils/scrollGlide";
import { toCssPx } from "../utils/interfaceScalePreference";
import { initialMenuIndex, menuKeyAction } from "../utils/menuKeyboard";

const props = defineProps<{
  title: string;
  items: ContextMenuItem[];
  /** Where the menu opens, in viewport pixels (as from clientX or getBoundingClientRect). */
  x: number;
  y: number;
  /** The element that opened the menu; focus goes back to it when it is still shown. */
  trigger: HTMLElement | null;
  /** Where focus goes back when the trigger is gone (a virtualized card that re-rendered). */
  fallbackFocus?: (() => HTMLElement | null | undefined) | undefined;
}>();
const emit = defineEmits<{ select: [id: string]; close: [] }>();

const EDGE = 8;
const menu = useTemplateRef<HTMLElement>("menu");
const left = ref(props.x);
const top = ref(props.y);
let itemRefs: HTMLButtonElement[] = [];
const setItemRef = (el: unknown, index: number) => {
  if (el instanceof HTMLButtonElement) itemRefs[index] = el;
};
const disabledFlags = () => props.items.map((item) => !!item.disabled);
let closed = false;

function close(returnFocus: boolean): void {
  if (closed) return;
  closed = true;
  if (returnFocus) {
    const target = props.trigger?.isConnected ? props.trigger : props.fallbackFocus?.();
    target?.focus({ preventScroll: true });
  }
  emit("close");
}

// The parent reads its menu state in `select`, so it comes before `close`.
// Focus returns to the trigger; an action that opens a dialog moves it on.
function choose(item: ContextMenuItem): void {
  if (item.disabled || closed) return;
  emit("select", item.id);
  close(true);
}

function onKeydown(event: KeyboardEvent): void {
  const current = itemRefs.indexOf(document.activeElement as HTMLButtonElement);
  const action = menuKeyAction(event.key, current, disabledFlags());
  if (!action) return;
  if (action.type === "close") {
    if (action.returnFocus) { event.preventDefault(); event.stopPropagation(); }
    close(action.returnFocus);
    return;
  }
  event.preventDefault();
  itemRefs[action.index]?.focus();
}

const onOutsidePointer = (event: Event) => {
  if (event.target instanceof Node && menu.value?.contains(event.target)) return;
  close(false);
};
// A scroll closes the menu only when the element that opened it moved on
// screen. A virtualized list can change its scroll position without moving
// anything visible (scroll anchoring after it re-windows); that must not close
// the menu the user just opened.
const MOVE_TOLERANCE = 2;
let anchor: { left: number; top: number } | null = null;
// The list can still glide after the wheel when the menu opens.
const restOfGlide = followGlide();
const shownTrigger = (): HTMLElement | null =>
  (props.trigger?.isConnected ? props.trigger : props.fallbackFocus?.()) ?? null;
const onScroll = (event: Event) => {
  if (event.target instanceof Node && menu.value?.contains(event.target)) return;
  const element = shownTrigger();
  if (anchor && element) {
    const rect = element.getBoundingClientRect();
    const gliding = restOfGlide();
    if (gliding) anchor = { left: rect.left, top: rect.top };
    if (gliding || (Math.abs(rect.left - anchor.left) <= MOVE_TOLERANCE && Math.abs(rect.top - anchor.top) <= MOVE_TOLERANCE)) return;
  }
  close(false);
};
const onResize = () => close(false);

onMounted(async () => {
  const opener = shownTrigger()?.getBoundingClientRect();
  anchor = opener ? { left: opener.left, top: opener.top } : null;
  document.addEventListener("pointerdown", onOutsidePointer, true);
  document.addEventListener("scroll", onScroll, true);
  window.addEventListener("resize", onResize);
  await nextTick();
  const element = menu.value;
  if (!element) return;
  // Rectangles and the window size are viewport pixels; the style converts.
  const rect = element.getBoundingClientRect();
  left.value = Math.max(EDGE, Math.min(props.x, window.innerWidth - rect.width - EDGE));
  top.value = Math.max(EDGE, Math.min(props.y, window.innerHeight - rect.height - EDGE));
  const index = initialMenuIndex(disabledFlags());
  if (index >= 0) itemRefs[index]?.focus({ preventScroll: true });
});
onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onOutsidePointer, true);
  document.removeEventListener("scroll", onScroll, true);
  window.removeEventListener("resize", onResize);
});
</script>

<template>
  <Teleport to="body">
    <div
      ref="menu"
      role="menu"
      data-controller-select
      :aria-label="t('frame.context_menu.actions', { title })"
      class="game-context-menu"
      :style="{ left: `${toCssPx(left)}px`, top: `${toCssPx(top)}px` }"
      @click.stop
      @contextmenu.prevent
      @keydown="onKeydown"
    >
      <p class="truncate px-2 py-1 text-xs font-bold" :title="title" aria-hidden="true">{{ title }}</p>
      <template v-for="(item, index) in items" :key="item.id">
        <div v-if="index === 0 || item.separatorBefore" role="separator" class="context-sep" />
        <button
          :ref="(el) => setItemRef(el, index)"
          type="button"
          role="menuitem"
          :disabled="item.disabled"
          :data-menu-item="item.id"
          @click="choose(item)"
        >
          {{ item.label }}
        </button>
      </template>
    </div>
  </Teleport>
</template>
