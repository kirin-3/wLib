// SPDX-License-Identifier: GPL-3.0-or-later
// Desktop drops: App.vue listens for `wlib-native-drop` and sends each drop to
// the dialog that is open, or to Library. Library registers itself as the host
// while it is mounted. A refused drop shows why and leaves every draft as is.
import { onBeforeUnmount, onMounted, shallowRef, watch } from "vue";
import { api } from "../services/api";
import { notify } from "../utils/toast";
import {
  NATIVE_DROP_EVENT,
  DROP_MESSAGES,
  carriesFiles,
  createTokenGuard,
  readDropDetail,
  routeDrop,
  type DropSurface,
  type NativeDropDetail,
  type NativeDropTarget,
} from "../utils/nativeDrop";
import { useEventListener } from "./useEventListener";

export interface DropUse {
  current: () => boolean;
  use: NativeDropTarget;
  gameId?: number | undefined;
}

export interface NativeDropHost {
  /** What the host shows now. */
  surface: () => DropSurface;
  /** Use the drop for the route `surface()` allowed. */
  handle: (route: DropUse, detail: NativeDropDetail) => Promise<void>;
}

const libraryHost = shallowRef<NativeDropHost | null>(null);

/** Library takes drops while it is mounted. */
export function useLibraryDropHost(host: NativeDropHost): void {
  onMounted(() => { libraryHost.value = host; });
  onBeforeUnmount(() => { if (libraryHost.value === host) libraryHost.value = null; });
}

/** Visible modal dialogs (`aria-modal`), to tell when another one covers a surface. */
export function openModalCount(): number {
  return Array.from(document.querySelectorAll<HTMLElement>('[aria-modal="true"]')).filter(
    (element) => element.getClientRects().length > 0,
  ).length;
}

export interface AppDropHandler {
  /** A surface App.vue owns (an open global dialog), else null for Library. */
  surface: () => DropSurface | null;
  /** Handle a drop in the already open installer. */
  handle: (route: DropUse, detail: NativeDropDetail) => Promise<void>;
}

/** Show why a drop was not used and forget its token. */
export function refuseDrop(detail: NativeDropDetail, message: string): void {
  notify(message, "error");
  if (detail.token) void api.discardNativeDrop(detail.token).catch(() => undefined);
}

export function useNativeDropListener(app: AppDropHandler): void {
  const firstTime = createTokenGuard();
  const surfaceNow = (): DropSurface => app.surface() ?? libraryHost.value?.surface() ?? { kind: "elsewhere" };
  const surfaceKey = () => {
    const surface = surfaceNow();
    return surface.kind === "game_editor" ? `game:${surface.gameId}` : surface.kind;
  };
  let revision = 0;
  let changedAt = Date.now();
  let pending = false;
  // Even a close and immediate reopen of the same dialog is a new draft.
  watch([libraryHost, surfaceKey], () => {
    revision++;
    changedAt = Date.now();
  }, { flush: "sync" });
  onBeforeUnmount(() => { revision++; });

  const onNativeDrop = async (event: Event) => {
    const detail = readDropDetail((event as CustomEvent<unknown>).detail);
    if (!detail || !firstTime(detail.token)) return;
    if (pending || (detail.dropped_at !== undefined && detail.dropped_at < changedAt)) {
      refuseDrop(detail, DROP_MESSAGES.busy);
      return;
    }
    const surface = surfaceNow();
    const route = routeDrop(detail, surface);
    if ("reject" in route) {
      refuseDrop(detail, route.reject);
      return;
    }
    const key = surfaceKey();
    const started = revision;
    const target = { ...route, current: () => started === revision && surfaceKey() === key };
    pending = true;
    try {
      if (route.use === "install_archive") await app.handle(target, detail);
      else if (libraryHost.value) await libraryHost.value.handle(target, detail);
      else refuseDrop(detail, "Open Library, then drop the item again.");
    } catch (error) {
      console.error("Failed to use a dropped item", error);
      refuseDrop(detail, "wLib could not use the dropped item. Use the Browse button instead.");
    } finally {
      pending = false;
    }
  };
  useEventListener(window, NATIVE_DROP_EVENT, (event: Event) => { void onNativeDrop(event); });

  // The desktop app takes file drags before the page sees them. A normal
  // browser would open a dropped file in place of wLib: stop that.
  const stopFileDrag = (event: DragEvent) => {
    if (!carriesFiles(event.dataTransfer?.types)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "none";
  };
  useEventListener(window, "dragover", stopFileDrag);
  useEventListener(window, "drop", (event: DragEvent) => {
    if (!carriesFiles(event.dataTransfer?.types)) return;
    event.preventDefault();
    notify("Drop files on the wLib desktop app, or use the Browse buttons.", "info");
  });
}

/** Use a drop for its target; a refusal shows its reason. Returns the answer when it worked. */
export async function takeDropFor(detail: NativeDropDetail, route: DropUse) {
  const result = await api.useNativeDrop(detail.token, route.use, route.gameId ?? null);
  if (!result?.success) {
    notify(result?.error || "wLib could not use the dropped item.", "error");
    return null;
  }
  // Several images went to the game they were dropped on, whatever shows now.
  if (result.kind === "screenshots") return result;
  if (!route.current()) {
    if (result.stage_id) void api.discardDroppedCover(result.stage_id).catch(() => undefined);
    notify("The drop target changed. Drop the item again.", "error");
    return null;
  }
  return result;
}
