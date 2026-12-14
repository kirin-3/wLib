// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite mock app with playwright-cli run-code --filename.
async page => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const url = page.url();
  const viewport = page.viewportSize();
  const keys = ["wlib-mock-platform", "wlib-mock-settings", "wlib-mock-games", "wlib-mock-gamescope", "wlib-mock-gaming-mode", "wlib-library-view-state", "wlib-theme"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const goto = route => page.goto(new URL(`/#${route}`, url).toString());
  const dialog = page.getByRole("dialog");
  const openLaunch = async () => {
    await page.getByRole("row", { name: "Display fixture", exact: true }).press("Enter");
    await dialog.getByRole("tab", { name: "Compatibility", exact: true }).click();
    const advanced = dialog.getByTestId("launch-advanced");
    if (await advanced.count() && !await advanced.evaluate(element => element.open)) await advanced.locator("summary").click();
  };
  const gameSelect = dialog.getByLabel("Display server", { exact: true });
  const settingsSelect = page.getByLabel("Display server", { exact: true });

  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ game_display_server: "x11" }));
      localStorage.setItem("wlib-mock-gamescope", "installed");
      localStorage.removeItem("wlib-mock-gaming-mode");
      localStorage.setItem("wlib-mock-games", JSON.stringify([{ id: 1, title: "Display fixture", exe_path: "/game.exe", run_wayland: true }]));
      localStorage.removeItem("wlib-library-view-state");
      localStorage.setItem("wlib-theme", "dark");
    });

    await goto("/");
    await page.reload();
    await openLaunch();
    await gameSelect.locator("option", { hasText: "Default (X11)" }).evaluate(option => option.textContent);
    check(await gameSelect.inputValue() === "default", "An existing game must inherit the global choice");
    const fixes = dialog.getByRole("checkbox", { name: "Xwayland fixes", exact: true });
    check(await fixes.isChecked(), "The renamed Xwayland switch must preserve its value");
    check((await dialog.getByTestId("launch-advanced-state").innerText()).includes("X11, Xwayland fixes"), "Advanced summary must show the display and Xwayland fixes");
    await fixes.focus();
    await page.evaluate(async () => {
      const { dispatchController } = await import("/src/utils/controllerActions.ts");
      dispatchController({ type: "move", direction: "left" }, () => {});
    });
    check(await gameSelect.evaluate(el => document.activeElement === el), "Controller Left from Xwayland fixes must reach Display server");
    await gameSelect.selectOption("wayland");
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0].display_server === "wayland");
    await dialog.locator("#detail-gamescope").selectOption("on");
    await dialog.getByText("Gamescope decides the display server for this game.", { exact: true }).waitFor();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0].gamescope === "on");
    check(await dialog.isVisible(), "A select save must keep the dialog open");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });

    await page.evaluate(() => localStorage.setItem("wlib-theme", "light"));
    await page.reload();
    await openLaunch();
    check(await gameSelect.isVisible() && await gameSelect.inputValue() === "wayland", "The saved selection must show in light theme");
    check(await page.locator("html").evaluate(el => el.classList.contains("light")), "The page must use light theme");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();

    await goto("/settings#display");
    await settingsSelect.waitFor();
    await page.waitForFunction(() => {
      const group = document.getElementById("display");
      const heading = document.getElementById("running-games")?.firstElementChild;
      return group && heading && Math.abs(group.getBoundingClientRect().top - heading.getBoundingClientRect().bottom) < 3;
    });
    check(await settingsSelect.inputValue() === "x11", "The global display setting must load its stored value");
    await settingsSelect.selectOption("wayland");
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings")).game_display_server === "wayland");
    const search = page.locator("#settings-search-desktop");
    for (const keyword of ["x11", "wayland"]) {
      await search.fill(keyword);
      await page.locator("#wine-proton .settings-group-toggle").waitFor({ state: "hidden" });
      await settingsSelect.waitFor({ state: "visible" });
      await search.fill("");
      await page.locator("#wine-proton .settings-group-toggle").waitFor({ state: "visible" });
    }
    await goto("/");
    await openLaunch();
    await gameSelect.locator("option", { hasText: "Default (Wayland)" }).evaluate(option => option.textContent);

    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-gaming-mode", "true");
      const games = JSON.parse(localStorage.getItem("wlib-mock-games"));
      games[0].gamescope = "off";
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
    });
    await page.reload();
    await openLaunch();
    await dialog.getByText("Steam Gaming Mode decides the display server for this game.", { exact: true }).waitFor();

    await page.evaluate(() => localStorage.setItem("wlib-mock-platform", "windows"));
    await page.reload();
    await openLaunch();
    check(await gameSelect.count() === 0, "Windows Game Detail must hide Display server");
    check(await fixes.count() === 0, "Windows Game Detail must hide Xwayland fixes");
    await goto("/settings#display");
    await page.getByRole("heading", { name: "Running games", exact: true }).waitFor();
    check(await settingsSelect.count() === 0, "Windows Settings must hide Display server");
    return "PASS: Game Detail save, Default label, gamescope and Steam Gaming Mode notes, themes and controller focus. Settings save, search, deep link and Windows visibility.";
  } finally {
    await page.evaluate(items => {
      for (const [key, value] of items) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
