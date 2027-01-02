// SPDX-License-Identifier: GPL-3.0-or-later
// The app itself. main.ts imports this file once the texts of the page are there.
import { createApp } from "vue";
import App from "./App.vue";
import router from "./router";
import { api, onWebviewReady } from "./services/api";
import { loadControllerButtons } from "./utils/controllerButtons";
import { loadTvMode } from "./utils/tvMode";
import { loadAccentPreference } from "./utils/accentPreference";
import { loadMotionPreference } from "./utils/motionPreference";
import { startCoverAnimation } from "./utils/coverAnimation";
import { startScrollGlideTracking } from "./utils/scrollGlide";
import { startRunningGamesTracking, refreshRunningGames } from "./composables/useRunningGames";
import { loadInterfaceScale } from "./utils/interfaceScalePreference";
import { loadTextSizePreference } from "./utils/textSizePreference";
import { loadSidebarGirl } from "./utils/sidebarGirl";
import { loadStylePreference } from "./utils/stylePreference";
import { loadThemePreference } from "./utils/themePreference";
import type { createUiErrorReporter } from "./utils/uiErrorReporter";

export const startApp = (reporter: ReturnType<typeof createUiErrorReporter>): void => {
  loadMotionPreference();
  startRunningGamesTracking();
  startScrollGlideTracking();
  startCoverAnimation();
  // Before the bridge is ready the call would fall back to mock data.
  onWebviewReady(() => void refreshRunningGames(() => api.getRunningGames()));
  loadThemePreference();
  loadStylePreference();
  loadSidebarGirl();
  loadAccentPreference();
  loadTextSizePreference();
  loadInterfaceScale();
  loadTvMode();
  loadControllerButtons();

  const app = createApp(App);
  app.config.errorHandler = (error, instance, info) => {
    console.error(error);
    const component = instance?.$options;
    const name = component?.__name || component?.name || "Vue"; // i18n-ignore: for the log
    reporter.reportVue(error, `${name} / ${info}`, router.currentRoute.value.path);
  };
  app.use(router);
  app.mount("#app");
};
