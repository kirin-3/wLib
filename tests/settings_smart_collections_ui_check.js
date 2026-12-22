// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite dev server with: playwright-cli run-code --filename tests/settings_smart_collections_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-mock-smart-collections",
    "wlib-library-view-state",
  ];
  const previous = await page.evaluate((ks) => ks.map((k) => [k, localStorage.getItem(k)]), keys);

  try {
    await page.evaluate(() => {
      localStorage.removeItem("wlib-mock-settings");
      localStorage.setItem("wlib-mock-smart-collections", "demo");
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Alpha", exe_path: "/games/alpha/game.sh", engine: "Ren'Py", play_status: "Playing", collections: ["Backlog"] },
      ]));
    });
    await page.reload();
    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await page.getByRole("heading", { name: "Settings", exact: true }).waitFor();

    const manualGroup = page.getByRole("group", { name: "Manual" });
    const smartGroup = page.getByRole("group", { name: "Smart" });
    await manualGroup.waitFor();
    await smartGroup.waitFor();
    check(await manualGroup.getByText("Backlog", { exact: true }).count() === 1, "Manual group lists Backlog");
    check(await smartGroup.getByText("Ren'Py now", { exact: true }).count() === 1, "Smart group lists Ren'Py now");
    check(await smartGroup.getByText("Binge", { exact: true }).count() === 1, "Smart group lists Binge");

    // Reorder smart collection: move Binge up before Ren'Py now, then verify tab order in Library.
    await smartGroup.getByRole("button", { name: "Move smart collection Binge up", exact: true }).click();
    await page.getByRole("link", { name: "Library", exact: true }).click();
    await page.locator('[data-collection-tab][data-collection-kind="smart"]').first().waitFor();
    const smartOrder = await page
      .locator('[data-collection-tab][data-collection-kind="smart"]')
      .evaluateAll((els) => els.map((el) => el.dataset.collection));
    check(
      JSON.stringify(smartOrder) === JSON.stringify(["Binge", "Ren'Py now"]),
      `Expected smart tab order Binge, Ren'Py now; got ${JSON.stringify(smartOrder)}`,
    );

    // Return to Settings: rename refuses manual clash and accepts unique name; remove works.
    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await smartGroup.waitFor();
    await smartGroup.locator(".ui-card-row").first().getByRole("button", { name: "Rename smart collection Binge", exact: true }).click();
    const renameInput = smartGroup.getByLabel("Rename smart collection Binge");
    await renameInput.fill("Backlog");
    await smartGroup.getByRole("button", { name: "Save", exact: true }).click();
    await page.getByText(/A collection named 'Backlog' already exists/).waitFor();
    await renameInput.fill("Binge list");
    await smartGroup.getByRole("button", { name: "Save", exact: true }).click();
    await smartGroup.getByText("Binge list", { exact: true }).waitFor();

    await smartGroup.getByRole("button", { name: "Remove smart collection Binge list", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove", exact: true }).click();
    check(await smartGroup.getByText("Binge list", { exact: true }).count() === 0, "Removed smart collection gone");

    // Settings search for "saved filter" and "smart collection" finds the Collections row.
    const searchInput = page.locator("#settings-search-desktop, #settings-search-mobile").locator("visible=true").first();
    for (const term of ["saved filter", "smart collection"]) {
      await searchInput.fill(term);
      await page.waitForTimeout(150);
      const visible = await page.locator('[data-settings-row="general-static-3"]').isVisible();
      check(visible, `Settings search for "${term}" must show the Collections row`);
    }
    await searchInput.fill("");

    return "PASS: Settings Manual/Smart collection groups, reorder, rename, delete, and search keywords";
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
