// SPDX-License-Identifier: GPL-3.0-or-later
import { ref } from "vue";

export const SIDEBAR_GIRL_STORAGE_KEY = "wlib-sidebar-girl";

/** The girl of wlib.app at the bottom of the sidebar, in the New style. Off until the user turns her on. */
export const sidebarGirl = ref(false);

export const setSidebarGirl = (shown: boolean): void => {
  sidebarGirl.value = shown;
  try {
    if (shown) localStorage.setItem(SIDEBAR_GIRL_STORAGE_KEY, "on");
    else localStorage.removeItem(SIDEBAR_GIRL_STORAGE_KEY);
  } catch (error) {
    console.warn("Failed to write the sidebar girl preference", error);
  }
};

export const loadSidebarGirl = (): void => {
  try {
    sidebarGirl.value = localStorage.getItem(SIDEBAR_GIRL_STORAGE_KEY) === "on";
  } catch (error) {
    console.warn("Failed to read the sidebar girl preference", error);
  }
};
