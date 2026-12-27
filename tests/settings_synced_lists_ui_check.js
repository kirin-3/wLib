// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite dev server with: playwright-cli run-code --filename tests/settings_synced_lists_ui_check.js
// An open Settings page while a sync brings play statuses and smart collections from another computer.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-smart-collections"];
  const previous = await page.evaluate((ks) => ks.map((k) => [k, localStorage.getItem(k)]), keys);
  const stored = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-settings")));
  const presetNames = async () => (await stored()).library_filter_presets.map((preset) => preset.name);
  // What a sync does behind the page; `tell` sends the event that follows it.
  const sync = (change, tell) => page.evaluate(([change, tell]) => {
    const settings = JSON.parse(localStorage.getItem("wlib-mock-settings"));
    if (change.statuses) settings.custom_play_statuses = change.statuses;
    if (change.presets) {
      const old = new Map(settings.library_filter_presets.map((preset) => [preset.name, preset]));
      settings.library_filter_presets = change.presets.map((name) => old.get(name) ?? { ...settings.library_filter_presets[0], name });
    }
    localStorage.setItem("wlib-mock-settings", JSON.stringify(settings));
    if (change.game) localStorage.setItem("wlib-mock-games", JSON.stringify([{ id: 1, title: "Alpha", exe_path: "/a", play_status: change.game }]));
    if (tell) window.dispatchEvent(new Event("wlib-refresh-library"));
  }, [change, tell]);

  try {
    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-smart-collections", "demo");
      localStorage.removeItem("wlib-mock-settings");
      localStorage.setItem("wlib-mock-games", JSON.stringify([{ id: 1, title: "Alpha", exe_path: "/a", play_status: "Playing" }]));
    });
    await page.reload();
    await page.getByRole("link", { name: "Settings", exact: true }).click();
    await page.getByRole("heading", { name: "Settings", exact: true }).waitFor();
    const statuses = page.locator('[data-settings-row="general-static-2"]');
    const name = statuses.getByLabel("Custom status name");
    const listed = (text) => statuses.locator(".settings-list-name", { hasText: new RegExp(`^${text}$`) });
    const add = async (text) => {
      await name.fill(text);
      await statuses.getByRole("button", { name: "Add status", exact: true }).click();
      await statuses.getByText("Saved", { exact: true }).waitFor();
    };
    await add("Mine");

    // The page shows what the sync brought, and keeps the text that is being typed.
    await name.fill("Half a na");
    await sync({ statuses: ["Mine", "Shelved"], game: "Shelved" }, true);
    await listed("Shelved").waitFor();
    check(await name.inputValue() === "Half a na", "A refresh must keep the typed text");

    // Also a status that the page has not shown yet survives a change, with its games.
    await sync({ statuses: ["Mine", "Shelved", "Quiet"], game: "Quiet" }, false);
    await add("Later");
    await listed("Quiet").waitFor();
    check(JSON.stringify((await stored()).custom_play_statuses) === JSON.stringify(["Mine", "Shelved", "Later", "Quiet"]),
      `Statuses after an add: ${JSON.stringify((await stored()).custom_play_statuses)}`);
    const status = await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0].play_status);
    check(status === "Quiet", `The game lost its status: ${status}`);

    // Removing a status still works, also one that came with the sync.
    await statuses.getByRole("button", { name: "Remove play status Shelved", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Remove", exact: true }).click();
    await listed("Shelved").waitFor({ state: "detached" });
    check(!(await stored()).custom_play_statuses.includes("Shelved"), "A removed status must go");

    // Smart collections: the same, for a move, a rename and a removal.
    const smart = page.getByRole("group", { name: "Smart" });
    const [first, second] = ["Ren'Py now", "Binge"];
    await sync({ presets: [first, second, "Fresh"] }, true);
    await smart.getByText("Fresh", { exact: true }).waitFor();
    await sync({ presets: [first, second, "Fresh", "Unseen"] }, false);
    await smart.getByRole("button", { name: `Move smart collection ${second} up`, exact: true }).click();
    await smart.getByText("Unseen", { exact: true }).waitFor();
    check(JSON.stringify(await presetNames()) === JSON.stringify([second, first, "Fresh", "Unseen"]), `After a move: ${await presetNames()}`);
    await smart.getByRole("button", { name: "Rename smart collection Fresh", exact: true }).click();
    await smart.getByLabel("Rename smart collection Fresh").fill("Fresher");
    await sync({ presets: [second, first, "Fresh", "Unseen", "Newest"] }, false);
    await smart.getByRole("button", { name: "Save", exact: true }).click();
    await smart.getByText("Fresher", { exact: true }).waitFor();
    check(JSON.stringify(await presetNames()) === JSON.stringify([second, first, "Fresher", "Unseen", "Newest"]), `After a rename: ${await presetNames()}`);

    // A collection that went while its rename was open cannot come back.
    await smart.getByRole("button", { name: "Rename smart collection Unseen", exact: true }).click();
    await smart.getByLabel("Rename smart collection Unseen").fill("Back again");
    await sync({ presets: [second, first, "Fresher", "Newest"] }, false);
    await smart.getByRole("button", { name: "Save", exact: true }).click();
    await page.getByText("The smart collection 'Unseen' no longer exists").waitFor();
    check(JSON.stringify(await presetNames()) === JSON.stringify([second, first, "Fresher", "Newest"]), `After a lost rename: ${await presetNames()}`);
    return "PASS: an open Settings page keeps the statuses and smart collections that a sync brought";
  } finally {
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
  }
}
