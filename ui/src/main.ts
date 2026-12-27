// SPDX-License-Identifier: GPL-3.0-or-later
import { createApp } from "vue";
import "@fontsource-variable/inter";
import "./fonts.css";
import "./style.css";
import "./styleInk.css";
import App from "./App.vue";
import router from "./router";
import { api, onWebviewReady } from "./services/api";
import { loadControllerButtons } from "./utils/controllerButtons";
import { loadTvMode } from "./utils/tvMode";
import { loadAccentPreference } from "./utils/accentPreference";
import { loadMotionPreference } from "./utils/motionPreference";
import { startCoverAnimation } from "./utils/coverAnimation";
import { startRunningGamesTracking, refreshRunningGames } from "./composables/useRunningGames";
import { loadInterfaceScale } from "./utils/interfaceScalePreference";
import { loadTextSizePreference } from "./utils/textSizePreference";
import { loadSidebarGirl } from "./utils/sidebarGirl";
import { loadStylePreference } from "./utils/stylePreference";
import { applySystemFonts } from "./utils/systemFonts";
import { loadThemePreference } from "./utils/themePreference";
import { createUiErrorReporter } from "./utils/uiErrorReporter";

const reporter = createUiErrorReporter();
window.addEventListener("error", (event) => {
  reporter.reportWindow(event, router.currentRoute.value.path);
});
window.addEventListener("unhandledrejection", (event) => {
  reporter.reportRejection(event, router.currentRoute.value.path);
});
onWebviewReady(() => reporter.connect((report) => api.logUiError(report)));

loadMotionPreference();
startRunningGamesTracking();
startCoverAnimation();
// Before the bridge is ready the call would fall back to mock data.
onWebviewReady(() => void refreshRunningGames(() => api.getRunningGames()));
loadThemePreference();
loadStylePreference();
applySystemFonts();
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
  const name = component?.__name || component?.name || "Vue";
  reporter.reportVue(error, `${name} / ${info}`, router.currentRoute.value.path);
};
app.use(router);
app.mount("#app");
