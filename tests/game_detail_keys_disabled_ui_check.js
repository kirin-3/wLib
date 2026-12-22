// SPDX-License-Identifier: GPL-3.0-or-later
// Game detail keys and disabled states: focus starts on the selected tab, Ctrl+S
// saves a typed field and keeps the dialog open, controller Y opens the More menu,
// and no disabled control in any tab fades with opacity (DESIGN.md: dashed edge
// and muted text).
// With the Vite app open in an isolated playwright-cli browser session:
// playwright-cli run-code --filename tests/game_detail_keys_disabled_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-platform", "wlib-mock-launch-targets", "wlib-library-view-state", "wlib-theme", "wlib-tv-mode"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  // The app's own controller module (a plain import can load a second copy after a hot update).
  const dispatch = type => page.evaluate(async type => {
    const url = performance.getEntriesByType("resource").map(entry => entry.name).find(name => name.includes("/src/utils/controllerActions.ts")) ?? "/src/utils/controllerActions.ts";
    const module = await import(url);
    module.dispatchController({ type }, () => {});
    return module.currentHints();
  }, type);
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => {
      delete window.pywebview;
      const targets = [
        { id: 1, game_id: 1, label: "Part 2", exe_path: "/games/aurora/part2.exe", sort_order: 0 },
        { id: 2, game_id: 1, label: "Extras", exe_path: "/games/aurora/extras.exe", sort_order: 1 },
      ];
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Aurora", developer: "Example Studio", exe_path: "/games/aurora/game.exe", f95_url: "https://f95zone.to/threads/123/", version: "1.0", latest_version: "2.0", engine: "Unity", tags: "Adventure", launch_targets: targets },
      ]));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-mock-launch-targets", JSON.stringify(targets));
      localStorage.setItem("wlib-theme", "dark");
      localStorage.setItem("wlib-tv-mode", "off");
      localStorage.removeItem("wlib-library-view-state");
    });
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
    await page.getByRole("row", { name: "Aurora", exact: true }).press("Enter");
    const dialog = page.locator('[aria-labelledby="game-detail-title"]');
    await dialog.getByRole("heading", { name: "Aurora", exact: true }).waitFor();
    await page.waitForTimeout(300);

    // Focus starts on the selected tab; Shift+Tab goes back to the header actions.
    const focused = () => page.evaluate(() => ({ role: document.activeElement?.getAttribute("role"), text: document.activeElement?.textContent.trim(), id: document.activeElement?.id }));
    const start = await focused();
    check(start.role === "tab" && start.text === "Overview", "Focus must start on the selected tab, got " + JSON.stringify(start));
    await page.keyboard.press("Shift+Tab");
    check((await focused()).role !== "tab", "Shift+Tab from the tab list must go to the header actions");

    // Controller Y opens the More menu and the hints name it; B closes the menu only.
    await dialog.getByRole("tab", { name: "Overview", exact: true }).focus();
    const hints = await page.evaluate(async () => {
      const url = performance.getEntriesByType("resource").map(entry => entry.name).find(name => name.includes("/src/utils/controllerActions.ts")) ?? "/src/utils/controllerActions.ts";
      return (await import(url)).currentHints();
    });
    check(hints.some(hint => hint.button === "Y" && hint.label === "Update and more"), "The controller hints must show Y Update and more for a game with an update: " + JSON.stringify(hints));
    await dispatch("search");
    const menu = dialog.getByRole("menu", { name: "Game actions" });
    await menu.waitFor({ timeout: 3000 });
    check(await page.evaluate(() => !!document.activeElement?.closest('[role="menu"]')), "Y must move focus into the More menu");
    await dispatch("back");
    await menu.waitFor({ state: "hidden", timeout: 3000 });
    check(await dialog.isVisible(), "B in the More menu must close the menu, not the dialog");
    check(await page.evaluate(() => document.activeElement?.getAttribute("aria-label")) === "More actions", "Closing the More menu must give focus back to More");

    // Ctrl+S saves the typed field now: the dialog stays open and focus stays in the field.
    await dialog.getByRole("tab", { name: "Info", exact: true }).click();
    const developer = dialog.locator("#detail-developer");
    await developer.fill("Saved Studio");
    await developer.press("Control+s");
    await page.getByText("All changes are saved.").waitFor({ timeout: 3000 });
    check(await dialog.isVisible(), "Ctrl+S must not close the dialog");
    check((await focused()).id === "detail-developer", "Ctrl+S must keep focus in the field");
    const stored = await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0].developer);
    check(stored === "Saved Studio", "Ctrl+S must save the typed field, stored: " + stored);

    // No disabled control fades: walk every tab with every group open.
    const faded = [];
    const tabs = await dialog.getByRole("tab").allTextContents();
    let disabledSeen = 0;
    for (const name of tabs) {
      await dialog.getByRole("tab", { name: name.trim(), exact: true }).click();
      await page.waitForTimeout(250);
      await dialog.evaluate(root => root.querySelectorAll("details").forEach(details => { details.open = true; }));
      await page.waitForTimeout(250);
      const found = await dialog.evaluate(root => [...root.querySelectorAll('button:disabled, button[aria-disabled="true"], input:disabled, select:disabled')]
        .filter(element => element.getClientRects().length || element.matches(".sr-only"))
        .map(element => {
          let opacity = 1;
          for (let node = element; node && node !== root.parentElement; node = node.parentElement) opacity *= parseFloat(getComputedStyle(node).opacity);
          // A visually hidden switch input draws its track in the next element.
          const drawn = element.matches(".sr-only") ? element.nextElementSibling : element;
          const style = drawn ? getComputedStyle(drawn) : null;
          let dashed = !!style && (style.outlineStyle === "dashed" || style.borderTopStyle === "dashed");
          // A native radio or check box has no edge to dash: its label text goes muted instead.
          if (element.matches('input[type="radio"], input[type="checkbox"]:not(.sr-only):not([role="switch"])')) {
            const probe = document.createElement("span");
            probe.style.color = "var(--text-muted)";
            root.appendChild(probe);
            dashed = getComputedStyle(element.closest("label") ?? element).color === getComputedStyle(probe).color;
            probe.remove();
          }
          return { name: element.getAttribute("aria-label") || element.closest("label")?.textContent.trim().slice(0, 30) || element.textContent.trim().slice(0, 30) || element.id, tag: element.tagName, opacity, dashed };
        }));
      disabledSeen += found.length;
      for (const item of found) {
        if (item.opacity < 1) faded.push({ tab: name.trim(), ...item });
        if (!item.dashed) faded.push({ tab: name.trim(), problem: "no dashed edge or muted label", ...item });
      }
    }
    check(disabledSeen >= 3, "Expected disabled controls to check (launch target arrows, Cheat Engine), found " + disabledSeen);
    check(faded.length === 0, "Disabled controls must not fade and must show a dashed edge: " + JSON.stringify(faded));
    return `PASS: focus starts on the selected tab, Y opens More, Ctrl+S saves without closing, ${disabledSeen} disabled controls use the dashed edge with no fade`;
  } finally {
    await page.evaluate(previous => {
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
