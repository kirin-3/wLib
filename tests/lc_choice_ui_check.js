// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code against an isolated Vite mock session.
async (page) => {
  const previousUrl = page.url();
  const keys = ["wlib-mock-settings", "wlib-library-view-state", "wlib-mock-games"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  // Seeds the first load only: the script goes away before the check changes data.
  const seed = await page.addInitScript(() => {
    localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done", lc_enabled: false }));
    localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "list" }));
    localStorage.setItem("wlib-mock-games", JSON.stringify([{
      id: 1,
      title: "Two threads",
      exe_path: "/game",
      f95_url: "https://f95zone.to/threads/100/",
      lc_url: "https://lewdcorner.com/threads/200/",
      lc_mode: "",
      primary_source: "lc",
    }]));
  });
  try {
    await page.goto(new URL("/", previousUrl).href);
    await seed.dispose();
    const title = page.getByRole("button", { name: "Two threads", exact: true });
    await title.click();
    // Turn on/off are in the source controls (redesign-game-source-management).
    const manage = () => page.getByTestId("sources-manage-toggle").click();
    await manage();
    const ownLc = page.locator("#detail-sources-manage .source-row").filter({ has: page.locator('[data-site="lc"]') });
    await ownLc.getByText("Primary", { exact: true }).waitFor();
    await ownLc.getByRole("button", { name: "Turn off", exact: true }).click();
    await ownLc.getByRole("button", { name: "Turn on", exact: true }).waitFor();
    await page.reload();
    await title.click();
    await manage();
    await ownLc.getByText("Turned off", { exact: true }).waitFor();
    await ownLc.getByRole("button", { name: "Turn on", exact: true }).click();
    await ownLc.getByText("Primary", { exact: true }).waitFor();
    const stored = await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0]);
    if (stored.lc_mode !== "on" || !stored.lc_url.endsWith("/200/")) throw new Error("The LC choice did not persist");
    await page.goto(new URL("/#/settings", page.url()).href);
    const discovery = page.getByText("Find LewdCorner threads", { exact: true });
    for (const colorScheme of ["light", "dark"]) {
      await page.emulateMedia({ colorScheme });
      if (!(await discovery.count())) {
        const sources = page.getByRole("button", { name: "Sources", exact: true });
        if (await sources.count()) await sources.click();
      }
      await discovery.waitFor();
    }
    return "LC choice persisted across a reload and discovery is visible in both themes.";
  } finally {
    await seed.dispose();
    await page.emulateMedia({ colorScheme: null });
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
  }
}
