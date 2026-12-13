// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli on the Vite Library page.
async page => {
  const viewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-library-view-state", "wlib-interface-scale", "wlib-tv-mode"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.setViewportSize({width: 1200, height: 800});
    await page.evaluate(() => {
      localStorage.setItem("wlib-interface-scale", "100");
      localStorage.setItem("wlib-tv-mode", "off");
      localStorage.setItem("wlib-mock-games", JSON.stringify(Array.from({length: 25}, (_, i) => ({
        id: i + 1, title: "Example " + String(i + 1).padStart(2, "0"), version: "1.0",
        latest_version: "2.0", exe_path: "/mock/game.exe", developer: "Studio", play_status: "Playing",
      }))));
    });
    const select = page.getByRole("button", {name: "Select", exact: true});
    const search = page.getByLabel("Search games", {exact: true});
    const stack = page.locator(".library-bottom-stack");
    const visibleFocus = () => page.waitForFunction(() => {
      const rect = document.activeElement.getBoundingClientRect();
      return rect.top >= 0 && rect.bottom < document.querySelector(".library-bottom-stack").getBoundingClientRect().top;
    }, null, {timeout: 2000});
    for (const layoutMode of ["grid", "list", "banner", "compact"]) {
      await page.evaluate(layoutMode => {
        localStorage.setItem("wlib-library-view-state", JSON.stringify({layoutMode}));
      }, layoutMode);
      await page.reload();
      const first = page.locator("[data-game-id]").first();
      await first.locator("button.update-marker").waitFor({timeout: 3000});
      await first.focus();
      if (layoutMode === "grid") {
        await page.keyboard.press("ArrowRight");
        await page.keyboard.press("ArrowDown");
      }
      await page.keyboard.press("Control+Enter");
      await stack.waitFor();
      if (layoutMode === "grid") {
        await visibleFocus();
        await page.keyboard.press("Tab");
        await page.locator('button[aria-label^="Play "]:focus').waitFor({timeout: 2000});
        await visibleFocus();
        // Simulate another row of actions without depending on specific labels or breakpoints.
        await stack.evaluate(el => { el.style.paddingTop = "60px"; });
        await visibleFocus();
      }
      await select.click();
      await stack.waitFor({state: "hidden", timeout: 2000});
      await select.click();
      await first.locator("span.update-marker").click({timeout: 2000});
      await first.focus();
      await page.keyboard.press("Shift+F10");
      await page.getByRole("button", {name: "Deselect", exact: true}).click({timeout: 2000});
      await first.locator("button.update-marker").waitFor({timeout: 2000});
      await first.press("Control+Enter");
      await search.fill("missing");
      await page.getByRole("status").filter({hasText: "0 of 25 games"}).waitFor({timeout: 2000});
      await search.fill("Example 01");
      await page.getByRole("status").filter({hasText: "1 of 25 games"}).waitFor({timeout: 2000});
      await search.press("Escape");
      if (await search.inputValue() || !await stack.isVisible()) throw new Error("Escape should clear only the focused query");
      await search.press("Escape");
      await stack.waitFor({state: "hidden", timeout: 2000});
    }
  } finally {
    await page.evaluate(entries => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.reload();
  }
}
