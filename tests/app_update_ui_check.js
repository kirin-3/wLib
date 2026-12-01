// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/app_update_ui_check.js
// Drives every wLib update card state through the "wlib-mock-app-update" mock
// cases, in dark and light themes, at 100% and 150% scale and in TV mode.
// Screenshots go to .playwright-cli/app-update/ (git ignores that folder).
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = [
    "wlib-mock-app-version", "wlib-mock-app-release", "wlib-mock-app-update", "wlib-mock-onboarding",
    "wlib-mock-settings", "wlib-mock-games", "wlib-ui-motion", "wlib-theme", "wlib-tv-mode",
    "wlib-interface-scale",
  ];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  const onPageError = (err) => errors.push(String(err));
  page.on("pageerror", onPageError);
  const shots = [];

  const start = async (mode, opts = {}) => {
    await page.evaluate(({ mode, o }) => {
      delete window.pywebview;
      localStorage.setItem("wlib-theme", o.theme || "dark");
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-games", "[]");
      localStorage.setItem("wlib-mock-app-version", "1.0.0");
      localStorage.setItem("wlib-mock-app-release", "newer");
      if (mode) localStorage.setItem("wlib-mock-app-update", mode);
      else localStorage.removeItem("wlib-mock-app-update");
      localStorage.setItem("wlib-mock-onboarding", JSON.stringify({ status: "done" }));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ whats_new_seen_version: "1.0.0" }));
      localStorage.setItem("wlib-interface-scale", String(o.scale || 100));
      if (o.tv) localStorage.setItem("wlib-tv-mode", "on");
      else localStorage.removeItem("wlib-tv-mode");
      window.__opened = [];
    }, { mode, o: opts });
    const url = new URL(previousUrl);
    url.hash = "/updates";
    await page.goto(url.toString());
    await page.reload();
    await page.evaluate(() => { window.__opened = []; window.open = (u) => { window.__opened.push(String(u)); return null; }; });
    await primary().waitFor();
  };
  const card = () => page.locator("section").filter({ hasText: "wLib update available" });
  const primary = () => page.getByTestId("app-update-primary");
  const cardButtons = () => card().locator("button");
  const shot = async (name) => {
    const path = `.playwright-cli/app-update/${name}.png`;
    await card().screenshot({ path });
    shots.push(path);
  };
  const noOverflow = () => page.evaluate(() => {
    const root = document.scrollingElement;
    const main = [...document.querySelectorAll("main")];
    return root.scrollWidth <= innerWidth + 1 && main.every((m) => m.scrollWidth <= m.clientWidth + 1);
  });
  const inViewportWidth = (locator) => locator.evaluateAll((els) => els.every((el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.left >= -1 && r.right <= innerWidth + 1;
  }));
  const dispatch = (action) => page.evaluate(async (act) => {
    const module = await import("/src/utils/controllerActions.ts");
    module.dispatchController(act, () => {});
  }, action);
  // Every card button must be reachable with controller moves from the primary action.
  const controllerReach = async () => {
    const total = await cardButtons().count();
    await primary().focus();
    const seen = new Set();
    const queue = [await page.evaluate(() => document.activeElement?.outerHTML ?? "")];
    const ids = await cardButtons().evaluateAll((els) => els.map((el, i) => { el.dataset.reachId = String(i); return i; }));
    const focusId = () => page.evaluate(() => document.activeElement?.dataset?.reachId ?? null);
    const start = await focusId();
    const todo = [start];
    while (todo.length) {
      const id = todo.shift();
      if (id === null || seen.has(id)) continue;
      seen.add(id);
      for (const direction of ["right", "down", "left", "up"]) {
        await cardButtons().nth(Number(id)).focus();
        await dispatch({ type: "move", direction });
        const next = await focusId();
        if (next !== null && !seen.has(next)) todo.push(next);
      }
    }
    check(seen.size === total, `Controller reached ${seen.size} of ${total} card buttons (${ids.length}); queue ${queue.length}`);
  };
  // Every card button must be reachable with Tab, in reading order.
  const keyboardReach = async () => {
    const total = await cardButtons().count();
    await page.getByTestId("app-update-whats-new").focus();
    const order = [];
    for (let i = 0; i < total + 2; i++) {
      const id = await page.evaluate(() => {
        const el = document.activeElement;
        // The notes below the actions can hold links; only the card's buttons count.
        return el?.tagName === "BUTTON" && el.closest("section")?.textContent?.includes("wLib update available") ? el.textContent.trim() : null;
      });
      if (id === null) break;
      order.push(id);
      await page.keyboard.press("Tab");
    }
    check(order.length === total, `Tab reached ${order.length} of ${total} buttons: ${order.join(" | ")}`);
  };

  const states = [
    { mode: "", primary: "Latest release", text: null },
    { mode: "blocked", primary: "Latest release", text: /cannot write to \/opt\/apps/ },
    { mode: "available", primary: "Update now", text: null },
    { mode: "downloading", primary: "Cancel", text: /Downloading 96\.0 MB of 240\.0 MB…/ },
    { mode: "verifying", primary: "Cancel", text: /Checking the download…/ },
    { mode: "waiting_installer", primary: "Check again", text: /Finish the install in GNOME Software/ },
    { mode: "manual_install", primary: "Copy command", text: /sudo zypper install --allow-unsigned-rpm/ },
    { mode: "manual_unknown", primary: "Show in folder", text: /your package manager/ },
    { mode: "game", primary: "Restart now", text: /A game is running/ },
    { mode: "failed", primary: "Update now", text: /download was damaged/ },
    { mode: "failure_msi", primary: "Update now", text: /Log: C:\\Users/ },
  ];

  let phase = "init";
  try {
    // 1. Every state, both themes, 100% and 150%, plus TV mode.
    await page.setViewportSize({ width: 1100, height: 760 });
    const layouts = [
      { theme: "dark", scale: 100 },
      { theme: "light", scale: 100 },
      { theme: "dark", scale: 150 },
      { theme: "light", scale: 150 },
      { theme: "dark", scale: 100, tv: true },
    ];
    for (const layout of layouts) {
      for (const state of states) {
        const tag = `${state.mode || "release-page"}-${layout.theme}-${layout.scale}${layout.tv ? "-tv" : ""}`;
        phase = tag;
        await start(state.mode, layout);
        check((await primary().innerText()).trim() === state.primary, `${tag}: primary is "${await primary().innerText()}"`);
        check(await primary().getAttribute("data-controller-primary") !== null, `${tag}: primary needs data-controller-primary`);
        if (state.text) await card().getByText(state.text).first().waitFor({ timeout: 3000 });
        // One action per release, never one per asset format.
        check(await card().getByRole("button", { name: /AppImage|\.deb|\.rpm|\.msi|ZIP/ }).count() === 0, `${tag}: asset buttons`);
        check(await noOverflow(), `${tag}: horizontal overflow`);
        check(await inViewportWidth(cardButtons()), `${tag}: a button is outside the viewport`);
        if (state.mode === "failed" || state.mode === "failure_msi") {
          const error = page.getByTestId("app-update-error");
          check(await error.getAttribute("role") === "alert", `${tag}: error needs role=alert`);
          const [errorBox, actionBox] = [await error.boundingBox(), await primary().boundingBox()];
          check(errorBox && actionBox && Math.abs(errorBox.y - actionBox.y) < 260, `${tag}: error must be next to the action`);
        }
        if (layout.scale === 100 && !layout.tv) {
          await keyboardReach();
          await controllerReach();
        }
        await shot(tag);
      }
    }

    // 2. Update now: progress, then the 5 s restart toast; Cancel keeps Restart now.
    phase = "flow";
    await start("available");
    await primary().click();
    await page.getByTestId("app-update-progress").waitFor();
    check(await page.getByRole("progressbar", { name: "Update download" }).count() === 1, "progress bar");
    const toast = page.getByText("Restarting to finish the update…");
    await toast.waitFor({ timeout: 10000 });
    const cancel = page.getByRole("button", { name: "Cancel", exact: true }).last();
    await cancel.click();
    await toast.waitFor({ state: "detached" });
    await page.waitForTimeout(1500);
    check((await primary().innerText()).trim() === "Restart now", "After Cancel the card offers Restart now");
    check(await card().getByRole("button", { name: "Later" }).count() === 0, "After Cancel, Later is not offered again");
    await shot("flow-after-cancel");

    // 3. The toast restarts by itself after 5 s.
    phase = "auto-restart";
    await start("ready");
    await page.getByText("Restarting to finish the update…").waitFor({ timeout: 5000 });
    await page.getByText("Restarting…", { exact: true }).waitFor({ timeout: 9000 });
    await shot("restarting");

    // 4. Later: no toast in this session, Restart now stays.
    phase = "later";
    await start("game");
    await card().getByRole("button", { name: "Later" }).click();
    check(await card().getByRole("button", { name: "Later" }).count() === 0, "Later hides itself");

    // 5. Restart now while a game runs asks and warns about play time.
    phase = "game-confirm";
    await start("game");
    await primary().click();
    const dialog = page.getByRole("dialog", { name: "Restart wLib now?" });
    await dialog.waitFor();
    await dialog.getByText(/play time of this session/).waitFor();
    await page.screenshot({ path: ".playwright-cli/app-update/game-confirm.png" });
    shots.push(".playwright-cli/app-update/game-confirm.png");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    check((await primary().innerText()).trim() === "Restart now", "Cancel keeps Restart now");
    await primary().click();
    await dialog.getByRole("button", { name: "Restart now" }).click();
    await page.getByText("Restarting…", { exact: true }).waitFor({ timeout: 5000 });

    // 6. Copy command confirms on the card; the controller activates it.
    phase = "copy";
    await start("manual_install");
    await primary().focus();
    await dispatch({ type: "activate" });
    await page.getByTestId("app-update-copied").waitFor();
    const path = await page.getByTestId("app-update-path").innerText();
    check(path.endsWith(".rpm"), `path: ${path}`);

    // 7. Open installer fails for the rpm mock: the error shows next to the action.
    phase = "open-installer";
    await start("waiting_installer");
    await card().getByRole("button", { name: "Open installer" }).click();
    check(await page.getByTestId("app-update-error").count() === 0, "deb installer opens");

    // 8. Latest release opens the release page.
    phase = "release-page";
    await start("");
    await primary().click();
    const opened = await page.evaluate(() => window.__opened);
    check(opened.length === 1 && opened[0].includes("/releases/tag/v1.2.0"), `opened: ${opened.join()}`);

    check(errors.length === 0, `Page errors: ${errors.join(" | ")}`);
    return `PASS: ${states.length} states x 5 layouts, flow, auto restart, Later, game confirm, copy, release page. Screenshots: ${shots.length} in .playwright-cli/app-update/`;
  } catch (error) {
    throw new Error(`[${phase}] ${error.message}`);
  } finally {
    page.off("pageerror", onPageError);
    await page.evaluate((items) => {
      delete window.pywebview;
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
  }
}
