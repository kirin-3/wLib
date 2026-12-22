// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code against an isolated Vite mock session.
async (page) => {
  // The Vite app the session has open (any host and port).
  const appOrigin = new URL(page.url()).origin;
  const previousUrl = page.url();
  const keys = ["wlib-mock-settings", "wlib-library-view-state", "wlib-mock-games"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  // Seeds the first load only: the script goes away before the check changes data.
  const seed = await page.addInitScript(() => {
    localStorage.setItem("wlib-mock-settings", JSON.stringify({ lc_enabled: false, catalog_enabled: true }));
    localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "list" }));
    localStorage.setItem("wlib-mock-games", JSON.stringify([
      { id: 1, title: "F95 entry", exe_path: "/a", f95_url: "https://f95zone.to/threads/100/" },
      { id: 2, title: "LC entry", exe_path: "/b", f95_url: "https://f95zone.to/threads/101/", lc_url: "https://lewdcorner.com/threads/200/", primary_source: "lc" },
      { id: 3, title: "DLsite entry", exe_path: "/c", links: [{ source: "dlsite", id: "RJ01", url: "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html" }] },
      { id: 4, title: "Steam entry", exe_path: "/d", links: [{ source: "steam", id: "10", url: "https://store.steampowered.com/app/10/" }] },
      { id: 5, title: "Local entry", exe_path: "/e" },
      { id: 6, title: "Ryuugames entry", exe_path: "/f", version: "1.0", latest_version: "1.2", latest_site: "ryuugames", links: [{ source: "ryuugames", id: "42", url: "https://www.ryuugames.com/?p=42" }] },
      { id: 7, title: "LC only", exe_path: "/g", lc_url: "https://lewdcorner.com/threads/201/" },
    ]));
  });
  try {
    await page.goto(`${appOrigin}/`);
    await seed.dispose();
    for (const [title, label] of [
      ["F95 entry", "F95 thread"], ["LC entry", "LC thread"],
      ["DLsite entry", "DLsite page"], ["Steam entry", "store page"], ["Local entry", ""],
    ]) {
      await page.getByRole("button", { name: title, exact: true }).click({ button: "right" });
      const menu = page.getByRole("dialog", { name: `Actions for ${title}` });
      await menu.waitFor();
      if (label) {
        await menu.getByRole("button", { name: `Open ${label}`, exact: true }).waitFor();
        await menu.getByRole("button", { name: `Copy ${label} link`, exact: true }).waitFor();
      } else if (await menu.getByRole("button", { name: /^Copy .* link$/ }).count()) {
        throw new Error("A local game without links has a page action");
      }
      await page.keyboard.press("Escape");
    }
    await page.getByRole("button", { name: "Local entry", exact: true }).click();
    const detail = page.getByRole("dialog");
    const info = detail.getByRole("tab", { name: "Info", exact: true });
    await info.click();
    await detail.getByLabel("Other site pages").fill("https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html");
    await detail.getByRole("button", { name: "Add link", exact: true }).click();
    // "Add link" saves the list at once and keeps the dialog open.
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games")).find(game => game.id === 5).links?.[0]?.id === "RJ01000000", null, { timeout: 5000 })
      .catch(() => { throw new Error("The new DLsite link was not stored"); });
    if (!(await detail.isVisible())) throw new Error("Adding a site link must keep the dialog open");
    await detail.getByRole("button", { name: "Close", exact: true }).click();
    await detail.waitFor({ state: "hidden" });

    // A typed link is saved also when the user does not click "Add link": closing saves it.
    await page.getByRole("button", { name: "Steam entry", exact: true }).click();
    await detail.getByRole("tab", { name: "Info", exact: true }).click();
    await detail.getByLabel("Other site pages").fill("https://vndb.org/v17");
    await detail.getByRole("button", { name: "Close", exact: true }).click();
    await detail.waitFor({ state: "hidden" });
    const steam = await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games")).find(game => game.id === 4));
    if (!steam.links.some(link => link.source === "vndb" && link.id === "v17")) throw new Error("A typed link was lost on save");

    await page.getByRole("button", { name: "Add game", exact: true }).click();
    const add = page.getByRole("dialog");
    await add.getByLabel("Title, game link or code").fill("https://www.dlsite.com/maniax/work/=/product_id/RJ01000001.html");
    await add.getByRole("option", { name: /^Add DLsite RJ01000001/ }).click();
    await add.getByRole("button", { name: /^Remove .*RJ01000001/ }).waitFor();
    await add.getByRole("textbox", { name: /^Game title/ }).fill("DLsite wishlist");
    await add.getByRole("button", { name: "Save to library", exact: true }).click();
    await add.waitFor({ state: "hidden" });
    const wishlisted = await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games")).find(game => game.title === "DLsite wishlist"));
    if (!wishlisted || wishlisted.exe_path || wishlisted.links[0]?.id !== "RJ01000001") {
      throw new Error("The page was not saved as a game without an executable");
    }

    await page.goto(`${appOrigin}/#/updates`);
    await page.getByText("Check F95Zone, LewdCorner, and Ryuugames for new game versions.", { exact: true }).waitFor();
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    const tabsBeforeCopy = page.context().pages().length;
    const ryuuRow = page.locator("[data-update-row]").filter({ hasText: "Ryuugames entry" });
    await ryuuRow.locator(".menu-button-toggle").click();
    await page.getByRole("menuitem", { name: "Open Ryuugames page", exact: true }).waitFor();
    await page.getByRole("menuitem", { name: "Copy Ryuugames page link", exact: true }).click();
    await page.waitForFunction(async () => await navigator.clipboard.readText() === "https://www.ryuugames.com/?p=42");
    if (page.context().pages().length !== tabsBeforeCopy) throw new Error("Copy opened a new browser tab");
    return "Primary page labels, DLsite add and edit, and the provider-aware Updates header and copy action passed.";
  } finally {
    await seed.dispose();
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
  }
}
