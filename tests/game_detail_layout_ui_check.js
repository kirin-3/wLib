// SPDX-License-Identifier: GPL-3.0-or-later
// Game detail layout: the header collapses into a compact bar when the tab content
// scrolls, the tab list sticks under it, a scroll that stops part way finishes the
// collapse, a short panel has no scroll room at the top, TV mode shows the detail
// view full screen and keeps the selected tab in view, and the small controls have
// 36px targets (44px in TV mode).
// With the Vite app open in an isolated playwright-cli browser session:
// playwright-cli run-code --filename tests/game_detail_layout_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-platform", "wlib-mock-launch-targets", "wlib-library-view-state", "wlib-theme", "wlib-tv-mode", "wlib-interface-scale", "wlib-mock-mods"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const seed = async ({ tv = false, scale = 100 } = {}) => {
    await page.evaluate(({ tv, scale }) => {
      delete window.pywebview;
      const targets = [
        { id: 1, game_id: 1, label: "Part 2", exe_path: "/games/aurora/part2.exe", sort_order: 0 },
        { id: 2, game_id: 1, label: "Extras", exe_path: "/games/aurora/extras.exe", sort_order: 1 },
      ];
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Aurora", developer: "Example Studio", exe_path: "/games/aurora/game.exe", f95_url: "https://f95zone.to/threads/123/", version: "1.0", latest_version: "2.0", engine: "Unity", tags: "Adventure, Fantasy", rating: "4.2", playtime_seconds: 7200, launch_targets: targets },
      ]));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-mock-launch-targets", JSON.stringify(targets));
      localStorage.setItem("wlib-theme", "dark");
      localStorage.setItem("wlib-tv-mode", tv ? "on" : "off");
      localStorage.setItem("wlib-interface-scale", String(scale));
      localStorage.setItem("wlib-mock-mods", "demo");
      localStorage.removeItem("wlib-library-view-state");
    }, { tv, scale });
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
    await page.getByRole("row", { name: "Aurora", exact: true }).press("Enter");
    const dialog = page.locator('[aria-labelledby="game-detail-title"]');
    await dialog.getByRole("heading", { name: "Aurora", exact: true }).waitFor();
    return dialog;
  };
  // Rectangles in CSS pixels of the app (divided by the interface scale).
  const geometry = () => page.evaluate(() => {
    const scale = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--ui-scale")) || 1;
    const dlg = document.querySelector('[aria-labelledby="game-detail-title"]');
    const box = el => { const r = el.getBoundingClientRect(); return { top: r.top / scale, bottom: r.bottom / scale, left: r.left / scale, right: r.right / scale, width: r.width / scale, height: r.height / scale }; };
    const body = dlg.querySelector(".modal-scroll-body");
    const bar = dlg.querySelector(".detail-compact-bar");
    return {
      scale,
      window: { width: innerWidth / scale, height: innerHeight / scale },
      dialog: box(dlg),
      body: box(body),
      tabs: box(dlg.querySelector(".detail-tabs")),
      bar: box(bar),
      toolbar: box(dlg.querySelector(".detail-toolbar")),
      identity: box(dlg.querySelector(".compact-identity")),
      barVisible: getComputedStyle(bar).visibility === "visible",
      barDuration: getComputedStyle(bar).transitionDuration,
      scrollTop: body.scrollTop,
    };
  });
  const scrollBody = async top => {
    await page.evaluate(top => { document.querySelector('[aria-labelledby="game-detail-title"] .modal-scroll-body').scrollTop = top; }, top);
    await page.waitForTimeout(350);
  };
  const minSize = async (locator, label, min) => {
    const count = await locator.count();
    check(count > 0, `${label} must be on the page`);
    const sizes = await locator.evaluateAll(elements => {
      const scale = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--ui-scale")) || 1;
      return elements.filter(el => el.getClientRects().length).map(el => {
        const target = el.matches('input[type="radio"], input[type="checkbox"]') ? el.closest("label") ?? el : el;
        const r = target.getBoundingClientRect();
        return [Math.round(r.width / scale), Math.round(r.height / scale)];
      });
    });
    for (const [width, height] of sizes) check(width >= min.width && height >= min.height, `${label} must be at least ${min.width}x${min.height}, got ${width}x${height}`);
  };
  try {
    // Desktop: full header at the top, compact bar after a scroll.
    for (const [width, height, minContent] of [[1440, 900, 560], [1280, 800, 480], [900, 700, 400]]) {
      await page.setViewportSize({ width, height });
      const dialog = await seed();
      let g = await geometry();
      check(!g.barVisible, `${width}x${height}: the compact bar must be hidden at the top`);
      check(await dialog.locator(".game-cover").isVisible(), `${width}x${height}: the full header must show at the top`);
      await scrollBody(600);
      g = await geometry();
      check(g.barVisible, `${width}x${height}: the compact bar must show after a scroll`);
      check(Math.abs(g.bar.top - g.body.top) < 1, `${width}x${height}: the compact bar must sit at the top of the scroll area`);
      check(Math.abs(g.tabs.top - g.bar.bottom) < 1.5, `${width}x${height}: the tab list must stick under the compact bar (${g.tabs.top} vs ${g.bar.bottom})`);
      check(g.body.bottom - g.tabs.bottom >= minContent, `${width}x${height}: the content area must be at least ${minContent}px, got ${Math.round(g.body.bottom - g.tabs.bottom)}`);
      check(g.toolbar.top >= g.bar.top && g.toolbar.bottom <= g.bar.bottom + 0.5, `${width}x${height}: Favorite, More and Close must sit in the compact bar`);
      check(g.identity.right <= g.toolbar.left, `${width}x${height}: the compact title must not run under the toolbar`);
      const compact = dialog.locator(".detail-compact-bar");
      check(await compact.getByText("Aurora", { exact: true }).isVisible(), "The compact bar must show the title");
      const status = compact.getByRole("button", { name: /^Play status: / });
      check(await status.isVisible(), "The compact bar must show the play status");
      await status.click();
      await dialog.getByRole("menu", { name: "Play status" }).waitFor();
      await page.keyboard.press("Escape");
      check(await dialog.isVisible(), "Escape must close only the status menu");
      check(await dialog.getByRole("button", { name: "More actions" }).isVisible(), "More must stay visible when compact");
      // A tab change keeps the compact bar and shows the new panel from its top.
      await dialog.getByRole("tab", { name: "Launch", exact: true }).click();
      await page.waitForTimeout(350);
      g = await geometry();
      check(g.barVisible, "A tab change must keep the header collapsed");
      check(Math.abs(g.tabs.top - g.bar.bottom) < 1.5, "After a tab change the tab list must stay under the compact bar");
      // Back to the top: the full header shows again.
      await compact.getByRole("button", { name: /^Show the full header of Aurora/ }).click();
      await page.waitForFunction(() => document.querySelector('[aria-labelledby="game-detail-title"] .modal-scroll-body').scrollTop === 0);
      await page.waitForTimeout(350);
      g = await geometry();
      check(!g.barVisible, "Back to top must show the full header again");
      if (height >= 800) {
        // A short panel at the top: no scroll room, so no pointless scroll bar.
        await dialog.getByRole("tab", { name: "Notes", exact: true }).click();
        await page.waitForTimeout(200);
        const room = await page.evaluate(() => { const b = document.querySelector('[aria-labelledby="game-detail-title"] .modal-scroll-body'); return b.scrollHeight - b.clientHeight; });
        check(room <= 1, `${width}x${height}: a short panel must not scroll at the top, got ${room}px of scroll room`);
        await dialog.getByRole("tab", { name: "Overview", exact: true }).click();
      }
      // A scroll that stops part way finishes the collapse: no strip of the full header stays under the bar.
      const stick = await page.evaluate(() => { const d = document.querySelector('[aria-labelledby="game-detail-title"]'); return d.querySelector(".detail-header").offsetHeight - d.querySelector(".detail-compact-bar").offsetHeight; });
      await scrollBody(Math.round(stick / 2));
      await page.waitForTimeout(700);
      g = await geometry();
      check(Math.abs(g.scrollTop - stick) <= 1 && g.barVisible, `${width}x${height}: a scroll that stops part way must collapse the header all the way (${g.scrollTop} vs ${stick})`);
      // A collapsed header stays collapsed on a short panel.
      await dialog.getByRole("tab", { name: "Notes", exact: true }).click();
      await page.waitForTimeout(350);
      g = await geometry();
      check(g.barVisible && Math.abs(g.tabs.top - g.bar.bottom) < 1.5, `${width}x${height}: a short panel must keep the header collapsed`);
      await dialog.getByRole("button", { name: "Close", exact: true }).click();
      await dialog.waitFor({ state: "hidden" });
    }

    // Reduced motion: the bar shows without a transition.
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize({ width: 1280, height: 800 });
    let dialog = await seed();
    check((await geometry()).barDuration.split(",").every(value => parseFloat(value) === 0), "Reduced motion must turn off the compact bar transition");
    await page.emulateMedia({ reducedMotion: "no-preference" });

    // Target sizes at 100%.
    const target = { width: 36, height: 36 };
    await minSize(dialog.getByRole("radio", { name: /^Rate / }), "Rating stars", target);
    await minSize(dialog.getByRole("button", { name: /, show games with this tag$/ }), "Plain tags", target);
    await dialog.getByTestId("tags-edit-toggle").click();
    await minSize(dialog.getByRole("button", { name: /^Remove tag / }), "Tag remove buttons", target);
    await minSize(dialog.getByRole("button", { name: /, show games with this tag$/ }), "Tag name buttons", { width: 24, height: 36 });
    await minSize(dialog.locator("button.collection-chip"), "+ Collection", target);
    const ratingGap = await dialog.getByRole("radio", { name: /^Rate Story [12] of 5$/ }).evaluateAll(stars => stars[1].getBoundingClientRect().left - stars[0].getBoundingClientRect().right);
    check(ratingGap <= 0.5, "The star buttons must touch, so the row stays compact");
    await dialog.getByRole("tab", { name: "Info", exact: true }).click();
    await minSize(dialog.locator("button.field-reset-btn"), "Info Reset buttons", { width: 24, height: 36 });
    const resetFont = await dialog.locator("button.field-reset-btn").first().evaluate(el => parseFloat(getComputedStyle(el).fontSize));
    check(resetFont >= 12, `Info Reset text must be at least 0.75rem, got ${resetFont}px`);
    await dialog.getByRole("tab", { name: "Launch", exact: true }).click();
    await minSize(dialog.locator(".launch-target-action, .launch-target-order-btn, .launch-target-add-button"), "Launch target buttons", target);
    await minSize(dialog.locator("[data-testid=launch-integrations] > summary"), "Integrations summary", target);
    await dialog.getByRole("tab", { name: "Compatibility", exact: true }).click();
    await minSize(dialog.locator("[data-testid=launch-advanced] > summary"), "Advanced summary", target);
    await dialog.getByRole("button", { name: "More actions" }).click();
    await minSize(dialog.getByRole("menu", { name: "Game actions" }).getByRole("menuitem"), "More menu items", target);
    await page.keyboard.press("Escape");
    await dialog.getByRole("tab", { name: /^Saves/ }).click();
    await minSize(dialog.locator(".saves-section .ui-card-btn"), "Saves buttons", { width: 24, height: 36 });
    await dialog.getByRole("tab", { name: /^Mods/ }).click();
    await dialog.locator(".mod-row").first().waitFor();
    await minSize(dialog.locator(".mod-icon-btn"), "Mod move and remove buttons", target);
    await minSize(dialog.locator(".mod-row input.settings-input"), "Mod name and Made for fields", { width: 24, height: 36 });
    await minSize(dialog.locator(".mod-row summary"), "Mod note and shared file summaries", { width: 24, height: 36 });
    const modRowHeight = await dialog.locator(".mod-row").first().evaluate(el => el.getBoundingClientRect().height);
    check(modRowHeight < 200, `A mod row must stay compact, got ${Math.round(modRowHeight)}px`);
    await dialog.getByRole("button", { name: "Close", exact: true }).click();

    // TV mode at 150%: full screen, 44px targets, more room for the content.
    dialog = await seed({ tv: true });
    let g = await geometry();
    check(g.scale === 1.5, "TV mode must use the 150% interface scale");
    check(Math.abs(g.dialog.width - g.window.width) < 1 && Math.abs(g.dialog.height - g.window.height) < 1, `TV mode must show the detail view full screen, got ${Math.round(g.dialog.width)}x${Math.round(g.dialog.height)} of ${Math.round(g.window.width)}x${Math.round(g.window.height)}`);
    const hints = await page.locator(".controller-hints").evaluate(el => el.getBoundingClientRect().top);
    const playBottom = await dialog.getByRole("button", { name: "Play", exact: true }).evaluate(el => el.getBoundingClientRect().bottom);
    check(playBottom <= hints, "The controller hints bar must not cover the footer buttons");
    await minSize(dialog.getByRole("radio", { name: /^Rate / }), "TV rating stars", { width: 44, height: 44 });
    await minSize(dialog.locator(".detail-toolbar button"), "TV toolbar buttons", { width: 44, height: 44 });
    await dialog.getByRole("button", { name: "+ Collection", exact: true }).click();
    await minSize(dialog.locator(".collection-popover").locator(".ui-card-btn, .settings-input"), "TV collection field and Add", { width: 44, height: 44 });
    await page.keyboard.press("Escape");
    await scrollBody(600);
    g = await geometry();
    check(g.barVisible, "TV mode must collapse the header too");
    check(g.body.bottom - g.tabs.bottom >= 280, `TV mode content area must be at least 280px, got ${Math.round(g.body.bottom - g.tabs.bottom)}`);
    // Controller: RB changes the tab, B closes the dialog.
    await dialog.getByRole("tab", { name: "Overview", exact: true }).focus();
    await page.evaluate(async () => { (await import("/src/utils/controllerActions.ts")).dispatchController({ type: "nextTab" }, () => {}); });
    check(await dialog.getByRole("tab", { name: "Journal", exact: true }).getAttribute("aria-selected") === "true", "RB must select the next tab");
    // Journal is short here, so the header may expand again; the tab list must stay in view.
    g = await geometry();
    check(g.tabs.top >= g.body.top - 0.5 && g.tabs.bottom <= g.body.bottom, "RB must keep the tab list in view");
    check(await dialog.getByRole("tab", { name: "Journal", exact: true }).evaluate(el => el === document.activeElement), "RB must move focus to the new tab");
    // A narrow TV window: the tab list scrolls sideways and RB keeps the selected tab in view.
    await page.setViewportSize({ width: 1024, height: 768 });
    for (let step = 0; step < 6; step += 1) await page.evaluate(async () => { (await import("/src/utils/controllerActions.ts")).dispatchController({ type: "nextTab" }, () => {}); });
    await page.waitForTimeout(400);
    const tabView = await dialog.getByRole("tab", { selected: true }).evaluate(el => { const r = el.getBoundingClientRect(); const list = el.parentElement.getBoundingClientRect(); return { name: el.textContent.trim(), inside: r.left >= list.left - 0.5 && r.right <= list.right + 0.5, scrolls: el.parentElement.scrollWidth > el.parentElement.clientWidth }; });
    check(tabView.name.startsWith("Mods"), `Six RB presses from Journal must reach Mods, got ${tabView.name}`);
    check(tabView.inside, `RB must keep the selected tab (${tabView.name}) in view in a narrow TV window`);
    await page.evaluate(async () => { (await import("/src/utils/controllerActions.ts")).dispatchController({ type: "back" }, () => {}); });
    await dialog.waitFor({ state: "hidden" });
    return "game detail layout ok";
  } finally {
    await page.emulateMedia({ reducedMotion: null });
    await page.evaluate(entries => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
  }
}
