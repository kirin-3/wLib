// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/whats_new_ui_check.js
// Covers the "What's new" page, the Updates card notes, the sidebar version
// link, the Settings row and the update toast, with the wlib-mock-app-* cases.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = [
    "wlib-mock-app-version",
    "wlib-mock-app-release",
    "wlib-mock-onboarding",
    "wlib-mock-settings",
    "wlib-mock-games",
    "wlib-ui-motion",
    "wlib-theme",
    "wlib-style",
    "wlib-tv-mode",
    "wlib-nav-collapsed",
  ];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  const onPageError = (err) => errors.push(String(err));
  page.on("pageerror", onPageError);

  const start = async (opts = {}) => {
    await page.evaluate((o) => {
      delete window.pywebview;
      localStorage.setItem("wlib-theme", o.theme || "dark");
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-games", "[]");
      localStorage.setItem("wlib-mock-app-version", o.version ?? "1.0.0");
      if (o.release) localStorage.setItem("wlib-mock-app-release", o.release);
      else localStorage.removeItem("wlib-mock-app-release");
      localStorage.setItem("wlib-mock-onboarding", JSON.stringify(o.onboarding ?? { status: "done" }));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ catalog_enabled: true, whats_new_seen_version: o.seen ?? "1.0.0" }));
      if (o.tv) localStorage.setItem("wlib-tv-mode", o.tv);
      else localStorage.removeItem("wlib-tv-mode");
      localStorage.setItem("wlib-nav-collapsed", o.collapsed ? "true" : "false");
      window.__opened = [];
    }, opts);
    const url = new URL(previousUrl);
    url.hash = opts.hash || "/";
    await page.goto(url.toString());
    await page.reload();
    // window.open is how the mock open_in_browser opens links.
    await page.evaluate(() => { window.__opened = []; window.open = (u) => { window.__opened.push(String(u)); return null; }; });
  };
  const seenVersion = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").whats_new_seen_version);
  const entries = () => page.getByTestId("whats-new-entry");
  const toast = () => page.getByText(/^wLib updated to /);
  const dispatch = (action) => page.evaluate(async (act) => {
    const module = await import("/src/utils/controllerActions.ts");
    module.dispatchController(act, () => {});
  }, action);

  let phase = "init";
  try {
    // 1. Page with newer releases: order, badges, Fixes collapsed, external links.
    for (const theme of ["dark", "light"]) {
      phase = `page-${theme}`;
      await page.setViewportSize({ width: 800, height: 600 });
      await start({ theme, release: "newer", hash: "/whats-new" });
      await entries().first().waitFor();
      await page.getByTestId("whats-new-not-installed").nth(1).waitFor();
      const versions = await entries().evaluateAll((els) => els.map((el) => el.dataset.version));
      // The notes of the next release can be in the folder already, so the newest version is not fixed here.
      const known = versions.indexOf("2.0.0");
      check(known >= 0 && versions.slice(known, known + 5).join() === "2.0.0,1.3.0,1.2.0,1.1.0,1.0.0", `Order: ${versions.join()}`);
      const sorted = [...versions].sort((a, b) => b.localeCompare(a, "en", { numeric: true }));
      check(versions.join() === sorted.join(), `Newest first: ${versions.join()}`);
      const newer = versions.indexOf("1.0.0");
      check(versions.includes("0.4.0") && !versions.includes("0.4.1") && !versions.includes("0.4.3"), `Hotfixes must not show: ${versions.join()}`);
      check(await page.getByTestId("whats-new-not-installed").count() === newer, "Every newer entry must be not installed");
      check(await page.getByTestId("whats-new-open-updates").count() === newer, "Newer entries need Open Updates");
      const installed = await page.getByTestId("whats-new-installed").evaluate((el) => el.closest("article")?.dataset.version);
      check(installed === "1.0.0", `Installed entry: ${installed}`);
      const open = await page.locator("details[data-testid=whats-new-fixes]").evaluateAll((els) => els.filter((d) => d.open).length);
      check(open === 0, "Fixes must start collapsed");
      const noOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth && [...document.querySelectorAll("main")].every((m) => m.scrollWidth <= m.clientWidth));
      check(noOverflow, "No horizontal overflow at 800x600");
      const contrast = await page.getByTestId("whats-new-entry").first().locator("h3").first().evaluate((el) => {
        const c = getComputedStyle(el).color;
        return c !== getComputedStyle(el.closest("article")).backgroundColor;
      });
      check(contrast, "Heading color must differ from card background");
      await entries().filter({ hasText: "Issue #90" }).locator("summary").first().click();
      await page.locator(".release-notes-md a", { hasText: "Issue #90" }).first().click();
      const opened = await page.evaluate(() => window.__opened);
      check(opened.length === 1 && opened[0] === "https://github.com/kirin-3/wLib/issues/90", `Link must open externally: ${opened}`);
      check(page.url().includes("#/whats-new"), "Link click must not navigate the app");
      await page.getByTestId("whats-new-review").click();
      const review = await page.evaluate(() => window.__opened.at(-1));
      check(review === "https://f95zone.to/threads/288927/reviews/", `Review link must open externally: ${review}`);
      check(page.url().includes("#/whats-new"), "Review link must not navigate the app");
    }

    // 2. Keyboard: Tab reaches the entry and its Fixes toggle; Enter opens it.
    phase = "keyboard";
    await start({ release: "newer", hash: "/whats-new" });
    await entries().first().waitFor();
    await entries().first().locator("h3").first().focus();
    const order = [];
    for (let i = 0; i < 8; i++) {
      await page.keyboard.press("Tab");
      order.push(await page.evaluate(() => document.activeElement?.tagName + (document.activeElement?.closest("article")?.dataset.version ? `@${document.activeElement.closest("article").dataset.version}` : "")));
      if (order.at(-1).startsWith("SUMMARY")) break;
    }
    const firstFixes = await page.locator("details[data-testid=whats-new-fixes]").first().evaluate((el) => el.closest("article")?.dataset.version);
    check(order.at(-1) === `SUMMARY@${firstFixes}`, `Tab must reach the first Fixes toggle: ${order.join(" > ")}`);
    await page.keyboard.press("Enter");
    check(await page.locator("details[data-testid=whats-new-fixes]").first().evaluate((d) => d.open), "Enter must open Fixes");
    await page.keyboard.press("Tab");
    const afterFixes = await page.evaluate(() => document.activeElement?.closest("article")?.dataset.version);
    const listed = await entries().evaluateAll((els) => els.map((el) => el.dataset.version));
    check(afterFixes === listed[listed.indexOf(firstFixes) + 1], `Tab after Fixes must reach the next entry: ${afterFixes}`);

    // 3. Controller: moves reach the Fixes toggle, A opens it.
    phase = "controller";
    await start({ release: "newer", hash: "/whats-new" });
    await entries().first().waitFor();
    await page.evaluate(async () => (await import("/src/utils/inputModality.ts")).setInputModality("controller"));
    await page.locator('[data-testid="whats-new-entry"][data-version="1.3.0"] h3').first().focus();
    let reached = "";
    for (let i = 0; i < 12 && !reached.startsWith("SUMMARY"); i++) {
      await dispatch({ type: "move", direction: "down" });
      reached = await page.evaluate(() => document.activeElement?.tagName + "@" + (document.activeElement?.closest("article")?.dataset.version ?? ""));
    }
    check(reached.startsWith("SUMMARY@1."), `Controller must reach a Fixes toggle: ${reached}`);
    await dispatch({ type: "activate" });
    check(await page.evaluate(() => document.activeElement?.closest("details")?.open === true), "A must open Fixes");

    // 4. Offline: bundled notes only, no error.
    phase = "offline";
    await start({ hash: "/whats-new" });
    await entries().first().waitFor();
    await page.waitForTimeout(300);
    const offlineVersions = await entries().evaluateAll((els) => els.map((el) => el.dataset.version));
    check(offlineVersions.includes("2.0.0") && offlineVersions.includes("1.0.0"), `Offline first entry: ${offlineVersions[0]}`);
    check(await page.getByTestId("whats-new-not-installed").count() === offlineVersions.indexOf("1.0.0"), "Offline page identifies newer bundled notes");
    check(!(await page.getByRole("alert").count()), "Offline page must not show an error");

    // 5. Updates card: notes only, See what's new opens the page.
    phase = "updates-card";
    await start({ release: "newer", hash: "/updates" });
    const notes = page.getByTestId("app-update-notes");
    await notes.waitFor();
    const notesText = await notes.textContent();
    check(notesText.includes("Collections sidebar") && !/Commits|Downloads|License/.test(notesText), `Card notes: ${notesText}`);
    await page.getByTestId("app-update-whats-new").click();
    await page.waitForURL(/#\/whats-new$/);
    await entries().first().waitFor();

    phase = "updates-card-no-notes";
    await start({ release: "patch", hash: "/updates" });
    await page.getByRole("button", { name: "Latest release" }).waitFor();
    check(!(await page.getByTestId("app-update-notes").count()), "A release without notes must show no notes box");

    // 6. Sidebar version: opens What's new when there is no update; Updates when there is.
    for (const mode of [{ collapsed: false }, { collapsed: true }, { tv: "on" }]) {
      phase = `sidebar-${JSON.stringify(mode)}`;
      await page.setViewportSize({ width: 1280, height: 820 });
      await start({ release: "current", ...mode });
      const link = page.getByTestId("sidebar-app-version");
      await link.waitFor();
      check((await link.getAttribute("href"))?.endsWith("#/whats-new"), "Version must link to What's new");
      check((await link.getAttribute("aria-label")) === "wLib v1.0.0. See what's new", `Label: ${await link.getAttribute("aria-label")}`);
      check((await link.getAttribute("title")) === "wLib v1.0.0. See what's new", "Version needs a tooltip");
      await link.focus();
      await page.keyboard.press("Enter");
      await page.waitForURL(/#\/whats-new$/);
    }
    phase = "sidebar-update";
    await start({ release: "newer" });
    const updateLink = page.getByTestId("sidebar-app-version");
    await page.waitForFunction(() => document.querySelector('[data-testid="sidebar-app-version"]')?.getAttribute("href")?.endsWith("#/updates"));
    check((await updateLink.textContent()).includes("v1.2.0"), "Update link must name the new version");

    // 7. Settings search finds the row; Open goes to the page.
    phase = "settings";
    await start({ hash: "/settings" });
    await page.locator("#settings-search-desktop").fill("release notes");
    const row = page.locator('[data-settings-row="advanced-release-notes"]');
    await row.waitFor({ state: "visible" });
    await row.getByTestId("settings-release-notes-open").click();
    await page.waitForURL(/#\/whats-new$/);

    // 8. Update toast: once after an update, never on a fresh install, after onboarding.
    phase = "toast-update";
    await start({ seen: "0.4.9" });
    await toast().waitFor();
    check((await toast().textContent()).trim() === "wLib updated to v1.0.0", "Toast text");
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").whats_new_seen_version === "1.0.0");
    await page.getByRole("button", { name: "See what's new" }).click();
    await page.waitForURL(/#\/whats-new$/);
    // Second start: no toast.
    await page.reload();
    await entries().first().waitFor();
    await page.waitForTimeout(600);
    check(!(await toast().count()), "Second start must not show the toast");

    phase = "toast-fresh-install";
    await start({ seen: "", onboarding: { status: "", step: "welcome" } });
    await page.getByTestId("onboarding-overlay").waitFor();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").whats_new_seen_version === "1.0.0");
    await page.getByRole("button", { name: "Skip setup", exact: true }).click();
    await page.waitForTimeout(600);
    check(!(await toast().count()), "Fresh install must not show the toast");
    check(await seenVersion() === "1.0.0", "Fresh install must record the version");

    phase = "toast-after-onboarding";
    await start({ seen: "0.4.9", onboarding: { status: "", step: "welcome" } });
    await page.getByTestId("onboarding-overlay").waitFor();
    await page.waitForTimeout(600);
    check(!(await toast().count()), "Toast must wait while onboarding is open");
    check(await seenVersion() === "0.4.9", "Seen version must wait for the toast");
    await page.getByRole("button", { name: "Skip setup", exact: true }).click();
    await toast().waitFor();
    check(await seenVersion() === "1.0.0", "Seen version must be saved when the toast shows");

    phase = "toast-patch-without-notes";
    await start({ version: "1.0.1", seen: "1.0.0" });
    await page.getByTestId("sidebar-app-version").waitFor();
    await page.waitForTimeout(600);
    check(!(await toast().count()), "A version without notes must not show the toast");
    check(await seenVersion() === "1.0.1", "A version without notes is still recorded");

    // 9. The notice about the New style: once after the update that brought it.
    phase = "style-notice";
    const notice = () => page.locator(".toast", { hasText: "wLib has a new look" });
    const style = () => page.evaluate(() => document.documentElement.dataset.style);
    const forget = () => page.evaluate(() => localStorage.removeItem("wlib-style"));
    await forget();
    await start({ version: "2.1.0", seen: "2.0.0" });
    await notice().waitFor();
    await notice().getByRole("button", { name: "Switch to Classic" }).click();
    check(await style() === "classic", "The button must turn Classic on");
    await notice().waitFor({ state: "detached" });
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    check(await style() === "ink", "Undo must bring the New style back");
    await page.reload();
    await page.getByTestId("sidebar-app-version").waitFor();
    await page.waitForTimeout(600);
    check(!(await notice().count()), "Second start must not show the notice");

    phase = "style-notice-not-shown";
    for (const [name, chosen, options] of [
      ["a fresh install", null, { version: "2.1.0", seen: "", onboarding: { status: "", step: "welcome" } }],
      ["a picked style", "ink", { version: "2.1.0", seen: "2.0.0" }],
      ["a later update", null, { version: "2.2.0", seen: "2.1.0" }],
    ]) {
      await forget();
      if (chosen) await page.evaluate((value) => localStorage.setItem("wlib-style", value), chosen);
      await start(options);
      if (options.onboarding) await page.getByRole("button", { name: "Skip setup", exact: true }).click();
      await page.getByTestId("sidebar-app-version").waitFor();
      await page.waitForTimeout(600);
      check(!(await notice().count()), `The notice must not show after ${name}`);
    }

    check(errors.length === 0, `Page errors: ${errors.join("; ")}`);
    return "PASS: What's new page (order, badges, Fixes, links, light/dark, 800x600, keyboard, controller, offline), Updates card notes, sidebar version link (expanded, collapsed, TV), Settings row, the update toast cases, and the notice about the New style";
  } catch (error) {
    throw new Error(`${phase}: ${error}`);
  } finally {
    page.off("pageerror", onPageError);
    await page.evaluate((prev) => {
      for (const [k, v] of prev) {
        if (v === null) localStorage.removeItem(k);
        else localStorage.setItem(k, v);
      }
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
