// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite preview: playwright-cli run-code --filename tests/performance_tools_ui_check.js
async (page) => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const previousUrl = page.url();
  const keys = ["wlib-mock-platform", "wlib-mock-games", "wlib-mock-settings"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const origin = new URL(page.url()).origin;
  const game = {
    id: 1, title: "Performance test", exe_path: "/games/example/game.exe",
    engine: "Unity", launch_mode: "wine_proton", custom_prefix: "/tmp/example-prefix",
    proton_version: "/tmp/example-proton", gamemode: "default", mangohud: "off",
  };
  const initialize = async (platform) => {
    await page.goto(`${origin}/#/`);
    await page.evaluate(({ platform, game }) => {
      delete window.pywebview;
      localStorage.setItem("wlib-mock-platform", platform);
      localStorage.setItem("wlib-mock-games", JSON.stringify([game]));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ gamemode_enabled: true, mangohud_enabled: false }));
    }, { platform, game });
    await page.reload();
  };
  try {
    await initialize("linux");
    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await page.locator('#wine-proton .settings-group-toggle').click();
    await page.locator('#performance .settings-group-toggle').click();
    await page.getByRole("button", { name: "Winecfg" }).waitFor();
    check(await page.getByRole("switch", { name: "GameMode" }).isDisabled(), "Missing GameMode is not disabled");
    check(await page.getByRole("switch", { name: "MangoHud" }).isDisabled(), "Missing MangoHud is not disabled");
    await page.getByRole("link", { name: "Library", exact: true }).click();
    await page.locator("#wine-proton").waitFor({ state: "detached" });
    await page.evaluate(async () => {
      const { api } = await import("/src/services/api.ts");
      window.__performanceCalls = [];
      api.getPerformanceTools = async () => ({ gamemode: true, mangohud: true });
      api.openWinePrefixTool = async (...args) => { window.__performanceCalls.push(["prefix", ...args]); return { success: true }; };
      const save = api.saveSettings.bind(api);
      api.saveSettings = async (payload) => { window.__performanceCalls.push(["settings", payload]); return save(payload); };
      const update = api.updateGame.bind(api);
      api.updateGame = async (...args) => { window.__performanceCalls.push(["game", ...args]); return update(...args); };
    });
    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await page.locator('#wine-proton .settings-group-toggle').click();
    await page.locator('#performance .settings-group-toggle').click();
    const gmSwitch = page.getByRole("switch", { name: "GameMode" });
    await page.waitForFunction(() => { const el = document.querySelector('input[aria-label="GameMode"]'); return el && !el.disabled; });
    await page.locator("#settings-prefix-path").fill("/tmp/unsaved-prefix");
    await page.locator("#settings-proton-runner").selectOption({ label: "Custom path…" });
    await page.locator("#settings-proton-path").fill("/tmp/unsaved-runner");
    await page.getByRole("button", { name: "Winecfg" }).click();
    await page.getByRole("button", { name: "Winetricks" }).click();
    await gmSwitch.locator("..").click();
    await page.getByRole("switch", { name: "MangoHud" }).locator("..").click();
    const settingsCalls = await page.evaluate(() => window.__performanceCalls);
    check(settingsCalls.some((c) => c[0] === "prefix" && c[1] === "winecfg" && c[2] === "/tmp/unsaved-prefix" && c[3] === "/tmp/unsaved-runner"), "Settings ignored unsaved prefix or runner");
    check(settingsCalls.some((c) => c[0] === "prefix" && c[1] === "winetricks" && c[2] === "/tmp/unsaved-prefix" && c[3] === "/tmp/unsaved-runner"), "Winetricks ignored unsaved prefix or runner");
    check(settingsCalls.some((c) => c[0] === "settings" && c[1].gamemode_enabled === false), "Settings did not save the GameMode switch");
    check(settingsCalls.some((c) => c[0] === "settings" && c[1].mangohud_enabled === true), "Settings did not save the MangoHud switch");

    // Reload discards the deliberately unsaved Settings form.
    await page.goto(`${origin}/#/`);
    await page.reload();
    await page.evaluate(async () => {
      const { api } = await import("/src/services/api.ts");
      window.__performanceCalls = [];
      api.getPerformanceTools = async () => ({ gamemode: true, mangohud: true });
      api.openWinePrefixTool = async (...args) => { window.__performanceCalls.push(["prefix", ...args]); return { success: true }; };
      const update = api.updateGame.bind(api);
      api.updateGame = async (...args) => { window.__performanceCalls.push(["game", ...args]); return update(...args); };
    });
    await page.waitForTimeout(500);
    // The library opens in the list layout by default; a card works too.
    await page.locator(".game-card, [role=row]", { hasText: "Performance test" }).first().click();
    await page.getByRole("tab", { name: "Compatibility" }).click();
    const gamemode = page.getByRole("combobox", { name: "GameMode" });
    const mangohud = page.getByRole("combobox", { name: "MangoHud" });
    await page.waitForFunction(() => { const el = document.querySelector("#detail-gamemode"); return el && !el.disabled; });
    check(await gamemode.locator("option").allTextContents().then((options) => options.join(",") === "Default (Off),On,Off"), "GameMode options do not show the current global default");
    check(await mangohud.locator("option").allTextContents().then((options) => options.join(",") === "Default (On),On,Off"), "MangoHud options do not show the current global default");
    await gamemode.selectOption("on");
    await page.getByRole("switch", { name: "Run in sandbox" }).check();
    check(await gamemode.isDisabled(), "Sandbox did not disable GameMode");
    check(await mangohud.isEnabled(), "Sandbox disabled MangoHud");
    await page.getByRole("button", { name: "Winecfg" }).click();
    await page.getByRole("button", { name: "Winetricks" }).click();
    await page.getByRole("checkbox", { name: "Use Custom Wine Prefix" }).locator("..").click();
    check(await page.getByRole("button", { name: "Winecfg" }).count() === 0, "Prefix tools visible without a custom prefix");
    await page.getByRole("checkbox", { name: "Use Custom Wine Prefix" }).locator("..").click();
    // Each field saves on its own: there is no Save changes button.
    check(await page.getByRole("button", { name: "Save changes" }).count() === 0, "Game Detail still shows Save changes");
    await page.waitForFunction((path) => {
      const prefixes = window.__performanceCalls.filter((c) => c[0] === "game" && "custom_prefix" in c[2]).map((c) => c[2].custom_prefix);
      return prefixes.includes("") && prefixes.at(-1) === path;
    }, game.custom_prefix);
    const gameCalls = await page.evaluate(() => window.__performanceCalls);
    check(gameCalls.some((c) => c[0] === "prefix" && c[1] === "winecfg" && c[2] === game.custom_prefix && c[3] === game.proton_version), "Game prefix tool used the wrong target");
    check(gameCalls.some((c) => c[0] === "prefix" && c[1] === "winetricks" && c[2] === game.custom_prefix && c[3] === game.proton_version), "Game Winetricks used the wrong target");
    check(gameCalls.some((c) => c[0] === "game" && c[2].gamemode === "on"), "GameMode did not save on change");
    check(gameCalls.some((c) => c[0] === "game" && c[2].sandbox_enabled === true), "Run in sandbox did not save on change");
    check(!gameCalls.some((c) => c[0] === "game" && "mangohud" in c[2]), "An untouched field was saved");

    await initialize("windows");
    await page.evaluate(async () => {
      const { api } = await import("/src/services/api.ts");
      const original = api.getPlatformCapabilities.bind(api);
      api.getPlatformCapabilities = async () => ({ ...(await original()), platform: "windows" });
    });
    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await page.locator("#running-games #windows-tools").waitFor();
    check(await page.locator("#wine-proton, #performance").count() === 0, "Settings showed Wine or performance groups on Windows");
    check(await page.getByRole("button", { name: "Winecfg" }).count() === 0, "Settings exposed Winecfg on Windows");
    check(await page.getByRole("switch", { name: "GameMode" }).count() === 0, "Settings exposed GameMode on Windows");
    await page.getByRole("link", { name: "Library", exact: true }).click();
    await page.waitForTimeout(500);
    // The library opens in the list layout by default; a card works too.
    await page.locator(".game-card, [role=row]", { hasText: "Performance test" }).first().click();
    await page.getByRole("tab", { name: "Compatibility" }).click();
    check(await page.getByRole("combobox", { name: "GameMode" }).count() === 0, "Game exposed GameMode on Windows");
    check(await page.getByRole("button", { name: "Winecfg" }).count() === 0, "Game exposed Winecfg on Windows");
    return "Performance tool component checks passed";
  } finally {
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
  }
}
