// SPDX-License-Identifier: GPL-3.0-or-later
// Open the Vite app in an isolated browser session, then run:
// playwright-cli run-code --filename tests/library_recent_activity_ui_check.js
async (page) => {
  const keys = ["wlib-mock-games", "wlib-library-view-state"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const menu = page.getByRole("menu", { name: "View options" });
  const openView = async () => {
    await page.getByRole("button", { name: /^View: / }).click();
    await menu.waitFor();
  };
  const option = (name) => menu.getByRole("menuitemradio", { name, exact: true });
  const choose = async (name) => {
    await openView();
    await option(name).click();
    await menu.waitFor({ state: "hidden" });
  };
  const waitForOrder = (ids) => page.waitForFunction((ids) => {
    const displayed = [...document.querySelectorAll("[data-game-id]")].map(game => Number(game.dataset.gameId));
    return displayed.join(",") === ids.join(",");
  }, ids);

  try {
    await page.evaluate(async () => {
      const { RECENT_ACTIVITY_MOCK_GAMES } = await import("/src/services/mock/games.ts");
      localStorage.setItem("wlib-mock-games", JSON.stringify(RECENT_ACTIVITY_MOCK_GAMES));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "grid" }));
    });
    await page.reload();
    await waitForOrder([1, 2, 3]);

    for (const layout of ["Grid", "List", "Compact", "Banner"]) {
      await choose(layout);
      await choose("Recent activity");
      await waitForOrder([2, 3, 1]);
      await choose("Least recent first");
      await waitForOrder([1, 3, 2]);
      await choose("Title");
      await waitForOrder([1, 2, 3]);
    }

    await choose("Recent activity");
    await waitForOrder([2, 3, 1]);
    await page.waitForFunction(() => {
      const view = JSON.parse(localStorage.getItem("wlib-library-view-state") || "{}");
      return view.sortBy === "recent_activity" && view.sortDir === "desc";
    });
    await page.reload();
    await waitForOrder([2, 3, 1]);
    return "Recent activity sorted in both directions in all four layouts and survived reload.";
  } finally {
    await page.evaluate(entries => {
      for (const [key, value] of entries) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.reload();
  }
}
