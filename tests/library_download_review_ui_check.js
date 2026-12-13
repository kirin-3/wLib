// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli on the Vite Library page.
async page => {
  const viewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-library-view-state", "wlib-interface-scale", "wlib-tv-mode", "wlib-ui-motion"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.setViewportSize({width: 1280, height: 840});
    await page.evaluate(() => {
      localStorage.setItem("wlib-interface-scale", "100");
      localStorage.setItem("wlib-tv-mode", "off");
      localStorage.setItem("wlib-library-view-state", JSON.stringify({layoutMode: "grid"}));
      localStorage.setItem("wlib-mock-games", JSON.stringify(["Alpha", "Beta", "No source", "Current", "Other"].map((title, i) => ({
        id: i + 1, title, version: "1.0", latest_version: i === 3 ? "1.0" : "2.0",
        f95_url: i === 2 ? "" : "https://f95zone.to/threads/" + (100 + i) + "/",
        exe_path: "/mock/game.exe", developer: "Studio", play_status: "Playing",
      }))));
    });
    for (const motion of ["on", "off"]) {
      await page.evaluate(value => localStorage.setItem("wlib-ui-motion", value), motion);
      await page.reload();
      const menu = page.locator('[data-bulk-menu="updates"]');
      const review = page.getByRole("menuitem", {name: "Review downloads in Updates"});
      const game = id => page.locator('[data-game-id="' + id + '"]').first();
      await game(3).press("Control+Enter");
      await menu.click();
      if (await review.getAttribute("aria-disabled") !== "true") throw Error("Missing source allowed");
      await page.keyboard.press("Escape");
      for (const id of [1, 2, 4]) await game(id).press("Control+Enter");
      await page.getByLabel("Search games", {exact: true}).fill("Alpha");
      await game(2).waitFor({state: "hidden"});
      await page.evaluate(async () => {
        const {api} = await import("/src/services/api.ts");
        const {addLeaveGuard} = await import("/src/utils/leaveGuard.ts");
        window.reviewDownloadCalls = 0;
        for (const key of ["getUpdateDownloadLinks", "startUpdateDownload"]) {
          api[key] = () => { window.reviewDownloadCalls++; throw Error("Unexpected automatic download"); };
        }
        const remove = addLeaveGuard(async () => { remove(); window.reviewCancelled = true; return false; });
      });
      await menu.click();
      await review.click();
      await page.waitForFunction(() => window.reviewCancelled);
      await menu.click();
      await review.press("Enter");
      const bar = page.getByTestId("updates-bulk-bar");
      await bar.locator("button:focus").waitFor({timeout: 3500});
      if (await bar.locator("button:focus").innerText() !== "Download selected") throw Error("Download selected out of reach");
      const checked = await page.locator('input[aria-label^="Select "]:checked').evaluateAll(rows => rows.map(r => r.ariaLabel).sort());
      if (checked.join() !== "Select Alpha,Select Beta") throw Error("Wrong selection " + checked);
      await page.goBack();
      await game(1).waitFor();
      await page.goForward();
      await bar.getByText("0 selected", {exact: false}).waitFor({timeout: 2500});
      if (await page.evaluate(() => window.reviewDownloadCalls !== 0)) throw Error("Download started during review");
      await page.goBack();
      await game(1).waitFor();
      await page.evaluate(() => localStorage.setItem("wlib-library-view-state", JSON.stringify({layoutMode: "grid"})));
    }
    return "Cancelled navigation, hidden selections, eligible IDs, focus, no automatic downloads and revisit passed";
  } finally {
    await page.evaluate(previous => {
      for (const [key, value] of previous) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
      location.hash = "#/";
    }, previous);
    await page.setViewportSize(viewport);
    await page.reload();
  }
}
