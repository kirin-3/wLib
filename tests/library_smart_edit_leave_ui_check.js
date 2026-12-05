// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite dev server with: playwright-cli run-code --filename tests/library_smart_edit_leave_ui_check.js
// Leaving the Library with unsaved smart collection rule edits asks first.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-smart-collections", "wlib-library-view-state"];
  const previous = await page.evaluate((ks) => ks.map((k) => [k, localStorage.getItem(k)]), keys);
  try {
    await page.goto("http://localhost:5173/#/");
    await page.evaluate(() => {
      localStorage.removeItem("wlib-mock-smart-collections");
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Alpha", exe_path: "/g/a.sh", engine: "Ren'Py", play_status: "Playing" },
        { id: 2, title: "Beta", exe_path: "/g/b.sh", engine: "Unity", play_status: "Playing" },
      ]));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ collections: [], library_filter_presets: [
        { name: "Ren'Py now", filterEngines: ["Ren'Py"], filterStatuses: ["Playing"], sortBy: "title", sortDir: "asc" },
      ] }));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "list", sortBy: "title", sortDir: "asc", isFiltersCollapsed: false }));
    });
    await page.reload();
    const smartTab = page.locator('[data-collection-tab][data-collection-kind="smart"]').first();
    await smartTab.waitFor();
    const name = await smartTab.getAttribute("data-collection");
    await page.getByRole("button", { name: "Alpha", exact: true }).waitFor();
    await smartTab.click({ button: "right" });
    await page.getByRole("menu", { name: "Actions for smart collection Ren'Py now" }).getByRole("menuitem", { name: "Edit rules", exact: true }).click();
    const chip = page.getByRole("button", { name: "Remove filter Status: Playing", exact: true });
    await chip.waitFor();
    await chip.click();
    // Dirty draft: leaving the page must ask.
    await page.locator('a[href="#/settings"]').click();
    const stay = page.getByRole("button", { name: "Stay" });
    await stay.waitFor({ timeout: 5000 });
    await stay.click();
    check(page.url().endsWith("#/"), "Stay keeps the Library");
    check(await page.getByRole("region", { name: "Editing smart collection Ren'Py now" }).count() === 1, "Edit bar still shown after Stay");
    await page.locator('a[href="#/settings"]').click();
    await page.getByRole("button", { name: "Discard" }).click();
    await page.waitForURL(/#\/settings/);
    // Clean edit mode: leaving does not ask.
    await page.goto("http://localhost:5173/#/");
    const tab = page.locator(`[data-collection-tab][data-collection-kind="smart"][data-collection="${name}"]`);
    // The route fade can still show the old Library page, which is about to be removed.
    await page.waitForFunction(() => !document.querySelector(".fade-leave-active, .fade-enter-active")
      && [...document.querySelectorAll("button")].some((button) => button.textContent.trim() === "Alpha"));
    await page.getByRole("button", { name: "Alpha", exact: true }).waitFor();
    await tab.click({ button: "right" });
    await page.getByRole("menu", { name: "Actions for smart collection Ren'Py now" }).getByRole("menuitem", { name: "Edit rules", exact: true }).click();
    await page.getByRole("button", { name: "Remove filter Status: Playing", exact: true }).waitFor();
    await page.locator('a[href="#/settings"]').click();
    await page.waitForURL(/#\/settings/, { timeout: 5000 });
    return `route-leave OK (${name})`;
  } finally {
    await page.evaluate((items) => { for (const [k, v] of items) v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); }, previous);
    await page.goto("http://localhost:5173/#/");
  }
}
