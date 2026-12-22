// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite dev server with: playwright-cli run-code --filename tests/settings_smart_collections_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-mock-smart-collections",
    "wlib-library-view-state",
    "wlib-mock-save-settings-fail",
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
    check(await manualGroup.locator(".settings-list-name", { hasText: /^Backlog$/ }).count() === 1, "Manual group lists Backlog");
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

    // "Add new games to": None and the manual collections, never a smart one.
    const openSettings = async () => {
      await page.reload();
      await page.getByRole("heading", { name: "Settings", exact: true }).waitFor();
      await manualGroup.waitFor();
    };
    const select = manualGroup.getByLabel("Add new games to", { exact: true });
    const options = () => select.locator("option").allTextContents();
    const chosen = async (expected, when) => {
      await page.waitForFunction((value) => document.querySelector("#settings-new-game-collection")?.value === value, expected)
        .catch(async () => { throw new Error(`${when}: chosen ${JSON.stringify(await select.inputValue())}, expected ${JSON.stringify(expected)}`); });
    };
    check(JSON.stringify(await options()) === JSON.stringify(["None", "Backlog"]), `Choices: ${JSON.stringify(await options())}`);
    await chosen("", "Default");
    await select.selectOption("Backlog");
    await manualGroup.getByText("Saved", { exact: true }).waitFor();
    await openSettings();
    await chosen("Backlog", "After a reload");

    // The choice follows a rename, on the page and in the stored settings.
    await manualGroup.getByRole("button", { name: "Rename Backlog", exact: true }).click();
    await manualGroup.getByLabel("Rename Backlog").fill("Inbox");
    await manualGroup.getByRole("button", { name: "Save", exact: true }).click();
    await manualGroup.getByRole("button", { name: "Rename Inbox", exact: true }).waitFor();
    await chosen("Inbox", "After a rename");
    await openSettings();
    await chosen("Inbox", "After a rename and a reload");

    // A failed save shows at the control, keeps the earlier choice, and can run again.
    await page.evaluate(() => localStorage.setItem("wlib-mock-save-settings-fail", "new_game_collection"));
    await select.selectOption("");
    const retry = manualGroup.getByRole("button", { name: /Try again/ });
    await retry.waitFor();
    await chosen("Inbox", "After a failed save");
    check(await select.getAttribute("aria-invalid") === "true", "A failed save must mark the select");
    await page.evaluate(() => localStorage.removeItem("wlib-mock-save-settings-fail"));
    await retry.click();
    await manualGroup.getByText("Saved", { exact: true }).waitFor();
    await chosen("", "After Try again");
    await select.selectOption("Inbox");
    await manualGroup.getByText("Saved", { exact: true }).waitFor();

    // Removing the chosen collection sets None, which is then the only choice.
    await manualGroup.getByRole("button", { name: "Remove collection Inbox", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove", exact: true }).click();
    await manualGroup.getByText("No manual collections yet.").waitFor();
    await chosen("", "After a removal");
    await openSettings();
    await chosen("", "After a removal and a reload");
    check(JSON.stringify(await options()) === JSON.stringify(["None"]), `Only None without manual collections: ${JSON.stringify(await options())}`);
    check(await smartGroup.getByText("Ren'Py now", { exact: true }).count() === 1, "The smart collection is still there");

    return "PASS: Settings Manual/Smart collection groups, reorder, rename, delete, search keywords, and Add new games to";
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
