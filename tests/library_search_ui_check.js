// SPDX-License-Identifier: GPL-3.0-or-later
// Run on the Vite Library page with playwright-cli run-code --filename tests/library_search_ui_check.js
async page => {
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-smart-collections", "wlib-library-view-state"];
  const previous = await page.evaluate(keys => keys.map(k => [k, localStorage.getItem(k)]), keys);
  const viewport = page.viewportSize();
  const search = page.getByRole("textbox", { name: "Search games", exact: true });
  const button = name => page.getByRole("button", { name, exact: true });
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() => {
      localStorage.removeItem("wlib-mock-settings");
      localStorage.setItem("wlib-mock-smart-collections", "demo");
      localStorage.setItem("wlib-mock-games", JSON.stringify(Array.from({ length: 300 }, (_, i) => ({
        id: i + 1, title: "Sample " + String(i + 1).padStart(3, "0"), exe_path: "/mock/game",
        collections: i === 0 ? ["Backlog"] : [], last_played_version: "1", version: "2",
      }))));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({
        layoutMode: "list", sortBy: "title", sortDir: "asc", isFiltersCollapsed: false,
      }));
    });
    await page.reload();
    await search.waitFor();
    for (const name of ["Updates available", "New since finished", "Unplayed update"]) {
      const filter = button(name);
      await filter.waitFor();
      if (!await filter.evaluate(el => document.getElementById(el.getAttribute("aria-describedby"))?.innerText))
        throw Error("Missing quick filter explanation for " + name);
    }
    await button("Unplayed update").click();
    await page.locator('[data-collection-tab][data-collection="Backlog"]').click();
    await search.fill("Sample 001");
    await button("Save as smart collection").click();
    await page.getByText("300 games match these rules across your library. Search text and the current collection aren’t saved.").waitFor();
    await page.keyboard.press("Escape");
    await page.locator('[data-collection-tab][data-collection=""]').click();
    await search.fill("");
    const list = page.locator(".library-table-wrap");
    await page.locator('[data-game-id="2"]').waitFor();
    await list.evaluate(el => { el.scrollTop = el.scrollHeight; });
    await page.locator('[data-game-id="1"]').waitFor({state: "detached"});
    await search.focus();
    await page.getByText("Down Arrow focuses the first result").waitFor();
    await search.press("ArrowDown");
    await page.locator('[data-game-id="1"]:focus').waitFor();
    await search.fill("missing");
    await search.press("ArrowDown");
    await page.locator('input[aria-label="Search games"]:focus').waitFor();
    await page.locator("[data-game-id]").first().waitFor({state: "detached"});
    await search.fill("Sample 299");
    await search.press("ArrowDown");
    await page.locator('[data-game-id="299"]:focus').waitFor();
  } finally {
    await page.evaluate(entries => {
      for (const [k, v] of entries) v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v);
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.reload();
  }
}
