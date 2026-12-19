// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite mock app with playwright-cli run-code --filename tests/store_metadata_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const keys = ["wlib-mock-games", "wlib-theme", "wlib-ui-motion"];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  try {
    for (const theme of ["light", "dark"]) {
      await page.evaluate(theme => {
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-mock-games", JSON.stringify([
          {
            id: 92, exe_path: "/game", title: "Store fixture",
            links: [
              { source: "dlsite", id: "RJ01795246", url: "https://www.dlsite.com/maniax/work/=/product_id/RJ01795246.html" },
              { source: "steam", id: "1145360", url: "https://store.steampowered.com/app/1145360/" },
            ],
          },
          {
            id: 93, exe_path: "/game", title: "Older catalog",
            links: [{ source: "steam", id: "9001", url: "https://store.steampowered.com/app/9001/" }],
          },
        ]));
      }, theme);
      await page.reload();
      await page.locator('[data-game-id="92"]').click();
      let dialog = page.getByRole("dialog").first();
      // Listing details are in the source controls (redesign-game-source-management).
      await dialog.getByTestId("sources-manage-toggle").click();
      const details = dialog.locator("[data-source-observations]");
      await details.first().waitFor();
      const labels = (await details.allInnerTexts()).join(" | ");
      check(labels.includes("Publisher: Mock Publisher"), "publisher label: " + labels);
      check(labels.includes("Very Positive (91% of 1,520 reviews)"), "review scale");
      check(labels.includes("Japanese (subtitles only)"), "subtitle-only language");
      check(labels.includes("Editions: PC edition, Android edition"), "editions");
      check(labels.includes("Listing edited 2026-11-28") && labels.includes("File date 2026-11-24"), "date meanings");
      check(!/owned|purchased|installed/i.test(labels), "no ownership wording");
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });
      // A listing an older catalog describes shows no store facts and no error.
      await page.locator('[data-game-id="93"]').click();
      dialog = page.getByRole("dialog").first();
      // Rows and their labels come in the same answer.
      await dialog.getByTestId("sources-manage-toggle").click();
      await dialog.locator("#detail-sources-manage .source-row").filter({ hasText: "Steam" }).first().waitFor();
      check(!await dialog.locator("[data-source-observations]").count(), "older shape gives no labels");
      await page.keyboard.press("Escape");
    }
    return "Store metadata checks passed in both themes";
  } finally {
    await page.evaluate(([keys, values]) => keys.forEach((key, i) => {
      if (values[i] === null) localStorage.removeItem(key);
      else localStorage.setItem(key, values[i]);
    }), [keys, old]);
  }
}
