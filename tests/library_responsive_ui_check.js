// SPDX-License-Identifier: GPL-3.0-or-later
// Run from an isolated playwright-cli session on the Vite Library page.
async page => {
  const keys = ["wlib-interface-scale", "wlib-tv-mode", "wlib-mock-games", "wlib-library-view-state"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const viewport = page.viewportSize();
  try {
    for (const [width, height, scale, tv] of [[800, 600, 150, false], [800, 600, 100, false], [1200, 800, 100, false], [1280, 800, 100, true]]) {
      await page.setViewportSize({width, height});
      await page.evaluate(({scale, tv}) => {
        localStorage.setItem("wlib-interface-scale", String(scale));
        localStorage.setItem("wlib-tv-mode", tv ? "on" : "off");
        localStorage.setItem("wlib-mock-games", JSON.stringify(Array.from({length: 301}, (_, i) => ({
          id: i + 1, title: "Game " + String(i + 1).padStart(3, "0"), exe_path: "/mock/game",
          version: "Season 2, Episode 9 (Part 1)", latest_version: "Season 2, Episode 9 (Part 2)",
          last_played_version: "0.5", play_status: "Waiting for update",
          launch_targets: [{id: i + 1, game_id: i + 1, label: "Alternate", exe_path: "/mock/alt", sort_order: 0}],
        }))));
        localStorage.setItem("wlib-library-view-state", JSON.stringify({
          layoutMode: "list", filterCollection: "Updates available", isFiltersCollapsed: true, sortBy: "title", sortDir: "asc",
        }));
      }, {scale, tv});
      await page.reload();
      await page.getByRole("button", {name: "Select", exact: true}).click();
      const row = page.locator(".game-row").first();
      await row.locator(".row-title-btn").click();
      await row.focus();
      await page.keyboard.press("Tab");
      await page.locator(".library-version-tip").filter({hasText: /Part 1.*Part 2/}).waitFor({timeout: 2000});
      const list = page.locator(".library-table-wrap");
      await list.evaluate(el => {
        const box = selector => el.querySelector(selector).getBoundingClientRect();
        if (el.scrollWidth > el.clientWidth || box(".table-target-select").right > el.getBoundingClientRect().right)
          throw new Error("Launch actions overflow the list");
        if (box("thead").height + 2 * box(".game-row").height > el.getBoundingClientRect().height + 1)
          throw new Error("List collapsed in selection mode");
        for (const selector of [".row-version-text", ".update-marker-version"]) {
          const text = el.querySelector(selector);
          if (text.clientWidth < 32 || getComputedStyle(text).direction !== "rtl")
            throw new Error("The version suffix is missing");
        }
        document.activeElement.blur();
        el.scrollTop = el.scrollHeight;
      });
      await page.locator('.game-row[data-game-id="301"]').waitFor({timeout: 2000});
      await page.waitForFunction(() => document.querySelectorAll(".game-row").length < 100, null, {timeout: 2500});
    }
  } finally {
    await page.evaluate(entries => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.reload();
  }
}
