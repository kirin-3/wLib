// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite dev server with: playwright-cli run-code --filename tests/library_smart_edit_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-mock-smart-collections",
    "wlib-library-view-state",
    "wlib-theme",
    "wlib-interface-scale",
  ];
  const previous = await page.evaluate((ks) => ks.map((k) => [k, localStorage.getItem(k)]), keys);
  const tab = (kind, name) =>
    page.locator(`[data-collection-tab][data-collection-kind="${kind}"][data-collection="${name}"]`);

  try {
    await page.evaluate(() => {
      localStorage.removeItem("wlib-mock-smart-collections");
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        {
          id: 1, title: "Alpha", exe_path: "/games/alpha/game.sh", engine: "Ren'Py",
          play_status: "Playing", tags: "sandbox", rating: "4.5 (100 reviews)", rating_count: 100,
        },
        {
          id: 2, title: "Beta", exe_path: "/games/beta/game.sh", engine: "Ren'Py",
          play_status: "Completed", tags: "romance", rating: "4.8 (100 reviews)", rating_count: 100,
        },
        {
          id: 3, title: "Gamma", exe_path: "/games/gamma/game.sh", engine: "Unity",
          play_status: "Playing", tags: "sandbox", rating: "4.1 (100 reviews)", rating_count: 100,
        },
      ]));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({
        collections: ["Backlog"],
        library_filter_presets: [
          {
            name: "Ren'Py now",
            filterEngines: ["Ren'Py", "Wolf RPG"],
            filterStatuses: ["Playing"],
            sortBy: "title",
            sortDir: "asc",
          },
        ],
      }));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({
        layoutMode: "list", sortBy: "title", sortDir: "asc", filterTags: ["sandbox"], isFiltersCollapsed: false,
      }));
    });
    await page.reload();
    await page.getByRole("button", { name: "Alpha", exact: true }).waitFor();

    // User's own Tag: sandbox chip is active before editing.
    await page.getByRole("button", { name: "Remove filter Tag: sandbox", exact: true }).waitFor();

    // Open smart tab right-click menu -> Edit rules.
    await tab("smart", "Ren'Py now").click({ button: "right" });
    await page.getByRole("menu", { name: "Actions for smart collection Ren'Py now" })
      .getByRole("menuitem", { name: "Edit rules", exact: true }).click();

    const editBar = page.getByRole("region", { name: "Editing smart collection Ren'Py now" });
    await editBar.waitFor();
    check((await editBar.getAttribute("data-controller-group")) !== null, "Edit bar has data-controller-group");
    check((await editBar.locator("[data-controller-primary]").count()) >= 1, "Edit bar has controller primary button");

    // Chip row shows rules including unknown engine Wolf RPG, hides user's sandbox chip, Clear all, and Save as smart collection.
    await page.getByRole("button", { name: "Remove filter Engine: Wolf RPG", exact: true }).waitFor();
    await page.getByRole("button", { name: "Remove filter Engine: Ren'Py", exact: true }).waitFor();
    await page.getByRole("button", { name: "Remove filter Status: Playing", exact: true }).waitFor();
    check(await page.getByRole("button", { name: "Remove filter Tag: sandbox", exact: true }).count() === 0, "User filter chip hidden in edit mode");
    check(await page.getByRole("button", { name: "Clear all", exact: true }).count() === 0, "Clear all hidden in edit mode");
    check(await page.getByRole("button", { name: "Save as smart collection", exact: true }).count() === 0, "Save as smart collection hidden in edit mode");

    // Removing Status: Playing immediately widens the view to include Beta (Completed Ren'Py).
    check(await page.getByRole("button", { name: "Beta", exact: true }).count() === 0, "Beta hidden before widening");
    await page.getByRole("button", { name: "Remove filter Status: Playing", exact: true }).click();
    await page.getByRole("button", { name: "Beta", exact: true }).waitFor();

    // Removing every remaining rule disables Save and Save as new and shows the reason.
    await page.getByRole("button", { name: "Remove filter Engine: Wolf RPG", exact: true }).click();
    await page.getByRole("button", { name: "Remove filter Engine: Ren'Py", exact: true }).click();
    await editBar.getByText("A smart collection needs at least one rule.").waitFor();
    check(await editBar.getByRole("button", { name: "Save", exact: true }).isDisabled(), "Save disabled with no rules");
    check(await editBar.getByRole("button", { name: "Save as new", exact: true }).isDisabled(), "Save as new disabled with no rules");

    // Cancel with unsaved edits asks -> Stay keeps editing, Discard cancels and restores user's sandbox filter.
    await editBar.getByRole("button", { name: "Cancel", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.waitFor();
    check(await dialog.getByRole("button", { name: "Save", exact: true }).isDisabled(), "Dialog Save disabled with no rules");
    await dialog.getByRole("button", { name: "Stay", exact: true }).click();
    check(await editBar.isVisible(), "Stay keeps edit mode open");

    await editBar.getByRole("button", { name: "Cancel", exact: true }).click();
    await dialog.getByRole("button", { name: "Discard", exact: true }).click();
    check(await editBar.count() === 0, "Discard closes edit mode");
    await page.getByRole("button", { name: "Remove filter Tag: sandbox", exact: true }).waitFor();

    // Edit again: remove unknown Wolf RPG and Save -> user's sandbox filter returns, Wolf RPG is gone.
    await tab("smart", "Ren'Py now").click({ button: "right" });
    await page.getByRole("menu", { name: "Actions for smart collection Ren'Py now" })
      .getByRole("menuitem", { name: "Edit rules", exact: true }).click();
    await page.getByRole("button", { name: "Remove filter Engine: Wolf RPG", exact: true }).click();
    await editBar.getByRole("button", { name: "Save", exact: true }).click();
    check(await editBar.count() === 0, "Save closes edit mode");
    await page.getByRole("button", { name: "Remove filter Tag: sandbox", exact: true }).waitFor();

    // Edit again -> Save as new creates a new smart tab and selects it; original keeps old rules.
    await tab("smart", "Ren'Py now").click({ button: "right" });
    await page.getByRole("menu", { name: "Actions for smart collection Ren'Py now" })
      .getByRole("menuitem", { name: "Edit rules", exact: true }).click();
    check(await page.getByRole("button", { name: "Remove filter Engine: Wolf RPG", exact: true }).count() === 0, "Wolf RPG stayed removed after Save");
    await page.getByRole("button", { name: "Remove filter Status: Playing", exact: true }).click();
    await editBar.getByRole("button", { name: "Save as new", exact: true }).click();
    await editBar.getByLabel("New smart collection name").fill("All Ren'Py");
    await editBar.getByRole("button", { name: "Save", exact: true }).click();
    await tab("smart", "All Ren'Py").waitFor();
    check(await tab("smart", "All Ren'Py").getAttribute("aria-selected") === "true", "Save as new selects new smart tab");
    check((await tab("smart", "All Ren'Py").locator(".collection-count").textContent())?.trim() === "2", "New tab matches 2 Ren'Py games");
    check((await tab("smart", "Ren'Py now").locator(".collection-count").textContent())?.trim() === "1", "Original tab kept Playing rule (count 1)");

    // Unsaved edits when switching tab: Stay, then Discard.
    await tab("smart", "All Ren'Py").click({ button: "right" });
    await page.getByRole("menu", { name: "Actions for smart collection All Ren'Py" })
      .getByRole("menuitem", { name: "Edit rules", exact: true }).click();
    const editAll = page.getByRole("region", { name: "Editing smart collection All Ren'Py" });
    await page.getByRole("button", { name: /^Unity\b/ }).click();
    await tab("manual", "").click();
    await dialog.waitFor();
    await dialog.getByRole("button", { name: "Stay", exact: true }).click();
    check(await editAll.isVisible(), "Stay keeps editing when switching tab");
    await tab("manual", "").click();
    await dialog.getByRole("button", { name: "Discard", exact: true }).click();
    check(await tab("manual", "").getAttribute("aria-selected") === "true", "Discard switches to All");
    check((await tab("smart", "All Ren'Py").locator(".collection-count").textContent())?.trim() === "2", "Discarded edit did not change count");

    // Unsaved edits when leaving route (Settings): Stay, then Save.
    await tab("smart", "All Ren'Py").click({ button: "right" });
    await page.getByRole("menu", { name: "Actions for smart collection All Ren'Py" })
      .getByRole("menuitem", { name: "Edit rules", exact: true }).click();
    await page.getByRole("button", { name: /^Unity\b/ }).click();
    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await dialog.waitFor();
    await dialog.getByRole("button", { name: "Stay", exact: true }).click();
    check(await editAll.isVisible(), "Stay blocks route navigation");
    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await dialog.getByRole("button", { name: "Save", exact: true }).click();
    await page.getByRole("heading", { name: "Settings", exact: true }).waitFor();

    // Return to Library and verify edit saved (count is now 3: Alpha + Beta + Gamma).
    await page.getByRole("link", { name: "Library", exact: true }).click();
    await tab("smart", "All Ren'Py").waitFor();
    check((await tab("smart", "All Ren'Py").locator(".collection-count").textContent())?.trim() === "3", "Saved edit before leaving route updated count to 3");

    // Verify edit bar in light and dark themes and at 80% and 150% interface scale.
    await tab("smart", "All Ren'Py").click({ button: "right" });
    await page.getByRole("menu", { name: "Actions for smart collection All Ren'Py" })
      .getByRole("menuitem", { name: "Edit rules", exact: true }).click();
    const themeToggle = page.getByRole("button", { name: /^Theme: / });
    for (const theme of ["light", "dark"]) {
      const wanted = `Theme: ${theme === "dark" ? "Dark" : "Light"}.`;
      for (let step = 0; step < 3 && !(await themeToggle.getAttribute("aria-label")).startsWith(wanted); step++) {
        await themeToggle.click();
      }
      for (const scale of ["80", "150"]) {
        await page.evaluate((s) => {
          document.documentElement.style.zoom = `${Number(s) / 100}`;
        }, scale);
        const box = await editAll.boundingBox();
        check(!!box && box.width > 0 && box.height > 0, `Edit bar visible in ${theme} at ${scale}%`);
      }
    }
    await page.evaluate(() => { document.documentElement.style.zoom = ""; });
    await editAll.getByRole("button", { name: "Cancel", exact: true }).click();

    return "PASS: smart collection edit mode, unknown rules, Save/Save as new/Cancel, leave prompts, themes and scale";
  } finally {
    await page.evaluate((items) => {
      document.documentElement.style.zoom = "";
      for (const [key, value] of items) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.reload();
  }
}
