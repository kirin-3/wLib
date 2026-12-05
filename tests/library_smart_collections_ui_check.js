// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite dev server with: playwright-cli run-code --filename tests/library_smart_collections_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-mock-smart-collections",
    "wlib-library-view-state",
    "wlib-theme",
  ];
  const previous = await page.evaluate((ks) => ks.map((k) => [k, localStorage.getItem(k)]), keys);
  const tab = (kind, name) =>
    page.locator(`[data-collection-tab][data-collection-kind="${kind}"][data-collection="${name}"]`);

  try {
    await page.evaluate(() => {
      localStorage.removeItem("wlib-mock-settings");
      localStorage.setItem("wlib-mock-smart-collections", "demo");
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        {
          id: 1, title: "Alpha", exe_path: "/games/alpha/game.sh", engine: "Ren'Py",
          play_status: "Playing", rating: "4.2 (100 reviews)", rating_count: 100,
          tags: "sandbox", collections: ["Backlog"], last_played: "2026-10-01",
        },
        {
          id: 2, title: "Beta", exe_path: "/games/beta/game.sh", engine: "Ren'Py",
          play_status: "Playing", rating: "4.9 (200 reviews)", rating_count: 200,
          tags: "romance", collections: [], last_played: "2026-10-05",
        },
        {
          id: 3, title: "Gamma", exe_path: "/games/gamma/game.sh", engine: "Unity",
          play_status: "Completed", rating: "4.0 (50 reviews)", rating_count: 50,
          tags: "sandbox", collections: [], last_played: "2026-10-02",
        },
      ]));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({
        layoutMode: "list", sortBy: "title", sortDir: "asc", isFiltersCollapsed: false,
      }));
    });
    await page.reload();
    await page.getByRole("button", { name: "Alpha", exact: true }).waitFor();

    // 1. Tab order, divider, sparkle mark, and counts.
    const tabMeta = await page.locator("[data-collection-tab]").evaluateAll((els) =>
      els.map((el) => ({
        name: el.dataset.collection || "",
        kind: el.dataset.collectionKind || "manual",
        hasSparkle: !!el.querySelector(".collection-smart-mark"),
        count: el.querySelector(".collection-count")?.textContent?.trim() || "",
      })),
    );
    check(
      JSON.stringify(tabMeta.map((t) => `${t.kind}:${t.name}`)) ===
        JSON.stringify(["manual:", "manual:Backlog", "smart:Ren'Py now", "smart:Binge"]),
      `Unexpected tab order: ${JSON.stringify(tabMeta)}`,
    );
    check(tabMeta[1].count === "1" && !tabMeta[1].hasSparkle, "Manual Backlog count and mark");
    check(tabMeta[2].count === "2" && tabMeta[2].hasSparkle, "Smart Ren'Py now count and mark");
    check(tabMeta[3].count === "0" && tabMeta[3].hasSparkle, "Smart Binge count and mark");
    check(await page.locator(".collection-tab-divider").count() === 1, "Divider between manual and smart tabs");

    // 2. Filters pane starts with Quick filters and has no Saved filters section.
    check(await page.getByRole("button", { name: "Saved filters", exact: true }).count() === 0, "No Saved filters section in pane");
    const firstSectionText = await page.locator("aside .filter-section-toggle").first().textContent();
    check(firstSectionText?.trim() === "Quick filters", `Pane should start with Quick filters, got: ${firstSectionText}`);

    // 3. Smart tab scopes view, tab sort applies, and user filter does not change smart count.
    await tab("smart", "Ren'Py now").click();
    check(await page.getByRole("button", { name: /^View: List, sorted by F95 rating \(adjusted\), Highest first/ }).count() === 1, "Smart tab applies weighted rating sort");
    const firstRowTitle = await page.locator("tbody tr button").first().textContent();
    check(firstRowTitle?.trim() === "Beta", `Highest weighted rating should come first, got: ${firstRowTitle}`);
    check(await page.getByRole("button", { name: "Gamma", exact: true }).count() === 0, "Smart tab excludes non-matching Unity game");

    // Filter by tag "sandbox" inside the smart tab: view narrows to Alpha, count stays 2, and chip row hides Save as smart collection.
    await page.getByRole("button", { name: /^sandbox\b/ }).click();
    check(await page.getByRole("button", { name: "Alpha", exact: true }).count() === 1, "Alpha matches tag inside smart tab");
    check(await page.getByRole("button", { name: "Beta", exact: true }).count() === 0, "Beta filtered out by user tag");
    const smartCountNow = await tab("smart", "Ren'Py now").locator(".collection-count").textContent();
    check(smartCountNow?.trim() === "2", `Smart tab count must ignore user filters, got: ${smartCountNow}`);
    check(await page.getByRole("button", { name: "Save as smart collection", exact: true }).count() === 0, "Chip row hides Save as smart collection inside smart tab");

    // 4. Sort change inside smart tab does not overwrite normal sort preference.
    await page.getByRole("button", { name: "Last played", exact: true }).click();
    check(await page.getByRole("button", { name: /^View: List, sorted by Last played/ }).count() === 1, "Sort changed inside smart tab");
    await tab("manual", "").click();
    check(await page.getByRole("button", { name: /^View: List, sorted by Title, A to Z/ }).count() === 1, "Leaving smart tab restores Title A to Z");
    await page.reload();
    await page.getByRole("button", { name: "Alpha", exact: true }).waitFor();
    check(await page.getByRole("button", { name: /^View: List, sorted by Title, A to Z/ }).count() === 1, "After reload All is still Title A to Z");

    // 5. Empty smart tab shows expected copy and Edit rules button.
    await page.getByRole("button", { name: "Clear all", exact: true }).click();
    await tab("smart", "Binge").click();
    await page.getByText("No games match the rules of Binge").waitFor();
    await page.getByRole("button", { name: "Edit rules", exact: true }).waitFor();
    check(await page.getByRole("button", { name: /^View: List, sorted by Title, A to Z/ }).count() === 1, "Smart tab with no stored sort keeps normal sort");

    // 6. "+" create menu offers smart collection only when filters are active and outside smart tabs.
    await tab("manual", "").click();
    await page.getByRole("button", { name: "New collection", exact: true }).click();
    const createMenu = page.getByRole("menu", { name: "Create collection" });
    await createMenu.waitFor();
    check(await createMenu.getByRole("menuitem", { name: "New collection", exact: true }).count() === 1, "New collection offered");
    check(await createMenu.getByRole("menuitem", { name: "New smart collection from current filters", exact: true }).count() === 0, "Smart option hidden with no filters");
    await page.keyboard.press("Escape");

    // Turn on a filter -> "+" menu offers smart collection creation.
    await page.getByRole("button", { name: /^Unity\b/ }).click();
    await page.getByRole("button", { name: "New collection", exact: true }).click();
    await createMenu.getByRole("menuitem", { name: "New smart collection from current filters", exact: true }).click();
    await page.getByLabel("New smart collection name").fill("Unity picks");
    await page.getByRole("button", { name: "Create smart collection", exact: true }).click();
    await tab("smart", "Unity picks").waitFor();
    check(await tab("smart", "Unity picks").getAttribute("aria-selected") === "true", "Creating smart collection selects its tab");
    check(await page.getByRole("button", { name: "Clear all", exact: true }).count() === 0, "Creating smart collection clears user filter chips");

    // 7. Smart tab right-click menu: Rename (refuses manual clash, succeeds otherwise) and Delete (deleting selected selects All).
    await tab("smart", "Unity picks").click();
    await tab("smart", "Unity picks").click({ button: "right" });
    const tabMenu = page.getByRole("menu", { name: "Actions for smart collection Unity picks" });
    await tabMenu.waitFor();
    await tabMenu.getByRole("menuitem", { name: "Rename", exact: true }).click();
    const renameInput = page.locator("[data-rename-input]");
    await renameInput.fill("Backlog");
    await renameInput.press("Enter");
    await page.getByText(/A collection named 'Backlog' already exists/).waitFor();
    await renameInput.fill("Unity games");
    await renameInput.press("Enter");
    await tab("smart", "Unity games").waitFor();
    check(await tab("smart", "Unity games").getAttribute("aria-selected") === "true", "Renamed smart tab stays selected");

    // Shift+F10 opens menu too -> Delete selected smart tab -> selects All.
    await tab("smart", "Unity games").focus();
    await page.keyboard.press("Shift+F10");
    await page.getByRole("menu", { name: "Actions for smart collection Unity games" }).getByRole("menuitem", { name: "Delete", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }).click();
    check(await tab("smart", "Unity games").count() === 0, "Deleted smart tab gone");
    check(await tab("manual", "").getAttribute("aria-selected") === "true", "Deleting selected smart tab selects All");

    // 8. Membership pickers list only manual collections (game right-click menu, bulk bar, Game Detail).
    await page.getByRole("button", { name: "Alpha", exact: true }).click({ button: "right" });
    const gameMenu = page.getByRole("dialog", { name: "Actions for Alpha" });
    await gameMenu.getByRole("button", { name: /Collections/ }).click();
    check(await gameMenu.getByText("Backlog").count() >= 1, "Game menu lists manual Backlog");
    check(await gameMenu.getByText("Ren'Py now").count() === 0, "Game menu excludes smart collections");
    await page.keyboard.press("Escape");

    await page.getByRole("button", { name: "Select", exact: true }).click();
    await page.locator("[data-game-id]").first().click();
    const bulkBar = page.getByRole("region", { name: "Bulk actions" });
    await bulkBar.getByRole("button", { name: "Collections", exact: true }).click();
    check(await bulkBar.getByText("Backlog").count() >= 1, "Bulk bar lists manual Backlog");
    check(await bulkBar.getByText("Ren'Py now").count() === 0, "Bulk bar excludes smart collections");
    await bulkBar.getByRole("button", { name: "Done", exact: true }).click();

    await page.getByRole("button", { name: "Alpha", exact: true }).click();
    const detail = page.getByRole("dialog");
    await detail.waitFor();
    await detail.getByRole("button", { name: "+ Collection", exact: true }).click();
    await detail.getByRole("menuitemcheckbox", { name: /Backlog/ }).waitFor();
    check(await detail.getByRole("menuitemcheckbox", { name: /Ren'Py now/ }).count() === 0, "Game Detail excludes smart collections");
    await page.keyboard.press("Escape");
    await page.keyboard.press("Escape");

    // 9. Same-name clash fixture keeps manual and smart tabs apart across reload.
    await page.evaluate(() => {
      localStorage.removeItem("wlib-mock-settings");
      localStorage.setItem("wlib-mock-smart-collections", "clash");
    });
    await page.reload();
    await tab("manual", "Backlog").waitFor();
    await tab("smart", "Backlog").waitFor();
    check(await tab("manual", "Backlog").locator(".collection-count").textContent() === "1", "Clash manual Backlog count is 1");
    check(await tab("smart", "Backlog").locator(".collection-count").textContent() === "2", "Clash smart Backlog count is 2");
    await tab("smart", "Backlog").click();
    await page.reload();
    await tab("smart", "Backlog").waitFor();
    check(await tab("smart", "Backlog").getAttribute("aria-selected") === "true", "Reload restores smart Backlog");
    check(await tab("manual", "Backlog").getAttribute("aria-selected") === "false", "Reload keeps manual Backlog unselected");

    // 10. Both light and dark themes render cleanly.
    const themeToggle = page.getByRole("button", { name: /^Theme: / });
    for (const theme of ["light", "dark"]) {
      const wanted = `Theme: ${theme === "dark" ? "Dark" : "Light"}.`;
      for (let step = 0; step < 3 && !(await themeToggle.getAttribute("aria-label")).startsWith(wanted); step++) {
        await themeToggle.click();
      }
      check((await themeToggle.getAttribute("aria-label")).startsWith(wanted), `${theme} theme selected`);
      check(await tab("smart", "Backlog").isVisible(), `Smart tab visible in ${theme} theme`);
    }

    return "PASS: smart collection tabs, counts, sort, menus, clash handling, and themes";
  } finally {
    await page.evaluate((items) => {
      for (const [key, value] of items) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.reload();
  }
}
