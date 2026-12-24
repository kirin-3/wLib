// SPDX-License-Identifier: GPL-3.0-or-later
// Run on the Vite Library page in an isolated playwright-cli session.
async page => {
  const viewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-platform", "wlib-library-view-state", "wlib-tv-mode", "wlib-interface-scale"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const search = page.getByRole("textbox", {name: "Search games", exact: true});
  const bar = page.getByRole("region", {name: "Bulk actions"});
  const actions = bar.getByRole("button", {name: "Actions", exact: true});
  const item = name => bar.getByRole("menuitem", {name, exact: true});
  try {
    await page.setViewportSize({width: 800, height: 600});
    await page.evaluate(() => {
      localStorage.setItem("wlib-interface-scale", "150");
      localStorage.setItem("wlib-tv-mode", "off");
      localStorage.setItem("wlib-mock-games", "[]");
      localStorage.removeItem("wlib-library-view-state");
    });
    await page.reload();
    await page.getByRole("button", {name: "Import a folder of games"}).waitFor();
    if (await search.count() || await page.getByTestId("random-game-button").count())
      throw Error("A new library should lead with import and add actions");

    for (const platform of ["linux", "windows"]) {
      await page.evaluate(platform => {
        localStorage.setItem("wlib-mock-platform", platform);
        localStorage.setItem("wlib-mock-games", JSON.stringify([1, 2].map(id => ({
          id, title: "Example " + id, exe_path: "/mock/game",
        }))));
      }, platform);
      await page.reload();
      await page.locator('[data-game-id="1"]').press("Control+Enter");
      await actions.waitFor();
      await search.fill("absent");
      await bar.getByText("(1 hidden by filters)").waitFor();
      if (await bar.evaluate(el => el.getBoundingClientRect().height > window.innerHeight / 5))
        throw Error("The compact bar leaves too little room for games");
      await actions.click();
      if (await item("Select all").getAttribute("aria-disabled") !== "true")
        throw Error("An empty result cannot be selected");
      await item("Runtime").click();
      await item("No internet on").waitFor();
      for (const name of ["Set Wine/Proton…", "Set launch mode…"])
        if (await item(name).count() !== Number(platform === "linux"))
          throw Error(`${name} does not match host platform`);
      await item("All actions").click();
      await item("Remove from library").getByText("Files stay on disk").waitFor();
      await item("Metadata").click();
      await item("All actions").click();
      await page.keyboard.press("Escape");
      await bar.getByRole("menu").waitFor({state: "hidden"});
      if (!await actions.evaluate(el => el === document.activeElement)) throw Error("Escape lost focus");
      await page.getByRole("button", {name: "Clear search", exact: true}).click();
      await page.locator('[data-game-id="1"]').waitFor();
      await actions.click();
      await item("Select all").click();
      await bar.getByText("2 selected").waitFor();
      await bar.getByRole("button", {name: "Done"}).click();
      await bar.waitFor({state: "hidden"});
    }
    return "PASS: first run, compact menus, hidden selections, platform guards and recovery";
  } finally {
    await page.evaluate(entries => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.reload();
  }
}
