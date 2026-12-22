// SPDX-License-Identifier: GPL-3.0-or-later
// Run on the Vite Library page in an isolated playwright-cli session:
// playwright-cli run-code --filename tests/library_first_run_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-onboarding", "wlib-theme", "wlib-tv-mode", "wlib-interface-scale", "wlib-ui-motion"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const external = [];
  const onRequest = (request) => {
    const url = new URL(request.url());
    if (!["localhost", "127.0.0.1", "[::1]"].includes(url.hostname) && !url.protocol.startsWith("data")) external.push(url.href);
  };
  page.on("request", onRequest);
  const allSites = ["f95", "lc", "dlsite", "vndb", "ryuugames", "steam", "itch", "animesharing"];
  const done = { status: "done", step: "import", catalog_held: false, release_calls: 0, profile: "", intro: false, finish_failures: 0, finish_calls: 0 };
  const start = async (opts) => {
    await page.evaluate((opts) => {
      localStorage.setItem("wlib-theme", opts.theme || "dark");
      localStorage.setItem("wlib-tv-mode", opts.tv || "off");
      localStorage.setItem("wlib-interface-scale", String(opts.scale || 100));
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-games", JSON.stringify(opts.games ?? []));
      localStorage.setItem("wlib-mock-settings", JSON.stringify(opts.settings));
      localStorage.setItem("wlib-mock-onboarding", JSON.stringify(opts.onboarding));
    }, { onboarding: done, ...opts });
    const url = new URL(previousUrl);
    url.hash = "/";
    await page.goto(url.toString());
    await page.reload();
  };
  const panel = () => page.getByRole("region", { name: "Add your games" });
  const localList = () => page.getByRole("list", { name: "Other ways to add games" });
  const optionalList = () => page.getByRole("list", { name: "Optional site integrations" });
  const labels = (list) => list.locator(".library-first-run-option-label").allInnerTexts();
  const dispatch = (action) => page.evaluate(async (act) => {
    const modUrl = performance.getEntriesByType("resource").map((x) => x.name).find((x) => /\/src\/utils\/controllerActions\.ts/.test(x));
    (await import(modUrl)).dispatchController(act, () => {});
  }, action);
  const focusedText = () => page.evaluate(() => document.activeElement?.textContent?.replace(/\s+/g, " ").trim() ?? "");

  let phase = "init";
  let failedLoad;
  try {
    await page.setViewportSize({ width: 1280, height: 820 });

    phase = "local only, every site off, catalog off";
    await start({ settings: { local_only: true, catalog_enabled: false, sources_off: allSites, lc_enabled: false } });
    await panel().waitFor();
    const text = await panel().innerText();
    check(text.includes("manages and launches your adult games") && text.includes("Any other game is welcome too."), "lead names an adult game manager and launcher for any game");
    check(text.includes("You do not need a site account or the browser extension."), "local start note");
    check(JSON.stringify(await labels(localList())) === JSON.stringify(["Add one game", "Import from another app"]), `local actions: ${await labels(localList())}`);
    check(JSON.stringify(await labels(optionalList())) === JSON.stringify(["Browser extension"]), `optional actions without catalog: ${await labels(optionalList())}`);
    check((await optionalList().innerText()).includes("F95Zone, LewdCorner, DLsite, VNDB, Ryuugames and Steam"), "extension names both forums with the other sites");
    const primary = page.getByRole("button", { name: "Import a folder of games" });
    check(await primary.evaluate((el) => el.hasAttribute("data-controller-primary")), "folder import is the controller primary");
    const order = await page.evaluate(() => {
      const nodes = [...document.querySelectorAll(".library-first-run-primary, .library-first-run-list")];
      return nodes.map((el) => el.className);
    });
    check(order[0].includes("library-first-run-primary"), "folder import leads");

    // Folder import and Add game open without a site prompt.
    await primary.click();
    const importDialog = page.getByRole("dialog").filter({ hasText: /Import/ }).first();
    await importDialog.waitFor();
    check(!(await importDialog.innerText()).match(/log in|sign in|account/i), "folder import asks for no site");
    await page.keyboard.press("Escape");
    await importDialog.waitFor({ state: "hidden" });
    await localList().getByRole("button", { name: /Add one game/ }).click();
    const addDialog = page.getByRole("dialog").filter({ hasText: /Add game/ }).first();
    await addDialog.waitFor();
    check(!(await addDialog.innerText()).match(/log in|sign in/i), "Add game asks for no site");
    await page.keyboard.press("Escape");
    await addDialog.waitFor({ state: "hidden" });

    phase = "controller reach";
    await primary.focus();
    const reached = [];
    for (let i = 0; i < 5; i++) {
      await dispatch({ type: "move", direction: "down" });
      reached.push(await focusedText());
    }
    for (const label of ["Add one game", "Import from another app", "Browser extension"])
      check(reached.some((textValue) => textValue.startsWith(label)), `controller reaches ${label}: ${reached.join(" | ")}`);
    await page.getByRole("button", { name: /^Browser extension/ }).focus();
    await dispatch({ type: "activate" });
    await page.waitForURL(/#\/extension/);

    phase = "save a local game with no accounts or catalog";
    await start({ settings: { local_only: true, catalog_enabled: false, sources_off: allSites, lc_enabled: false } });
    await localList().getByRole("button", { name: /Add one game/ }).click();
    await addDialog.locator("#add-game-title").fill("My local game");
    await addDialog.locator("#add-game-ownership").selectOption("owned");
    await addDialog.getByRole("button", { name: "Save to library" }).click();
    await addDialog.waitFor({ state: "hidden" });
    await page.locator("[data-game-id]").filter({ hasText: "My local game" }).first().waitFor();
    check(!(await panel().count()), "The first saved game must replace the empty panel");

    phase = "setup hands off to an empty library";
    await start({ settings: { catalog_enabled: true }, onboarding: { status: "", step: "catalog" } });
    await page.locator("label:has(#onboarding-catalog-enabled)").click();
    await page.getByTestId("onboarding-next").click();
    await page.getByTestId("onboarding-action-empty").click();
    await panel().waitFor();
    check(!(await optionalList().getByRole("button", { name: /Browse the catalog/ }).count()), "The empty library must honor a catalog turned off during setup");
    await localList().getByRole("button", { name: /Import from another app/ }).click();
    await page.waitForURL(/#\/import-export#external/);
    await page.locator(".backup-tab-active").filter({ hasText: "From another app" }).waitFor();

    phase = "catalog on";
    await start({ settings: { catalog_enabled: true, lc_enabled: true } });
    await panel().waitFor();
    check(JSON.stringify(await labels(optionalList())) === JSON.stringify(["Browser extension", "Browse the catalog"]), `optional actions with catalog: ${await labels(optionalList())}`);
    await optionalList().getByRole("button", { name: /Browse the catalog/ }).click();
    await page.waitForURL(/#\/discover/);

    phase = "light theme, TV mode, 150 % scale";
    await start({ theme: "light", tv: "on", scale: 150, settings: { catalog_enabled: true } });
    await panel().waitFor();
    check(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), "no side scroll at 150 %");
    const headingColor = await page.locator(".library-first-run-group").evaluate((el) => getComputedStyle(el).color);
    check(headingColor !== "rgba(0, 0, 0, 0)", "optional heading is visible in light theme");

    phase = "filtered list";
    await start({ settings: { catalog_enabled: false }, games: [{ id: 1, title: "Example 1", exe_path: "/mock/game" }] });
    await page.locator('[data-game-id="1"]').waitFor();
    await page.getByRole("textbox", { name: "Search games", exact: true }).fill("absent");
    await page.locator(".library-no-results").waitFor();
    check(await panel().count() === 0, "a filtered list shows no first-run panel");

    phase = "failed load";
    failedLoad = await page.addInitScript(() => {
      window.pywebview = { api: { get_games: async () => { throw new Error("Database is locked"); } } };
    });
    await start({ settings: { catalog_enabled: false } });
    await page.getByRole("alert").filter({ hasText: /Retry/ }).waitFor();
    check(await panel().count() === 0, "a failed load shows no first-run panel");

    check(external.length === 0, `no requests left the computer: ${external.join(", ")}`);
    return "PASS: local-only start with every site off, folder import first, title-only save, setup handoff and other-app import, optional extension with both forums and the other sites, catalog only while on, controller reach, light/TV/150 %, filtered and failed-load states";
  } catch (error) {
    throw new Error(`${phase}: ${error.message}`);
  } finally {
    page.off("request", onRequest);
    // An init script runs on every later load of this page: remove it, or the
    // next check in the session gets the locked database.
    await failedLoad?.dispose();
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.evaluate((entries) => {
      delete window.pywebview;
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.reload();
  }
}
