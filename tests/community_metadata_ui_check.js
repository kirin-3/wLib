// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite mock app with playwright-cli run-code --filename tests/community_metadata_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const keys = ["wlib-mock-games", "wlib-theme", "wlib-ui-motion"];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  try {
    for (const theme of ["light", "dark"]) {
      await page.evaluate(theme => {
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-mock-games", JSON.stringify([{
          id: 91, exe_path: "/game", title: "Community fixture", f95_url: "https://f95zone.to/threads/12345/",
          links: [{ source: "ryuugames", id: "73", url: "https://www.ryuugames.com/?p=73" }],
        }]));
      }, theme);
      await page.reload();
      await page.locator('[data-game-id="91"]').click();
      const dialog = page.getByRole("dialog").first();
      await dialog.getByTestId("sources-manage-toggle").click();
      const details = dialog.locator("[data-source-observations]");
      await details.first().waitFor();
      const labels = await details.allInnerTexts();
      check(labels.some(s => s.includes("Released 2025-08-07") && s.includes("Thread updated 2026-11-17")), "date meanings");
      const ryuu = dialog.locator(".source-row").filter({ hasText: "Original language" }).first();
      await ryuu.getByRole("button", { name: "Turn off" }).press("Enter");
      await details.filter({ hasText: "Original language" }).waitFor({ state: "hidden" });
      await dialog.getByTestId("source-listings").locator("summary").click();
      const row = id => dialog.locator('[data-listing="animesharing:' + id + '"]');
      await row("2012345").waitFor();
      check((await row("2012345").innerText()).includes("Uploader label: English"), "English listing");
      check((await row("2112345").innerText()).includes("Uploader label: Japanese"), "Japanese listing");
      check(!await row("1912345").locator("[data-listing-observations]").count(), "missing evidence");
      check(!await dialog.locator("[data-listing-preview]").count(), "unqualified preview");
      await page.keyboard.press("Escape");
    }
    return "Community metadata checks passed in both themes";
  } finally {
    await page.evaluate(([keys, values]) => keys.forEach((key, i) => {
      if (values[i] === null) localStorage.removeItem(key);
      else localStorage.setItem(key, values[i]);
    }), [keys, old]);
  }
}
