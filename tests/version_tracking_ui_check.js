// SPDX-License-Identifier: GPL-3.0-or-later
// Run against Vite in an isolated playwright-cli browser session.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-play-sessions", "wlib-mock-platform", "wlib-mock-settings", "wlib-mock-tracking-policy", "wlib-mock-field-orders", "wlib-interface-scale", "wlib-tv-mode", "wlib-library-view-state", "wlib-theme", "wlib-ui-motion", "wlib-mock-source-health"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  const onError = error => errors.push(String(error));
  page.on("pageerror", onError);
  // Layout is in the View menu.
  const setLayout = async label => {
    await page.getByRole("button", { name: /^View: / }).click();
    const menu = page.getByRole("menu", { name: "View options" });
    await menu.getByRole("menuitemradio", { name: label, exact: true }).click();
    await menu.waitFor({ state: "hidden" });
  };
  const open = () => page.getByRole("row", { name: "Journal fixture", exact: true }).press("Enter");
  const dialog = page.getByRole("dialog");
  const close = () => dialog.getByRole("button", { name: "Close", exact: true }).click();
  const panel = () => dialog.getByRole("tabpanel", { name: "Journal", exact: true });
  // Grid cards show Unplayed as a card fact; list rows and image tiles use a label.
  const badges = () => page.locator(".unplayed-label:visible, .card-fact:visible").filter({ hasText: /^Unplayed$/ });
  const updatePills = () => page.locator(".update-marker:visible");
  const contrast = async locator => locator.evaluate(element => {
    const luminance = rgb => {
      const channels = rgb.match(/[\d.]+/g).slice(0, 3).map(Number).map(value => {
        value /= 255;
        return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
      });
      return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
    };
    let background = element;
    while (background && ["rgba(0, 0, 0, 0)", "transparent"].includes(getComputedStyle(background).backgroundColor)) background = background.parentElement;
    const a = luminance(getComputedStyle(element).color);
    const b = luminance(getComputedStyle(background || document.documentElement).backgroundColor);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  });
  const evidence = [];
  try {
    for (const theme of ["dark", "light"]) {
      await page.evaluate(theme => {
        delete window.pywebview;
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-mock-platform", "linux");
        localStorage.removeItem("wlib-library-view-state");
        // No source failure, so the Updates link names only the update count.
        localStorage.removeItem("wlib-mock-source-health");
        localStorage.setItem("wlib-mock-games", JSON.stringify([
          { id: 71, title: "Journal fixture", exe_path: "/fixture/game.sh", version: "0.8", latest_version: "0.9", last_played_version: "0.7", f95_url: "https://f95zone.to/threads/71/", playtime_seconds: 600 },
          { id: 72, title: "Never played fixture", exe_path: "/fixture/new.sh", version: "0.8", latest_version: "0.8" },
          { id: 73, title: "Wishlist fixture", exe_path: "", version: "0.8", latest_version: "0.9", last_played_version: "0.7" },
        ]));
        localStorage.setItem("wlib-mock-play-sessions", JSON.stringify([
          { id: 71, game_id: 71, version: "0.7", started_at: "2026-10-20T10:00:00", ended_at: "2026-10-20T10:05:00", duration_seconds: 300 },
        ]));
      }, theme);
      await page.goto(new URL("/#/", previousUrl).toString());
      await page.reload();
      for (const layout of ["Grid", "List", "Compact"]) {
        await setLayout(layout);
        await badges().waitFor();
        check(await badges().count() === 1, `${theme}/${layout}: only played installed games get an Unplayed badge`);
        check(await updatePills().count() === 1, `${theme}/${layout}: update indicator coexists with Unplayed`);
        check(await contrast(badges()) >= 4.5, `${theme}/${layout}: badge contrast must pass AA`);
      }
      await setLayout("Grid");
      await page.getByRole("button", { name: "Filters", exact: true }).click();
      await page.getByRole("button", { name: "Unplayed update", exact: true }).click();
      await page.reload();
      await badges().waitFor();
      check(await badges().count() === 1, "Unplayed collection must restore on reload");
      await page.getByRole("button", { name: "No quick filter", exact: true }).click();
      await open();
      await dialog.getByRole("button", { name: "More update actions", exact: true }).click();
      await dialog.getByRole("menuitem", { name: "Skip version 0.9", exact: true }).click();
      await dialog.getByText("Version 0.9 skipped", { exact: true }).waitFor();
      await page.waitForFunction(() => document.activeElement?.textContent?.trim() === "Stop skipping 0.9", undefined, { timeout: 3000 })
        .catch(() => { throw new Error("Skipping from the update menu must move focus to Stop skipping"); });
      await dialog.getByRole("button", { name: "Stop skipping 0.9", exact: true }).click();
      await page.waitForFunction(() => document.activeElement?.getAttribute("aria-label") === "More update actions", undefined, { timeout: 3000 })
        .catch(() => { throw new Error("Stopping the skip must move focus to the update menu button"); });
      await dialog.getByRole("button", { name: "More update actions", exact: true }).click();
      await dialog.getByRole("menuitem", { name: "Skip version 0.9", exact: true }).click();
      await dialog.getByText("Version 0.9 skipped", { exact: true }).waitFor();
      check(await dialog.locator(".version-change").filter({ hasText: "0.9" }).count() === 0, "Skipped state replaces the modal version change");
      await close();
      check(await updatePills().count() === 0, "Skipping clears the library update indicator");
      check(await page.getByRole("link", { name: "Updates", exact: true }).count() === 1, "Skipping clears the navigation count");
      await page.getByRole("link", { name: "Updates", exact: true }).click();
      check(await page.getByTitle("Open Journal fixture", { exact: true }).count() === 0, "Skipped game leaves the Updates view");
      await page.getByRole("link", { name: "Library", exact: true }).click();
      await page.getByRole("button", { name: "Updates available", exact: false }).click();
      await page.getByRole("row", { name: "Journal fixture", exact: true }).waitFor({ state: "hidden" });
      await page.getByRole("button", { name: "No quick filter", exact: true }).click();
      const card = page.getByRole("row", { name: "Journal fixture", exact: true });
      await card.press("Shift+F10");
      check(await page.getByRole("button", { name: "Mark as updated to 0.9", exact: true }).count() === 0, "Mark as updated is hidden while skipping");
      await page.getByRole("button", { name: "Stop skipping 0.9", exact: true }).click();
      await updatePills().waitFor();
      await card.press("Shift+F10");
      await page.getByRole("button", { name: "Skip version 0.9", exact: true }).click();
      await open();
      await dialog.getByRole("button", { name: "Stop skipping 0.9", exact: true }).click();
      await dialog.locator(".version-change").filter({ hasText: "0.9" }).waitFor();
      await dialog.getByRole("tab", { name: "Journal", exact: true }).click();
      await panel().getByText("Played before wLib tracked sessions", { exact: true }).waitFor();
      check(await contrast(panel()) >= 4.5, "Journal primary text contrast must pass AA");
      check(await contrast(panel().locator(".journal-version p")) >= 4.5, "Journal secondary text contrast must pass AA");
      await dialog.getByRole("button", { name: "Play", exact: true }).click();
      await page.evaluate(() => {
        const sessions = JSON.parse(localStorage.getItem("wlib-mock-play-sessions"));
        sessions.unshift({ id: 72, game_id: 71, version: "0.8", started_at: "2026-10-22T10:00:00", ended_at: null, duration_seconds: 300 });
        localStorage.setItem("wlib-mock-play-sessions", JSON.stringify(sessions));
        const games = JSON.parse(localStorage.getItem("wlib-mock-games"));
        games[0].last_played_version = "0.8";
        games[0].playtime_seconds += 300;
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
        window.dispatchEvent(new CustomEvent("wlib-playtime-tick", { detail: { gameId: 71, delta: 300, isFinal: false, lastPlayedVersion: "0.8", sessionId: 72 } }));
      });
      await panel().getByText("In progress", { exact: true }).waitFor();
      check(await badges().count() === 0, "The tick clears Unplayed live");
      for (const width of [375, 1280]) {
        await page.setViewportSize({ width, height: 900 });
        check(await panel().evaluate(el => el.scrollWidth <= el.clientWidth + 1), "Journal must fit narrow windows");
        await dialog.screenshot({ path: `/tmp/wlib-journal-${theme}-${width}.png` });
      }
      // Stop ignores presses in the first 1.5 s after a launch, then asks to confirm.
      await page.waitForTimeout(1600);
      await dialog.getByRole("button", { name: "Stop", exact: true }).click();
      await page.getByRole("dialog", { name: "Stop game?" }).getByRole("button", { name: "Stop game", exact: true }).click();
      await panel().getByText("In progress", { exact: true }).waitFor({ state: "hidden" });
      await close();
      await page.getByRole("row", { name: "Never played fixture", exact: true }).press("Enter");
      await dialog.getByRole("tab", { name: "Journal", exact: true }).click();
      await panel().getByText("No sessions have been recorded yet.", { exact: false }).waitFor();
      await page.evaluate(() => {
        window.pywebview = { api: { get_game_play_sessions: () => new Promise(resolve => { window.journalFixtureResolve = resolve; }) } };
      });
      await dialog.getByRole("tab", { name: "Overview", exact: true }).click();
      await dialog.getByRole("tab", { name: "Journal", exact: true }).click();
      await panel().getByRole("status").waitFor();
      await page.evaluate(() => {
        window.journalFixtureResolve({ success: true, sessions: [] });
        delete window.journalFixtureResolve;
        delete window.pywebview;
      });
      await panel().getByText("No sessions have been recorded yet.", { exact: false }).waitFor();
      await page.evaluate(() => { window.pywebview = { api: { get_game_play_sessions: () => ({ success: false, error: "Fixture error" }) } }; });
      await dialog.getByRole("tab", { name: "Overview", exact: true }).click();
      await dialog.getByRole("tab", { name: "Journal", exact: true }).click();
      await panel().getByRole("alert").waitFor();
      await page.evaluate(() => { delete window.pywebview; });
      await panel().getByRole("button", { name: "Retry", exact: true }).click();
      await panel().getByText("No sessions have been recorded yet.", { exact: false }).waitFor();
      await page.evaluate(() => { document.documentElement.style.zoom = "2"; });
      check(await panel().evaluate(el => el.scrollWidth <= el.clientWidth + 1), "Journal supports 200% zoom");
      await page.evaluate(() => { document.documentElement.style.zoom = ""; });
      await close();
      await page.getByRole("link", { name: /^Updates,/ }).click();
      const updateSettings = page.getByRole("button", { name: "Update settings", exact: true });
      const openUpdateSettings = async () => {
        await updateSettings.click();
        await page.getByRole("dialog", { name: "Update settings", exact: true }).waitFor();
      };
      const toggle = page.getByRole("checkbox", { name: /^Desktop notifications\b/ });
      await openUpdateSettings();
      await toggle.waitFor();
      await toggle.uncheck();
      await page.reload();
      await openUpdateSettings();
      await toggle.waitFor();
      check(!await toggle.isChecked(), "Notification choice persists");
      await toggle.check();
      await page.evaluate(() => localStorage.setItem("wlib-mock-platform", "windows"));
      await page.reload();
      await openUpdateSettings();
      check(await toggle.count() === 0, "Windows hides desktop notifications");
      await page.keyboard.press("Escape");
      // Independent version and status tracking (configure-independent-game-tracking).
      await page.evaluate(() => {
        const games = JSON.parse(localStorage.getItem("wlib-mock-games"));
        games.push({
          id: 74, title: "Tracked fixture", exe_path: "/fixture/tracked.sh", version: "1.0",
          f95_url: "https://f95zone.to/threads/74/", lc_url: "https://lewdcorner.com/threads/740/", lc_mode: "on",
          f95_latest_version: "1.2", lc_latest_version: "1.1", latest_version: "1.2", latest_site: "f95",
          links: [{ source: "vndb", id: "v74", url: "https://vndb.org/v74" }],
          mock_source_states: { vndb: { dev_status: "completed" } },
          metadata_field_choices: { title: "lc" },
        });
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
        localStorage.setItem("wlib-mock-field-orders", JSON.stringify({ overview: ["vndb"] }));
        localStorage.removeItem("wlib-mock-tracking-policy");
        localStorage.setItem("wlib-mock-settings", JSON.stringify({ sources_off: [] }));
      });
      const metadataPreferences = () => page.evaluate(() => JSON.stringify([
        localStorage.getItem("wlib-mock-field-orders"),
        JSON.parse(localStorage.getItem("wlib-mock-games")).find(game => game.id === 74).metadata_field_choices,
      ]));
      const metadataBefore = await metadataPreferences();
      const openSettings = async () => {
        await page.goto(new URL("/#/settings#update-tracking", previousUrl).toString());
        await page.reload();
        await page.getByTestId("tracking-version-select").waitFor();
      };
      const updateRow = () => page.locator('[data-update-row="74"]');
      const openUpdates = async () => {
        await page.goto(new URL("/#/updates", previousUrl).toString());
        await page.reload();
        await updateRow().waitFor();
      };
      await openUpdates();
      check((await updateRow().innerText()).includes("1.2"), "Automatic tracking shows the legacy F95 1.2");
      check(await updateRow().getByTestId("update-tracking-note").count() === 0, "Automatic rows have no tracking note");

      // Role change in Settings, with the keyboard: Automatic → Prefer F95Zone → Prefer LewdCorner.
      await openSettings();
      const versionSelect = page.getByTestId("tracking-version-select");
      check(await versionSelect.inputValue() === "automatic", "Tracking starts automatic");
      // Keyboard: Tab from the group's help link reaches the select, which saves on change.
      await page.locator("#update-tracking [data-settings-row] select").first().focus();
      check(await page.evaluate(() => document.activeElement?.getAttribute("data-testid")) === "tracking-version-select", "The version select takes focus");
      await page.keyboard.press("Shift+Tab");
      await page.keyboard.press("Tab");
      check(await page.evaluate(() => document.activeElement?.getAttribute("data-testid")) === "tracking-version-select", "Tab reaches the version select");
      await versionSelect.selectOption("prefer:f95");
      await page.getByTestId("tracking-version").getByText("Saved").waitFor();
      await versionSelect.selectOption("prefer:lc");
      await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-tracking-policy") || "{}").version?.sources?.[0] === "lc")
        .catch(() => { throw new Error("The choice must save Prefer LewdCorner"); });
      await page.getByTestId("tracking-version").getByText("Saved").waitFor();
      check(await page.getByTestId("tracking-status-select").inputValue() === "automatic", "The status role stays automatic");
      await openUpdates();
      check((await updateRow().innerText()).includes("1.1"), "Updates show the tracked LC 1.1");
      check((await updateRow().innerText()).includes("on LewdCorner"), "Updates name the tracked source");
      check(await updateRow().getByTestId("update-tracking-note").count() === 0, "A plain tracked source needs no extra note");
      check(await metadataPreferences() === metadataBefore, "Tracking choices leave field orders and field choices unchanged");

      // Game details: an own status choice (VNDB) and the stale fallback of a turned-off LC thread.
      await page.getByTitle("Open Tracked fixture", { exact: true }).click();
      await dialog.getByRole("tab", { name: "Info", exact: true }).click();
      const dispatch = (action) => page.evaluate(async (act) => {
        const modUrl = performance.getEntriesByType("resource").map((x) => x.name).find((url) => url.includes("/src/utils/controllerActions.ts"));
        (await import(modUrl)).dispatchController(act, () => {});
      }, action);
      await dialog.getByTestId("tracking-sources-toggle").focus();
      await dispatch({ type: "activate" });
      const statusSelect = dialog.getByTestId("game-tracking-status-select");
      await statusSelect.waitFor();
      await page.waitForFunction(() => document.querySelector('[data-testid="game-tracking-version-select"]')?.disabled === false);
      await dispatch({ type: "move", direction: "down" });
      check(await page.evaluate(() => document.activeElement?.getAttribute("data-testid")) === "game-tracking-version-select", "Controller reaches the version choice");
      check(await statusSelect.inputValue() === "inherit", "A game inherits the library setting");
      check((await dialog.getByTestId("game-tracking-version-result").innerText()).includes("Library setting: Prefer LewdCorner"), "Inherited choice is named");
      await statusSelect.selectOption("multiple");
      await page.waitForFunction(() => document.querySelector('[data-testid="game-tracking-status-result"]')?.textContent?.includes("Compare statuses in order"));
      check((await dialog.getByTestId("game-tracking-status-result").innerText()).includes("From F95Zone"), "Status comparison follows the first eligible source");
      await statusSelect.selectOption("prefer:vndb");
      await page.waitForFunction(() => document.querySelector('[data-testid="game-tracking-status-result"]')?.textContent?.includes("From VNDB"));
      check((await dialog.getByTestId("game-tracking-status-result").innerText()).includes("Completed"), "VNDB gives the effective status");
      check((await dialog.getByTestId("game-tracking-status-conflicts").innerText()).includes("F95Zone In development"), "The thread status stays visible as a conflict");
      check(await dialog.locator('[data-testid="tracking-role-status"] li[data-site="f95"]').count() === 1, "The thread's own status observation stays listed");
      await dialog.getByTestId("game-tracking-version-select").selectOption("only:lc");
      await page.waitForFunction(() => document.querySelector('[data-testid="game-tracking-version-result"]')?.textContent?.includes("This game: Only LewdCorner"));
      await close();
      await page.evaluate(() => {
        const games = JSON.parse(localStorage.getItem("wlib-mock-games"));
        games.find(game => game.id === 74).lc_mode = "off";
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      });
      await openUpdates();
      check((await updateRow().getByTestId("update-tracking-note").innerText()).includes("Last known from LewdCorner (not in use now)"), "A turned-off source is shown as stale");
      await page.getByTitle("Open Tracked fixture", { exact: true }).click();
      await dialog.getByRole("tab", { name: "Info", exact: true }).click();
      await dialog.getByTestId("tracking-sources-toggle").click();
      await dialog.locator('[data-testid="tracking-role-version"] li[data-site="lc"][data-available="false"]').waitFor();
      check(await contrast(dialog.getByTestId("game-tracking-version-result")) >= 4.5, "Tracking result contrast must pass AA");
      await dialog.getByTestId("game-tracking-version-select").selectOption("inherit");
      await page.waitForFunction(() => document.querySelector('[data-testid="game-tracking-version-result"]')?.textContent?.includes("Library setting"));
      await close();

      // Unavailable sources: VNDB off on this device is named and skipped.
      await openSettings();
      await page.getByTestId("tracking-status-select").selectOption("prefer:vndb");
      await page.getByTestId("tracking-status").getByText("Saved").waitFor();
      await page.evaluate(() => localStorage.setItem("wlib-mock-settings", JSON.stringify({ sources_off: ["vndb"] })));
      await openSettings();
      await page.getByTestId("tracking-status-off").waitFor();
      check((await page.getByTestId("tracking-status-off").innerText()).includes("VNDB"), "A source off on this device is named");
      // Controller and scale: the selects stay reachable at 200% interface scale and in TV mode.
      await page.evaluate(() => { localStorage.setItem("wlib-interface-scale", "200"); localStorage.setItem("wlib-tv-mode", "on"); });
      await openSettings();
      check(await page.getByTestId("tracking-version-select").isVisible(), "Tracking select shows at 200% scale in TV mode");
      check(await page.locator("#update-tracking").evaluate(el => el.scrollWidth <= el.clientWidth + 1), "Tracking group fits at 200% scale");
      await page.getByTestId("tracking-reset-all").click();
      await page.waitForFunction(() => document.querySelector('[data-testid="tracking-version-select"]')?.value === "automatic");
      await page.evaluate(() => { localStorage.removeItem("wlib-interface-scale"); localStorage.removeItem("wlib-tv-mode"); localStorage.setItem("wlib-mock-settings", JSON.stringify({})); });
      check(await metadataPreferences() === metadataBefore, "Metadata preferences are unchanged after tracking changes");
      await page.goto(new URL("/#/", previousUrl).toString());
      await page.reload();
      evidence.push(`${theme}: tracking role change by keyboard, controller navigation, status comparison, Updates attribution, inherited choice, VNDB status with conflict, stale LC fallback, unavailable source, 200% TV scale, metadata preferences unchanged`);
      evidence.push(`${theme}: three layouts, AA text contrast, collection persistence, menu/modal skip and unskip, counts, live Journal and badge, 375/1280px, empty/error/retry, Linux toggle persistence, Windows hiding`);
    }
    check(errors.length === 0, `Unexpected browser errors: ${errors.join("; ")}`);
    return { status: "PASS", evidence };
  } finally {
    page.off("pageerror", onError);
    await page.evaluate(previous => {
      delete window.pywebview;
      delete window.journalFixtureResolve;
      document.documentElement.style.zoom = "";
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
    if (viewport) await page.setViewportSize(viewport);
  }
}
