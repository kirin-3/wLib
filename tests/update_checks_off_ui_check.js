// SPDX-License-Identifier: GPL-3.0-or-later
// Run on Vite with playwright-cli run-code --filename tests/update_checks_off_ui_check.js
async page => {
  const url = page.url();
  const keys = ["wlib-mock-games", "wlib-theme", "wlib-library-view-state", "wlib-ui-motion", "wlib-mock-source-health", "wlib-mock-abandoned-threads", "wlib-mock-completed-threads"];
  const saved = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const button = name => page.getByRole("button", { name, exact: true });
  const link = name => page.getByRole("link", { name, exact: true });
  const card = page.locator('[data-game-id="1"]').first();
  const marker = card.locator(".update-marker:visible");
  const stop = "Stop checking for updates";
  const resume = "Resume update checks";
  const bar = page.getByRole("region", { name: "Bulk actions" });
  const bulk = async name => {
    await bar.getByRole("button", { name: /^Updates/ }).click();
    await bar.getByRole("menuitem", { name }).click();
  };
  const stopOne = async () => {
    await card.press("Shift+F10");
    await button(stop).click();
    await marker.waitFor({ state: "hidden" });
  };
  try {
    for (const theme of ["dark", "light"]) {
      await page.evaluate(theme => {
        delete window.pywebview;
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.removeItem("wlib-library-view-state");
        localStorage.removeItem("wlib-mock-source-health");
        localStorage.setItem("wlib-mock-abandoned-threads", "[1]");
        localStorage.setItem("wlib-mock-games", JSON.stringify([1, 2].map(id => ({
          id, thread_abandoned: 0, title: "Fixture " + id, exe_path: "/game", version: "1", latest_version: id === 1 ? "2" : "1",
          f95_url: "https://f95zone.to/threads/" + id + "/",
        }))));
      }, theme);
      await page.goto(new URL("/#/", url).toString());
      await page.reload();
      await marker.waitFor();
      await stopOne();
      await link("Updates").click();
      await button("Check all games").waitFor();
      if (await page.getByTitle("Open Fixture 1").count()) throw Error("Muted row still visible");
      await button("Undo").last().click();
      await page.getByTitle("Open Fixture 1").first().waitFor();
      await link("Library").click();
      await marker.waitFor();
      await stopOne();
      await card.press("Shift+F10");
      await button("Check update").click();
      await page.getByText(/Update checks are off for this game/).first().waitFor();
      if (await page.getByText(/was abandoned by its developer/).count()) throw Error("Muted notice");
      await card.press("Enter");
      const dialog = page.getByRole("dialog");
      await dialog.getByText("Update checks off", { exact: true }).waitFor();
      if (await dialog.locator(".version-change:visible").count()) throw Error("Muted version change");
      await dialog.getByRole("button", { name: resume }).press("Enter");
      await page.waitForFunction(() => document.activeElement?.getAttribute("aria-label") === "More update actions");
      await dialog.getByRole("button", { name: "More actions", exact: true }).click();
      await dialog.getByText(stop, { exact: true }).click();
      await dialog.getByRole("button", { name: resume }).waitFor();
      await dialog.getByRole("button", { name: "Close", exact: true }).click();
      await card.press("Shift+F10");
      await page.getByRole("dialog").getByRole("button", { name: "Select", exact: true }).click();
      await page.locator('[data-game-id="2"]').first().press("Enter");
      await bar.getByText("2 selected").waitFor();
      await bulk(/^Stop checking for updates \(1\)/);
      await page.getByText("1 changed, 1 skipped.", { exact: true }).waitFor();
      await button("Undo").last().click();
      await page.waitForFunction(() => {
        const [one, two] = JSON.parse(localStorage.getItem("wlib-mock-games"));
        return one.update_checks_off && !two.update_checks_off;
      });
      await bulk(/^Check for updates/);
      await page.getByRole("link", { name: /^Updates/ }).click();
      await page.getByText(/Fixture 1.*Update checks off/).first().waitFor();
      await link("Library").click();
      await button("Filters").click();
      await button("Update checks off").click();
      await card.waitFor();
      if (await page.locator('[data-game-id="2"]').count()) throw Error("Filter includes active game");
      await card.press("Shift+F10");
      await button(resume).click();
      await page.getByText(/Right-click a game and choose Stop checking/).waitFor();
    }
    // A wishlisted game that its developer completed: one message, and none with update checks off.
    await page.evaluate(() => {
      localStorage.removeItem("wlib-library-view-state");
      localStorage.removeItem("wlib-mock-abandoned-threads");
      localStorage.setItem("wlib-mock-completed-threads", "[3, 4]");
      localStorage.setItem("wlib-mock-games", JSON.stringify([3, 4].map(id => ({
        id, thread_completed: false, title: "Fixture " + id, exe_path: "", ownership: "wishlist", version: "", latest_version: "1",
        update_checks_off: id === 4, f95_url: "https://f95zone.to/threads/" + id + "/",
      }))));
    });
    await page.goto(new URL("/#/", url).toString());
    await page.reload();
    const message = id => page.getByText(`Fixture ${id} was completed by its developer`, { exact: true });
    const checkOne = async id => {
      await page.locator(`[data-game-id="${id}"]`).first().press("Shift+F10");
      await button("Check update").click();
    };
    const stored = id => page.waitForFunction(id => JSON.parse(localStorage.getItem("wlib-mock-games")).find(game => game.id === id).thread_completed, id);
    await page.locator('[data-game-id="3"]').first().waitFor();
    await checkOne(3);
    await message(3).first().waitFor();
    await stored(3);
    if (await message(3).count() !== 1) throw Error("Not one message about the completed game");
    await page.reload();
    await page.locator('[data-game-id="3"]').first().waitFor();
    await checkOne(3);
    await page.getByText(/^Fixture 3: /).first().waitFor();
    if (await message(3).count()) throw Error("A second message about the same completed game");
    await checkOne(4);
    await stored(4);
    await page.getByText(/Update checks are off for this game/).first().waitFor();
    if (await message(4).count()) throw Error("A message about a game with update checks off");
    // A check of the whole library says it once too, however often its result is read.
    await page.evaluate(async () => {
      const { api } = await import("/src/services/api.ts");
      const read = api.getUpdateStatus.bind(api);
      window.__reads = 0;
      api.getUpdateStatus = async () => {
        window.__reads++;
        const status = await read();
        return { ...status, results: [{ id: 3, title: "Fixture 3", current_version: "", latest_version: "1", has_update: false, error: "", newly_finished: true }] };
      };
    });
    await message(3).first().waitFor({ timeout: 20000 });
    await page.waitForFunction(() => window.__reads >= 2, undefined, { timeout: 30000 });
    if (await message(3).count() !== 1) throw Error("The library check repeats its message");
    return "PASS dark and light";
  } finally {
    await page.evaluate(saved => saved.forEach(([key, value]) => value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value)), saved);
    await page.goto(url);
    await page.reload();
  }
}
