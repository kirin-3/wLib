// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite mock app with playwright-cli run-code --filename tests/vndb_metadata_ui_check.js.
// VNDB work and release evidence (enrich-vndb-metadata): conflicts, a linked
// release, release credits, unclassified versus absent image scores, missing
// optional data, and the attribution in view (not only on hover).
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const keys = ["wlib-mock-games", "wlib-theme", "wlib-ui-motion"];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const attribution = "Data: VNDB (vndb.org), Open Database License";
  // Listing details are in the source controls (redesign-game-source-management).
  const vndbRow = dialog => dialog.locator("#detail-sources-manage .source-row").filter({ hasText: "VNDB" }).first();
  const manage = dialog => dialog.getByTestId("sources-manage-toggle").click();
  try {
    for (const theme of ["light", "dark"]) {
      await page.evaluate(theme => {
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        const vn = (id, title, vnId) => ({
          id, exe_path: "/game", title,
          links: [{ source: "vndb", id: vnId, url: `https://vndb.org/${vnId}` }],
        });
        localStorage.setItem("wlib-mock-games", JSON.stringify([
          vn(94, "VN with releases", "v17"),
          vn(95, "VN without optional data", "v18"),
          vn(96, "VN older catalog", "v91"),
          vn(97, "VN without a linked release", "v12"),
        ]));
      }, theme);
      await page.reload();

      // A linked release gives its value; the conflict stays visible.
      await page.locator('[data-game-id="94"]').click();
      let dialog = page.getByRole("dialog").first();
      await manage(dialog);
      let details = vndbRow(dialog).locator("[data-source-observations]");
      await details.waitFor();
      let text = await details.innerText();
      check(text.includes("Linked release r200: KiriKiri"), "linked release: " + text);
      check(text.includes("Engines differ: KiriKiri (r200), Unity (r201)"), "engine conflict");
      check(text.includes("Release publishers: Mock Publisher (r200)"), "release credits");
      check(text.includes("en (machine, unofficial, patch, partial) [r202]"), "partial patch scope");
      check(text.includes("Screenshots: 6 safe, 2 explicit, 1 not classified"), "screenshot classes");
      check(text.includes("Cover: safe"), "cover class");
      check(text.includes("Titles: ja (original), en, zh-Hans (unofficial)"), "title languages");
      check(text.includes("Length: about 31 h (214 votes)"), "length units");
      const credit = details.getByText(attribution, { exact: false });
      check(await credit.isVisible(), "attribution in view");
      const tip = await details.getAttribute("title");
      check((tip ?? "").startsWith("From VNDB (vndb.org), Open Database License"), "hover source: " + tip);
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });

      // Without a linked release no engine is stated for the game.
      await page.locator('[data-game-id="97"]').click();
      dialog = page.getByRole("dialog").first();
      await manage(dialog);
      details = vndbRow(dialog).locator("[data-source-observations]");
      await details.waitFor();
      text = await details.innerText();
      check(!text.includes("Linked release"), "no edition without a link: " + text);
      check(text.includes("Engines differ"), "alternatives without a link");
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });

      // Unclassified is said; missing optional data says nothing.
      await page.locator('[data-game-id="95"]').click();
      dialog = page.getByRole("dialog").first();
      await manage(dialog);
      details = vndbRow(dialog).locator("[data-source-observations]");
      await details.waitFor();
      text = await details.innerText();
      check(text.includes("Cover: not classified"), "unclassified cover: " + text);
      check(!text.includes("safe"), "never safe without votes");
      check(!/Releases:|Screenshots:|Engine/.test(text), "no optional labels without the package");
      check(text.includes("Length: short"), "length category");
      check(await details.getByText(attribution, { exact: false }).isVisible(), "attribution without packages");
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });

      // An older catalog: the row shows, without labels or errors.
      await page.locator('[data-game-id="96"]').click();
      dialog = page.getByRole("dialog").first();
      await manage(dialog);
      await vndbRow(dialog).waitFor();
      check(!await vndbRow(dialog).locator("[data-source-observations]").count(), "older shape gives no labels");
      await page.keyboard.press("Escape");
    }
    return "VNDB metadata checks passed in both themes";
  } finally {
    await page.evaluate(([keys, values]) => keys.forEach((key, i) => {
      if (values[i] === null) localStorage.removeItem(key);
      else localStorage.setItem(key, values[i]);
    }), [keys, old]);
  }
}
