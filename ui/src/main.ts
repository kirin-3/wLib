// SPDX-License-Identifier: GPL-3.0-or-later
// The first step of the page: the styles, the error reporter and the texts of its
// language. Only then the app itself loads (startApp.ts), so every other module can
// use `t()` from its first line on, and the first text is in the right language.
import "@fontsource-variable/inter";
import "./fonts.css";
import "./style.css";
import "./styleInk.css";
import { pageLanguage } from "./i18n";
import { startLanguage } from "./i18n/start";
import type { Texts } from "./i18n";
import { callBridge, onWebviewReady } from "./services/webviewReady";
import { holdBackendEvents } from "./utils/earlyEvents";
import { applySystemFonts } from "./utils/systemFonts";
import { createUiErrorReporter } from "./utils/uiErrorReporter";

const releaseEvents = holdBackendEvents(window);
const reporter = createUiErrorReporter();
const route = (): string => location.hash.slice(1).split("?", 1)[0] || "/";
window.addEventListener("error", (event) => reporter.reportWindow(event, route()));
window.addEventListener("unhandledrejection", (event) => reporter.reportRejection(event, route()));
onWebviewReady(() => reporter.connect((report) => callBridge("log_ui_error", report)));

// English is part of this file. Each other language is a file of its own.
const files = import.meta.glob<Texts>(["../../locales/*.json", "!../../locales/en.json"], { import: "default" });

const triedTexts = async (): Promise<Texts> => {
  await new Promise<void>(onWebviewReady);
  const answer = await callBridge("get_translation_texts") as { texts?: Texts } | undefined;
  if (!answer?.texts) throw new Error("The backend has no texts of a translation file");
  return answer.texts;
};
// The mock app has no backend: its UI checks put the texts of a language here.
const mockTexts = import.meta.env.DEV && !window.pywebview ? localStorage.getItem("wlib-mock-language-texts") : null;
const mocked = (): Promise<Texts> => Promise.resolve(JSON.parse(mockTexts ?? "{}") as Texts);

const start = async (): Promise<void> => {
  document.documentElement.lang = await startLanguage(location.search, {
    own: mockTexts ? mocked : (code) => files[`../../locales/${code}.json`]?.() ?? null,
    tried: mockTexts ? mocked : triedTexts,
    report: (error) => {
      console.error("Could not load the language of the page", error);
      reporter.reportVue(error, "language", route());
    },
  });
  applySystemFonts(pageLanguage());
  const { startApp } = await import("./startApp");
  startApp(reporter);
  releaseEvents();
};
void start();
