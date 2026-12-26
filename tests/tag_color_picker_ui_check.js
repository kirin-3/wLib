// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/tag_color_picker_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-platform", "wlib-theme", "wlib-library-view-state"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.setViewportSize({ width: 1200, height: 800 });
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        {
          id: 1,
          title: "Aurora",
          exe_path: "/games/aurora/game.exe",
          version: "1.0",
          engine: "Unity",
          tags: "Adventure, Fantasy",
        },
      ]));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-theme", "dark");
      localStorage.removeItem("wlib-mock-settings");
      // The checks use grid cards; a saved list layout from another check must not leak in.
      localStorage.removeItem("wlib-library-view-state");
    });
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();

    const card = page.locator(".game-card", { hasText: "Aurora" }).first();
    await card.waitFor({ timeout: 5000 });
    await card.click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("heading", { name: "Aurora", exact: true }).waitFor();
    const menu = page.getByRole("menu", { name: /^Color for / });
    const detailTag = dialog.locator(".tag-pill", { hasText: "Adventure" }).first();

    // In the game modal, the picker opens from the tag's menu.
    const openDetailPicker = async () => {
      await detailTag.click({ button: "right" });
      await page.getByRole("menu", { name: "Actions for Adventure" }).getByRole("menuitem", { name: "Set color…", exact: true }).click();
      await menu.waitFor();
    };

    // 1. A click on the picker's own label leaves focus on the document. Escape
    // must still close the picker and leave the game modal open.
    await openDetailPicker();
    await page.evaluate(() => document.activeElement?.blur());
    await page.keyboard.press("Escape");
    await menu.waitFor({ state: "hidden" });
    check(await dialog.isVisible(), "Escape from the tag color picker must leave the game detail modal open");

    // 2. The same focus state must not let Tab reach the modal's focus trap.
    await openDetailPicker();
    await page.evaluate(() => document.activeElement?.blur());
    await page.keyboard.press("Tab");
    await menu.waitFor({ state: "hidden" });
    check(await dialog.isVisible(), "Tab from the tag color picker must leave the game detail modal open");

    // 3. Escape with focus on a swatch continues to close only the picker.
    await openDetailPicker();
    await page.keyboard.press("Escape");
    await menu.waitFor({ state: "hidden" });
    check(await dialog.isVisible(), "Escape on a focused swatch must leave the game detail modal open");

    // By keyboard: Shift+F10, Set color…, and Escape gives focus back to the tag.
    const tagName = detailTag.locator(".tag-name-button");
    await tagName.focus();
    await page.keyboard.press("Shift+F10");
    await page.getByRole("menu", { name: "Actions for Adventure" }).waitFor();
    await page.keyboard.press("End");
    await page.keyboard.press("Enter");
    await menu.waitFor();
    await page.waitForFunction(() => document.activeElement?.getAttribute("role") === "menuitemradio");
    await page.keyboard.press("Escape");
    await menu.waitFor({ state: "hidden" });
    check(await tagName.evaluate((el) => el === document.activeElement), "Escape must give focus back to the tag");
    check(await detailTag.getAttribute("data-tag-color") === null, "Escape must not change the color");

    // 4. Choosing a swatch still applies and saves it.
    await openDetailPicker();
    await menu.getByRole("menuitemradio", { name: "Green", exact: true }).click();
    await menu.waitFor({ state: "hidden" });
    check(
      await detailTag.getAttribute("data-tag-color") === "green",
      "Choosing Green must color the tag in the game detail modal",
    );
    await page.waitForFunction(() => {
      const settings = JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}");
      return settings.tag_colors?.adventure === "green";
    });
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });

    // 5. The library tag filter picker gets the same Escape handling. The tags
    // are in the page once the filters pane has opened.
    await page.getByRole("button", { name: "Filters", exact: true }).click();
    const filterTag = page.locator(".tag-pill", { hasText: "Adventure" }).first();
    await filterTag.waitFor();
    await filterTag.dispatchEvent("contextmenu");
    await menu.waitFor();
    await page.evaluate(() => document.activeElement?.blur());
    await page.keyboard.press("Escape");
    await menu.waitFor({ state: "hidden" });

    // 6. Escape with focus on a swatch also closes the library picker.
    await filterTag.dispatchEvent("contextmenu");
    await menu.waitFor();
    await page.keyboard.press("Escape");
    await menu.waitFor({ state: "hidden" });

    return "PASS: the tag color picker closes on Escape and Tab from any focus state without closing the game detail modal";
  } finally {
    await page.evaluate(previous => {
      delete window.pywebview;
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
