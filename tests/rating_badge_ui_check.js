// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code against an isolated Vite mock session.
async (page) => {
  const previousUrl = page.url();
  const keys = ["wlib-mock-settings", "wlib-library-view-state", "wlib-mock-games"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  // Seeds the first load only: the script goes away before the check changes data.
  const seed = await page.addInitScript(() => {
    localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done" }));
    localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "grid" }));
    localStorage.setItem("wlib-mock-games", JSON.stringify([
      { id: 1, title: "DLsite rated", exe_path: "/a", rating: "4.5/5", rating_site: "dlsite" },
      { id: 2, title: "Unknown rated", exe_path: "/b", rating: "3.7" },
    ]));
  });
  try {
    await page.goto(new URL("/", previousUrl).href);
    await seed.dispose();
    const dlsite = page.getByRole("img", { name: "DLsite rating 4.5", exact: true });
    await dlsite.waitFor();
    if (await dlsite.locator("svg").count() !== 1) throw new Error("The rating badge has no star icon");
    if ((await dlsite.innerText()).replace(/\s+/g, " ").trim() !== "DLsite 4.5") throw new Error(`Badge text: ${await dlsite.innerText()}`);
    const unknown = page.getByRole("img", { name: "Rating 3.7", exact: true });
    await unknown.waitFor();
    if (await unknown.locator("svg").count() !== 1) throw new Error("The unknown-source badge has no star icon");
    if ((await unknown.innerText()).trim() !== "3.7") throw new Error(`Unknown badge text: ${await unknown.innerText()}`);
    return "Rating badges show the star, the source name when known, and the value.";
  } finally {
    await seed.dispose();
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
  }
}
