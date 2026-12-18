// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/onboarding_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = [
    "wlib-mock-onboarding",
    "wlib-mock-settings",
    "wlib-mock-games",
    "wlib-mock-catalog-installed",
    "wlib-mock-save-settings-fail",
    "wlib-mock-ownership-review",
    "wlib-mock-ownership-review-dismissed",
    "wlib-ui-motion",
    "wlib-theme",
    "wlib-tv-mode",
    "wlib-text-size",
    "wlib-interface-scale",
  ];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  const onPageError = (err) => errors.push(String(err));
  page.on("pageerror", onPageError);

  const overlay = () => page.getByTestId("onboarding-overlay");
  const dialog = () => overlay().getByRole("dialog");
  const heading = (name) => page.getByRole("heading", { name, exact: true });
  const store = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-onboarding") || "{}"));
  const settings = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}"));
  const announcer = async () => (await page.getByTestId("onboarding-announcer").textContent())?.trim();
  const sw = (name) => dialog().getByRole("switch", { name, exact: true });
  const toggle = (id) => dialog().locator(`label:has(#${id})`).click();
  const waitFor = async (probe, message, tries = 40) => {
    for (let i = 0; i < tries; i++) {
      if (await probe()) return;
      await page.waitForTimeout(50);
    }
    check(false, message);
  };

  const startFresh = async (extra = {}) => {
    await page.evaluate((opts) => {
      delete window.pywebview;
      localStorage.setItem("wlib-theme", opts.theme || "dark");
      localStorage.setItem("wlib-ui-motion", opts.motion ?? "off");
      localStorage.setItem("wlib-tv-mode", opts.tv || "off");
      localStorage.setItem("wlib-text-size", opts.textSize || "default");
      localStorage.setItem("wlib-interface-scale", String(opts.scale || 100));
      localStorage.setItem("wlib-mock-games", JSON.stringify(opts.games ?? []));
      localStorage.setItem("wlib-mock-settings", JSON.stringify(opts.settings ?? { catalog_enabled: true, lc_enabled: false }));
      localStorage.removeItem("wlib-mock-save-settings-fail");
      if (opts.catalogInstalled === false) localStorage.setItem("wlib-mock-catalog-installed", "0");
      else localStorage.removeItem("wlib-mock-catalog-installed");
      if (opts.ownershipReview) {
        localStorage.setItem("wlib-mock-ownership-review", JSON.stringify(opts.ownershipReview));
        localStorage.removeItem("wlib-mock-ownership-review-dismissed");
      } else {
        localStorage.removeItem("wlib-mock-ownership-review");
      }
      localStorage.setItem("wlib-mock-onboarding", JSON.stringify(opts.onboarding ?? {}));
    }, extra);
    const url = new URL(previousUrl);
    url.search = extra.search ?? "";
    url.hash = extra.hash || "/";
    await page.goto(url.toString());
    await page.reload();
  };
  const dispatch = async (action) => page.evaluate(async (act) => {
    const modUrl = performance.getEntriesByType("resource").map((x) => x.name).find((x) => /\/src\/utils\/controllerActions\.ts/.test(x));
    (await import(modUrl)).dispatchController(act, () => {});
  }, action);
  const hintLabels = async () => page.evaluate(async () => {
    const modUrl = performance.getEntriesByType("resource").map((x) => x.name).find((x) => /\/src\/utils\/controllerActions\.ts/.test(x));
    return (await import(modUrl)).currentHints().map((h) => `${h.button}:${h.label}`);
  });
  const inViewport = (locator) => locator.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.top >= 0 && r.left >= 0 && r.bottom <= window.innerHeight + 0.5 && r.right <= window.innerWidth + 0.5;
  });
  const noSideScroll = () => page.evaluate(() => {
    const panel = document.querySelector('[data-testid="onboarding-overlay"] [role="dialog"]');
    const body = document.querySelector('[data-testid="onboarding-body"]');
    return document.documentElement.scrollWidth <= window.innerWidth + 1 && !!panel && !!body && body.scrollWidth <= body.clientWidth + 1;
  });

  let phase = "init";
  try {
    await page.setViewportSize({ width: 1280, height: 820 });

    // 1. Fresh install: Welcome, step stored at once, Escape stays, Tab is trapped, announcement.
    phase = "welcome-and-focus";
    await startFresh();
    await dialog().waitFor();
    await heading("Welcome to wLib").waitFor();
    await waitFor(async () => (await store()).step === "welcome", "A fresh start must store the Welcome step");
    check((await store()).catalog_held === true, "A fresh install must hold automatic requests");
    await waitFor(async () => (await announcer()) === "Step 1 of 3, Welcome", "Welcome announcement");
    check(await dialog().getAttribute("aria-labelledby") === "onboarding-step-title", "Dialog must be named by the step title");
    await page.keyboard.press("Escape");
    await page.waitForTimeout(100);
    check(await overlay().isVisible(), "Escape on Welcome closed setup");
    for (let i = 0; i < 6; i++) {
      await page.keyboard.press("Tab");
      check(await page.evaluate(() => !!document.querySelector('[data-testid="onboarding-overlay"] [role="dialog"]')?.contains(document.activeElement)), `Tab #${i + 1} left the dialog`);
    }

    // 2. Skip on Welcome: closed, skipped, the hold released once, no reopen.
    phase = "welcome-skip";
    await dialog().getByRole("button", { name: "Skip setup", exact: true }).click();
    await overlay().waitFor({ state: "hidden" });
    const skipped = await store();
    check(skipped.status === "skipped" && skipped.catalog_held === false, `Skip state: ${JSON.stringify(skipped)}`);
    await page.reload();
    await page.waitForTimeout(300);
    check(!(await overlay().count()), "Setup reopened after Skip");
    check(!(await page.getByTestId("setup-intro-banner").count()), "No introduction after the user's own Skip");

    // 3. Information sources: all eight sites, scopes, LC dependency, catalog note.
    phase = "information-sources";
    await startFresh();
    await dialog().getByRole("button", { name: "Get started", exact: true }).click();
    await heading("Information sources").waitFor();
    await waitFor(async () => (await announcer()) === "Step 2 of 3, Information sources", "Step 2 announcement");
    check((await store()).step === "catalog", "Information sources must be stored as catalog");
    for (const name of ["F95Zone", "LewdCorner", "DLsite", "VNDB", "Ryuugames", "Steam", "itch.io", "Anime-Sharing"]) {
      check(await sw(name).count() === 1, `Missing ${name} switch`);
      check(await sw(name).isChecked(), `${name} must start on`);
      const described = await sw(name).getAttribute("aria-describedby");
      check(!!described && (await page.locator(`#${described}`).textContent())?.trim().length > 0, `${name} needs its help line`);
    }
    check((await page.locator("#onboarding-site-steam-help").textContent())?.trim() === "Titles, covers, descriptions and ratings of Steam games.", "Steam line");
    check(await sw("Find LewdCorner threads").count() === 1, "Find LewdCorner threads switch");
    check(await sw("Download the game catalog").isChecked(), "Catalog switch must start on");
    check(await sw("Local only").count() === 1 && await sw("Use different sites on this device").count() === 1, "Device switches");
    check((await page.getByTestId("onboarding-scope-catalog").textContent())?.trim() === "This device", "Catalog scope");
    check((await page.getByTestId("onboarding-scope-sites").textContent())?.trim() === "All your devices", "Shared sites scope");
    // Cancel a confirmation above the overlay, then change several sites at once.
    await toggle("onboarding-site-f95");
    await page.getByRole("button", { name: "Cancel", exact: true }).click();
    check(await sw("F95Zone").isChecked(), "Cancellation must keep F95Zone on");
    await heading("Information sources").waitFor();
    await toggle("onboarding-site-f95");
    await page.getByRole("button", { name: "Turn off", exact: true }).click();
    await waitFor(async () => (await settings()).sources_off?.includes("f95"), "F95Zone off must save");
    await toggle("onboarding-site-f95");
    await waitFor(async () => !(await settings()).sources_off?.includes("f95"), "F95Zone on must save");
    const toggleTogether = () => page.evaluate(() => {
      for (const site of ["steam", "itch", "animesharing"]) document.getElementById("onboarding-site-" + site).click();
    });
    await toggleTogether();
    await waitFor(async () => (await settings()).sources_off?.length === 3, "All three rapid switches must save");
    await toggleTogether();
    await waitFor(async () => (await settings()).sources_off?.length === 0, "All three switches must save again");
    // DLsite off writes the synced list.
    await toggle("onboarding-site-dlsite");
    await waitFor(async () => (await settings()).sources_off?.includes("dlsite"), "DLsite off must save in sources_off");
    // LewdCorner off disables only Find LewdCorner threads.
    await toggle("onboarding-site-lc");
    await waitFor(async () => await sw("Find LewdCorner threads").isDisabled(), "LC off must disable Find LewdCorner threads");
    check(!(await sw("DLsite").isDisabled()) && !(await sw("Local only").isDisabled()), "Only the LC threads switch may be disabled");
    await toggle("onboarding-site-lc");
    await waitFor(async () => !(await sw("Find LewdCorner threads").isDisabled()), "LC on must enable the threads switch");
    // Device override: the chip and the saved list follow it.
    await toggle("onboarding-override");
    await waitFor(async () => (await page.getByTestId("onboarding-scope-sites").textContent())?.trim() === "This device", "Override must make the sites scope This device");
    await toggle("onboarding-site-vndb");
    await waitFor(async () => (await settings()).sources_off_override?.includes("vndb"), "Override site change must save in sources_off_override");
    check(!(await settings()).sources_off?.includes("vndb"), "Override change must not touch the synced list");
    await toggle("onboarding-override");
    await waitFor(async () => (await page.getByTestId("onboarding-scope-sites").textContent())?.trim() === "All your devices", "Override off");
    // Catalog off: the LC note shows; nothing was released.
    await toggle("onboarding-catalog-enabled");
    await page.getByTestId("lc-catalog-off-note").waitFor();
    await waitFor(async () => (await settings()).catalog_enabled === false, "Catalog off must save");
    check((await store()).release_calls === 0, "Changes on the step must not release the hold");

    // 4. A failed Local only save blocks Next; Retry saves, then releases once and moves on.
    phase = "save-retry";
    await page.evaluate(() => localStorage.setItem("wlib-mock-save-settings-fail", "local_only"));
    await toggle("onboarding-local-only");
    await dialog().getByText("Not saved.", { exact: false }).waitFor();
    check(!(await sw("Local only").isChecked()), "A failed save must revert the switch");
    await dialog().getByTestId("onboarding-next").click();
    await page.getByTestId("onboarding-error").getByText("Local only was not saved", { exact: false }).waitFor();
    check((await store()).release_calls === 0, "A failed save must keep the hold");
    await heading("Information sources").waitFor();
    await page.evaluate(() => localStorage.removeItem("wlib-mock-save-settings-fail"));
    await page.getByTestId("onboarding-retry").click();
    await heading("Build your library").waitFor();
    check((await settings()).local_only === true, "Retry must save Local only");
    const released = await store();
    check(released.release_calls === 1 && released.catalog_held === false && released.step === "import", `Release after retry: ${JSON.stringify(released)}`);
    await waitFor(async () => (await announcer()) === "Step 3 of 3, Build your library", "Step 3 announcement");

    // 5. Build your library without the catalog; Back returns.
    phase = "library-actions";
    for (const name of ["Scan a folder", "Add a game", "Import from another app", "Start with an empty library"]) {
      check(await dialog().getByRole("button", { name, exact: false }).isEnabled(), `${name} must be available`);
    }
    check(await dialog().getByTestId("onboarding-action-discover").isDisabled(), "Browse the catalog must be unavailable with the catalog off");
    await dialog().getByText("Turn on the game catalog to browse it.", { exact: true }).waitFor();
    check(!(await dialog().getByTestId("onboarding-next").count()), "The last step has no Next");
    check((await dialog().locator('[data-rail-step="welcome"]').getAttribute("data-rail-state")) === "done", "Rail: Welcome done");
    await dialog().getByRole("button", { name: "Back", exact: true }).click();
    await heading("Information sources").waitFor();
    check(await sw("Local only").isChecked(), "Saved choices must show after Back");

    // 6. Queued extension requests wait for the chosen workflow and respect changed settings.
    phase = "handoff-and-queue";
    await startFresh({ onboarding: { status: "", step: "import" }, settings: { catalog_enabled: true, lc_enabled: false } });
    await heading("Build your library").waitFor();
    check((await store()).catalog_held !== true, "A resumed final step must not hold");
    await page.evaluate(() => {
      window.dispatchEvent(new CustomEvent("wlib-extension-add", { detail: { title: "Queued F95", url: "https://f95zone.to/threads/queued-f95.9001/" } }));
      window.dispatchEvent(new CustomEvent("wlib-extension-add", { detail: { title: "Second F95", url: "https://f95zone.to/threads/second-f95.9003/" } }));
      window.dispatchEvent(new CustomEvent("wlib-extension-add", { detail: { title: "Queued DLsite", url: "https://www.dlsite.com/maniax/work/=/product_id/RJ01000001.html" } }));
    });
    await page.getByText("Queued F95 from the browser extension opens when setup ends.", { exact: false }).waitFor();
    await page.getByText("Queued DLsite from the browser extension opens when setup ends.", { exact: false }).waitFor();
    check(!(await heading("Add game").count()), "An extension add opened during setup");
    // The user turns DLsite off while setup is still open.
    await page.evaluate(() => {
      const s = JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ ...s, sources_off: ["dlsite"] }));
    });
    await dialog().getByTestId("onboarding-action-scan").click();
    await overlay().waitFor({ state: "hidden" });
    check((await store()).status === "done", "A library action must store done");
    await heading("Import folder").waitFor();
    await page.waitForTimeout(400);
    check(!(await heading("Add game").count()), "Queued add must wait for the chosen dialog");
    await page.getByRole("button", { name: "Close", exact: true }).first().click();
    await heading("Add game").waitFor();
    check(await page.locator('input[value*="queued-f95"]').count() > 0 || (await page.url()).includes("queued-f95"), "First queued add must open with its thread");
    const closeAdd = async () => {
      await page.keyboard.press("Escape");
      const discard = page.getByRole("button", { name: "Discard", exact: true });
      if (await discard.isVisible()) await discard.click();
    };
    await page.waitForTimeout(300);
    check(!(await page.locator('input[value*="second-f95"]').count()), "Second request replaced the first dialog");
    await closeAdd();
    await waitFor(async () => await page.locator('input[value*="second-f95"]').count() > 0 || page.url().includes("second-f95"), "Second queued add after closing the first");
    await heading("Add game").waitFor();
    await closeAdd();
    await page.getByText("Queued DLsite from the browser extension did not open", { exact: false }).waitFor();

    // 7. Import from another app opens its page; Back to library leaves it.
    phase = "external-handoff";
    await startFresh({ onboarding: { status: "", step: "import" } });
    await dialog().getByTestId("onboarding-action-external").click();
    await overlay().waitFor({ state: "hidden" });
    await page.getByTestId("external-import-back-to-library").waitFor();
    check(page.url().includes("/import-export"), "External import must open Import / Export");
    await page.getByTestId("external-import-back-to-library").click();
    await waitFor(async () => new URL(page.url()).hash.replace(/\?.*$/, "") === "#/", "Back to library must open the Library");

    // 8. A failed completion offers Retry and opens the workflow once.
    phase = "finish-retry";
    await startFresh({ onboarding: { status: "", step: "import", finish_failures: 1 } });
    await dialog().getByTestId("onboarding-action-add").click();
    await page.getByTestId("onboarding-error").getByText("Setup could not be saved", { exact: false }).waitFor();
    check(await overlay().isVisible() && !(await heading("Add game").count()), "Nothing may open after a failed completion");
    await page.getByTestId("onboarding-retry").click();
    await overlay().waitFor({ state: "hidden" });
    await heading("Add game").waitFor();
    check((await store()).finish_calls === 2, "Retry must store completion once more");
    check(await page.locator("#add-game-title-heading").count() === 1, "Add game must open once");

    // 9. Controller only: all three steps, a setting change, then an import.
    phase = "controller-flow";
    await startFresh();
    await dialog().waitFor();
    await dispatch({ type: "nextTab" });
    await heading("Information sources").waitFor();
    await dispatch({ type: "back" });
    await heading("Welcome to wLib").waitFor();
    await dispatch({ type: "back" });
    await heading("Welcome to wLib").waitFor();
    await dialog().getByRole("button", { name: "Get started", exact: true }).focus();
    await dispatch({ type: "activate" });
    await heading("Information sources").waitFor();
    await sw("Download the game catalog").focus();
    await dispatch({ type: "activate" });
    await dialog().getByText("Saved", { exact: true }).first().waitFor();
    for (let i = 0; i < 3; i++) await dispatch({ type: "move", direction: "down" });
    check(await page.evaluate(() => !!document.activeElement?.closest('[data-testid="onboarding-overlay"]')), "D-pad focus must stay in setup");
    await dispatch({ type: "nextTab" });
    await heading("Build your library").waitFor();
    const lastHints = await hintLabels();
    check(!lastHints.some((h) => h.startsWith("RB")), `No RB hint on the last step: ${lastHints}`);
    check(lastHints.includes("B:Back") && lastHints.includes("LB:Previous"), `Last-step hints: ${lastHints}`);
    await dispatch({ type: "nextTab" });
    await heading("Build your library").waitFor();
    await dispatch({ type: "prevTab" });
    await heading("Information sources").waitFor();
    await dispatch({ type: "nextTab" });
    await heading("Build your library").waitFor();
    check(await dialog().getByTestId("onboarding-action-scan").evaluate((el) => el.hasAttribute("data-controller-primary")), "Scan a folder must be the controller primary");
    await page.locator("#onboarding-step-title").focus();
    await dispatch({ type: "move", direction: "down" });
    check(await page.evaluate(() => document.activeElement?.getAttribute("data-testid") === "onboarding-action-scan"), "First D-pad move must land on Scan a folder");
    await dispatch({ type: "activate" });
    await overlay().waitFor({ state: "hidden" });
    await heading("Import folder").waitFor();

    // 10. Replay from Settings: no stored step or status, focus returns to the button.
    phase = "replay";
    const settingsUrl = new URL(previousUrl);
    settingsUrl.hash = "/settings";
    await page.goto(settingsUrl.toString());
    await page.locator("#settings-search-desktop").fill("onboarding");
    const replayButton = page.locator('[data-settings-row="onboarding-replay"]').getByRole("button", { name: "Show setup again", exact: true });
    await replayButton.click();
    await heading("Welcome to wLib").waitFor();
    // Skip in a replay stays on Settings and gives focus back to the button.
    await dialog().getByRole("button", { name: "Skip setup", exact: true }).click();
    await overlay().waitFor({ state: "hidden" });
    await waitFor(async () => replayButton.evaluate((el) => el === document.activeElement), "Focus must return to Show setup again");
    await replayButton.click();
    await heading("Welcome to wLib").waitFor();
    await dialog().getByRole("button", { name: "Get started", exact: true }).click();
    await dialog().getByTestId("onboarding-next").click();
    await heading("Build your library").waitFor();
    await dialog().getByTestId("onboarding-action-empty").click();
    await overlay().waitFor({ state: "hidden" });
    const afterReplay = await store();
    check(afterReplay.status === "done" && afterReplay.finish_calls === 1, `Replay must not store anything: ${JSON.stringify(afterReplay)}`);

    // 11. Existing install: only the introduction, never stacked with the ownership review.
    phase = "upgrade-introduction";
    await startFresh({
      onboarding: { status: "", step: "", profile: "existing", intro: true },
      games: [
        { id: 1, title: "Past game", exe_path: "", playtime_seconds: 600 },
        { id: 2, title: "Other game", exe_path: "", session_count: 2 },
      ],
      ownershipReview: [1, 2],
    });
    await page.getByTestId("setup-intro-banner").waitFor();
    check(!(await overlay().count()), "An existing install must not get full setup");
    check(!(await page.getByTestId("ownership-review-banner").count()), "The two prompts must not stack");
    await page.getByTestId("setup-intro-dismiss").click();
    await page.getByTestId("ownership-review-banner").waitFor();
    check(!(await page.getByTestId("setup-intro-banner").count()), "Dismiss must hide the introduction");
    const gamesAfter = await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games") || "[]"));
    check(gamesAfter.every((g) => !g.ownership), "Dismissing the introduction must not reclassify games");
    await page.reload();
    await page.getByTestId("ownership-review-banner").waitFor();
    check(!(await page.getByTestId("setup-intro-banner").count()) && !(await overlay().count()), "Nothing reopens after the dismissal");

    // 12. 1024x640, Extra large text, both themes, TV mode and reduced motion: no clipped controls.
    phase = "layout";
    await page.setViewportSize({ width: 1024, height: 640 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    for (const theme of ["dark", "light"]) {
      for (const tv of ["off", "on"]) {
        await startFresh({ theme, tv, textSize: "xlarge", motion: "on", onboarding: { status: "", step: "catalog" } });
        await heading("Information sources").waitFor();
        check(await noSideScroll(), `${theme}/${tv}: Information sources must not scroll sideways`);
        for (const id of ["onboarding-next", "onboarding-skip"]) check(await inViewport(dialog().getByTestId(id)), `${theme}/${tv}: ${id} clipped on Information sources`);
        check(await page.getByTestId("onboarding-body").evaluate((el) => el.scrollHeight > el.clientHeight), `${theme}/${tv}: Information sources must scroll inside the body`);
        await dialog().getByTestId("onboarding-next").click();
        await heading("Build your library").waitFor();
        check(await noSideScroll(), `${theme}/${tv}: Build your library must not scroll sideways`);
        for (const name of ["Back", "Skip setup"]) check(await inViewport(dialog().getByRole("button", { name, exact: true })), `${theme}/${tv}: ${name} clipped`);
        for (const id of ["scan", "add", "external", "discover", "empty"]) {
          const action = dialog().getByTestId(`onboarding-action-${id}`);
          await action.scrollIntoViewIfNeeded();
          check(await inViewport(action), `${theme}/${tv}: ${id} action clipped`);
        }
        const transition = await page.getByTestId("onboarding-body").evaluate((el) => getComputedStyle(el.firstElementChild).transitionDuration);
        check(transition.split(",").every((d) => parseFloat(d) === 0), `${theme}/${tv}: reduced motion must stop the step slide (${transition})`);
      }
    }
    await page.emulateMedia({ reducedMotion: null });
    // 150 % interface scale at 1280x800: footer and actions stay in view.
    await page.setViewportSize({ width: 1280, height: 800 });
    await startFresh({ scale: 150, onboarding: { status: "", step: "import" } });
    await heading("Build your library").waitFor();
    check(await noSideScroll(), "150 %: no sideways scroll");
    for (const name of ["Back", "Skip setup"]) check(await inViewport(dialog().getByRole("button", { name, exact: true })), `150 %: ${name} clipped`);
    await dialog().getByTestId("onboarding-action-empty").scrollIntoViewIfNeeded();
    check(await inViewport(dialog().getByTestId("onboarding-action-empty")), "150 %: last action clipped");

    check(errors.length === 0, `Page errors: ${errors.join("; ")}`);
    return "PASS: three steps, legacy resume, Skip, all eight sites with scopes and LC dependency, save retry and one release, catalog-off actions, extension queue after the chosen dialog with a changed site, external import hand-off, completion retry, controller flow, replay, upgrade introduction without stacking, and 1024x640 Extra large layouts in both themes, TV mode and reduced motion, plus 150 % interface scale";
  } catch (error) {
    throw new Error(`${phase}: ${error}`);
  } finally {
    page.off("pageerror", onPageError);
    await page.emulateMedia({ reducedMotion: null });
    await page.evaluate((prev) => {
      delete window.pywebview;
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
