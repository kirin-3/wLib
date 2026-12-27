// SPDX-License-Identifier: GPL-3.0-or-later
// playwright-cli run-code --filename tests/no_tags_filter_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ["wlib-mock-games", "wlib-library-view-state", "wlib-mock-settings", "wlib-mock-smart-collections"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const viewport = page.viewportSize();
  const button = name => page.getByRole("button", { name, exact: true });
  const section = page.locator("#library-filter-tags");
  const pill = section.locator(".filter-pill").filter({ hasText: "No tags" });
  const main = pill.locator(".filter-pill-main");
  const chip = button("Remove filter Tag: No tags");
  const game = id => page.locator(`[data-game-id="${id}"]`).first();
  const state = async expected => {
    check(await pill.getAttribute("data-filter-state") === expected, "Expected " + expected);
    check(await game(1).isVisible() === (expected !== "exclude"), "Wrong untagged game visibility");
    check(await game(2).isVisible() === (expected !== "include"), "Wrong tagged game visibility");
  };

  try {
    await page.setViewportSize({ width: 1400, height: 900 });
    await page.evaluate(keys => {
      keys.forEach(key => localStorage.removeItem(key));
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Alpha", exe_path: "/alpha", developer: "Studio X", language: "Japanese", tags: "" },
        { id: 2, title: "Beta", exe_path: "/beta", tags: "Sandbox, Adventure" },
      ]));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "grid", isFiltersCollapsed: false }));
    }, keys);
    await page.reload();
    await main.waitFor();
    check(await pill.locator(".filter-pill-count").innerText() === "1", "Count ignores automatic tags");
    await main.click();
    await state("include");
    await page.mouse.move(0, 0);
    const search = section.getByLabel("Search tags");
    await search.fill("san");
    await main.waitFor();
    check(await section.locator("input + .filter-pill-list:has(.tag-pill) + .filter-tag-list").count() === 1,
      "No tags stays between search and list");
    check(await section.locator(".filter-tag-list .tag-pill").count() === 1, "Only Sandbox matches");
    await main.click({ button: "right" });
    await main.press("Shift+F10");
    check(!await page.getByRole("menu", { name: /^Color for/ }).count(), "No color picker");
    await state("include");
    await chip.click();
    await state("neutral");
    await main.click({ modifiers: ["Alt"] });
    await state("exclude");
    await button("Remove filter Excluded tag: No tags").click();
    await state("neutral");
    await main.press("-");
    await state("exclude");
    await main.press("-");
    await state("neutral");
    await main.click();
    await button("Clear tag filters").click();
    await state("neutral");
    await main.press("Enter");
    await state("include");
    await main.press("Space");
    await state("neutral");
    await main.click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-library-view-state")).filterGroups[0].filterTags.includes("\u0000none"));
    await page.reload();
    await chip.waitFor();
    await state("include");
    await button("Save as smart collection").click();
    await page.getByLabel("Smart collection name").fill("Needs tags");
    await button("Save").click();
    await page.locator('[data-collection-tab][data-collection="Needs tags"]').click();
    await state("include");
    check(await main.getAttribute("aria-disabled") === "true", "Smart rule locks No tags");

    await game(1).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: "Add tags", exact: true }).click();
    await dialog.getByPlaceholder("Add a tag…").fill("Adventure");
    await dialog.getByRole("button", { name: "Add tag", exact: true }).click();
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await pill.locator(".filter-pill-count").filter({ hasText: /^0$/ }).waitFor();
    check(!await game(1).isVisible(), "Tagged game leaves the smart tab");
    await page.locator('[data-collection-tab][data-collection=""]').click();
    await game(2).waitFor();
    check(!await pill.count(), "Neutral pill hidden at zero");

    // Cleared at zero, the pill goes away and the focus moves to the tag search.
    await page.evaluate(() => localStorage.setItem("wlib-library-view-state", JSON.stringify({
      layoutMode: "grid", isFiltersCollapsed: false, filterGroups: [{ filterTags: ["\u0000none"] }],
    })));
    await page.reload();
    await pill.locator(".filter-pill-count").filter({ hasText: /^0$/ }).waitFor();
    await main.press("Enter");
    await pill.waitFor({ state: "detached" });
    check(await search.evaluate(input => input === document.activeElement), "Focus moves to the tag search");
    return "PASS: No tags";
  } finally {
    await page.evaluate(items => {
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.reload();
  }
}
