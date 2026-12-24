// SPDX-License-Identifier: GPL-3.0-or-later
// Parts of one game (seasons, episodes): what the install dialog preselects, the
// launch selector, Game Detail, Storage, Downloads, and adding a file on disk.
// With the Vite app open in an isolated playwright-cli browser session:
// playwright-cli run-code --filename tests/game_parts_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const same = (actual, expected, message) =>
    check(JSON.stringify(actual) === JSON.stringify(expected), `${message}: ${JSON.stringify(actual)}`);
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const previous = await page.evaluate(() => Object.entries(localStorage));
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);
  page.setDefaultTimeout(8000);

  const load = async (settings = {}, route = "/#/") => {
    await page.evaluate((settings) => {
      delete window.pywebview;
      localStorage.clear();
      const game = (id, title, fields) => ({
        id, title, developer: "Dev", exe_path: `/games/Dev/${title}/S3 v0.18/game.exe`,
        f95_url: `https://f95zone.to/threads/${id}/`, version: "S3 v0.18", latest_version: "S3 v0.19",
        f95_latest_version: "S3 v0.19", latest_site: "f95", default_target_label: "Season 3", ...fields,
      });
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        game(1, "One Season", {}),
        game(2, "Seasons", { version: "S3 v0.19" }),
        game(3, "Unknown Part", { default_target_label: "", version: "33a", latest_version: "P4 v33b" }),
        game(4, "No Parts", { default_target_label: "", version: "0.8", latest_version: "0.9" }),
        game(5, "Older Default", { default_target_label: "Season 1", version: "S3 v0.18", default_part: { exe_path: "/games/Dev/Older Default/S3 v0.18/game.exe", version: "0.7" } }),
        game(6, "Loose File", { default_target_label: "", f95_url: "", version: "", latest_version: "", exe_path: "/games/Loose/game.exe" }),
        game(7, "Not Installed", { default_target_label: "", exe_path: "", version: "" }),
      ]));
      const target = (id, game_id, label, fields) => ({ id, game_id, label, exe_path: `/games/Dev/${game_id}/${label}/game.exe`, install_root: `/games/Dev/${game_id}/${label}`, sort_order: id, version: "", ...fields });
      localStorage.setItem("wlib-mock-launch-targets", JSON.stringify([
        target(11, 2, "Config", { exe_path: "/games/Dev/Seasons/S3 v0.18/config.exe", install_root: "" }),
        target(12, 2, "Season 2", { version_kind: "part" }),
        target(13, 2, "v0.18", { version_kind: "kept", version: "0.18" }),
        target(14, 2, "Kollege Days", { version_kind: "part" }),
        target(15, 2, "Season 1", { version_kind: "part", version: "0.7" }),
        target(16, 5, "Season 3", { version_kind: "part", version: "S3 v0.18" }),
        target(17, 1, "Season 2", { install_root: "" }),
      ]));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ library_folder: "/games", library_folders: ["/games"] }));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-ui-motion", "off");
      for (const [key, value] of Object.entries(settings)) localStorage.setItem(key, value);
    }, settings);
    await page.goto(new URL(route, previousUrl).toString());
    await page.reload();
  };

  const modal = page.getByRole("dialog").filter({ has: page.locator("#install-archive-title") });
  const radio = (name) => modal.getByRole("radio", { name, exact: true });
  const chosen = async () => {
    for (const name of ["Update this game", "Add as another part", "Add as another version"]) {
      if (await radio(name).isChecked()) return name;
    }
    return "";
  };
  const installButton = modal.locator("button", { hasText: /^\s*Install( (part|update|version|game))?\s*$/ });
  const openInstall = async (detail) => {
    await page.evaluate((detail) => window.dispatchEvent(new CustomEvent("wlib-install-archive", { detail })), detail);
    await modal.waitFor();
    await modal.locator("#install-archive-password").waitFor();
    // The preview is debounced: wait for its answer.
    await page.waitForTimeout(450);
  };
  const closeInstall = async () => {
    await modal.getByRole("button", { name: "Cancel", exact: true }).click();
    await modal.waitFor({ state: "hidden" });
  };
  const versionField = modal.locator('input[placeholder="1.0"]');
  const goesTo = () => modal.getByText(/^\s*Installs to:/).innerText();

  const evidence = [];
  try {
    await page.setViewportSize({ width: 1280, height: 900 });

    for (const theme of ["dark", "light"]) {
      await load({ "wlib-theme": theme });
      await page.getByRole("row", { name: "One Season", exact: true }).waitFor();

      // A new season from its download.
      await openInstall({ gameId: 1, archivePath: "/dl/OneSeason.zip", part: "Season 4", partCurrent: true, version: "S4 v0.25" });
      check(await chosen() === "Add as another part", `${theme}: Season 4 must preselect a new part (${await chosen()})`);
      check(await modal.locator("#install-part-name").inputValue() === "Season 4", `${theme}: the part name must be filled in`);
      check(await modal.locator("#install-make-default").isChecked(), `${theme}: the current part must start with Play`);
      check(await versionField.inputValue() === "S4 v0.25", `${theme}: the current part has the thread's version`);
      check(await modal.locator("#install-installed-part-name").count() === 0, `${theme}: Season 3 has a name already`);
      check((await goesTo()).includes("/S4 v0.25"), `${theme}: wrong folder: ${await goesTo()}`);
      check(await installButton.innerText() === "Install part" && await installButton.isEnabled(), `${theme}: Install part must be on`);
      await closeInstall();

      // An older season from the browser: the file name says which one.
      await openInstall({ gameId: 2, archivePath: "/dl/Seasons-S5-pc.zip" });
      check(await chosen() === "Add as another part", `${theme}: S5 is not installed`);
      check(await modal.locator("#install-part-name").inputValue() === "Season 5", `${theme}: part of the file name`);
      check(await versionField.inputValue() === "", `${theme}: another part gets no thread version`);
      check(!await modal.locator("#install-make-default").isChecked(), `${theme}: another part must not start with Play`);
      check((await goesTo()).trim().endsWith("/Season 5"), `${theme}: the folder must have the part name: ${await goesTo()}`);
      await modal.locator("#install-part-name").fill("season 2");
      await modal.getByText("The game already has the part season 2.").waitFor();
      check(await installButton.isDisabled(), `${theme}: a used name must turn the button off`);
      await modal.locator("#install-part-name").fill("");
      await modal.getByText("Enter a name for the new part.").waitFor();
      check(await installButton.isDisabled(), `${theme}: an empty name must turn the button off`);
      await closeInstall();

      // The installed season, as the default and as another part.
      await openInstall({ gameId: 1, archivePath: "/dl/a.zip", part: "S3", partCurrent: true, version: "S3 v0.19" });
      check(await chosen() === "Update this game", `${theme}: Season 3 is the default`);
      check((await modal.locator("#install-part option:checked").innerText()).trim() === "Season 3", `${theme}: the default target must be selected`);
      check(await modal.getByTestId("install-replaces-part").count() === 0, `${theme}: the same part needs no warning`);
      await closeInstall();
      await openInstall({ gameId: 5, archivePath: "/dl/a.zip", part: "Season 3", partCurrent: true, version: "S3 v0.19" });
      check(await chosen() === "Update this game", `${theme}: Season 3 is installed as a part`);
      const part = modal.locator("#install-part");
      check((await part.locator("option:checked").innerText()).trim() === "Season 3", `${theme}: Season 3 must be the part to update`);
      check(await modal.getByText("/games/Dev/5/Season 3", { exact: true }).count() > 0, `${theme}: its folder is replaced`);
      // The user picks the older default instead: a warning, and no way to do it by mistake.
      await part.selectOption({ label: "Season 1" });
      await modal.getByTestId("install-replaces-part").waitFor();
      await closeInstall();

      // Nothing is preselected when the part is unclear.
      await openInstall({ gameId: 1, archivePath: "/dl/OneSeason-pc.zip" });
      check(await chosen() === "" && await installButton.isDisabled(), `${theme}: a file without a part must ask`);
      check(/names no part/.test(await modal.getByTestId("install-choice-reason").innerText()), `${theme}: the reason must show`);
      check(await modal.getByText(/^\s*Installs to:/).count() === 0, `${theme}: no folder before the choice`);
      await radio("Update this game").check();
      await page.waitForTimeout(450);
      check(await installButton.isEnabled(), `${theme}: the choice must turn the button on`);
      check(await modal.getByTestId("install-choice-reason").count() === 0, `${theme}: the reason must go`);
      await closeInstall();
      await openInstall({ gameId: 3, archivePath: "/dl/p.zip", part: "Part 4", partCurrent: true, version: "P4 v33b" });
      check(await chosen() === "" && await installButton.isDisabled(), `${theme}: an unknown installed part must ask`);
      check(/does not know which part/.test(await modal.getByTestId("install-choice-reason").innerText()), `${theme}: the reason must name the problem`);
      // Keyboard: the arrows move between the choices, Space chooses.
      await radio("Update this game").focus();
      await page.keyboard.press("ArrowRight");
      await page.keyboard.press("Space");
      check(await chosen() === "Add as another part", `${theme}: the arrow key must choose the part`);
      check(await installButton.isDisabled(), `${theme}: the installed part needs a name`);
      await modal.locator("#install-installed-part-name").fill("Part 3");
      await page.waitForTimeout(450);
      check(await installButton.isEnabled(), `${theme}: both names must turn the button on`);
      await page.screenshot({ path: `.playwright-cli/game-parts-install-${theme}.png` });
      await closeInstall();

      // Games without parts are as before.
      await openInstall({ gameId: 4, archivePath: "/dl/NoParts-pc.zip" });
      check(await chosen() === "Update this game" && await versionField.inputValue() === "0.9", `${theme}: a game without parts updates`);
      check(await modal.locator("#install-part").count() === 0, `${theme}: no target choice`);
      await closeInstall();
      await openInstall({ gameId: 7, archivePath: "/dl/n.zip", part: "Season 1", partCurrent: false });
      check(await modal.getByTestId("install-first-part").isVisible() && await versionField.inputValue() === "", `${theme}: a first install can be an older part`);
      await closeInstall();
    }
    evidence.push("install dialog: 9 preselections, names, keyboard, both themes");

    // Install the new season: it becomes the default.
    await load({ "wlib-theme": "dark" });
    await page.getByRole("row", { name: "One Season", exact: true }).waitFor();
    await openInstall({ gameId: 1, archivePath: "/dl/a.zip", part: "Season 4", partCurrent: true, version: "S4 v0.25" });
    await installButton.click();
    await modal.getByText(/Installed to/).waitFor({ timeout: 15000 });
    await modal.getByRole("button", { name: "Close", exact: true }).last().click();
    const stored = await page.evaluate(() => ({
      game: JSON.parse(localStorage.getItem("wlib-mock-games")).find((game) => game.id === 1),
      targets: JSON.parse(localStorage.getItem("wlib-mock-launch-targets")).filter((target) => target.game_id === 1),
    }));
    same([stored.game.default_target_label, stored.game.version], ["Season 4", "S4 v0.25"], "Season 4 must be the default");
    same(stored.targets.map((target) => [target.label, target.version, target.version_kind]), [["Season 2", "", ""], ["Season 3", "S3 v0.18", "part"]], "Season 3 must stay as a part");
    evidence.push("a new season becomes the default and the old one stays");

    // The launch selector and Game Detail.
    await load({ "wlib-theme": "dark" });
    const toggle = page.getByRole("button", { name: "Choose launch target for Seasons", exact: true });
    const list = page.getByRole("combobox", { name: "Choose launch target for Seasons", exact: true });
    await toggle.or(list).first().waitFor();
    if (await toggle.count()) {
      await toggle.click();
      const menu = page.getByRole("group", { name: "Launch targets for Seasons", exact: true });
      const labels = (await menu.locator(".launch-target-menu-item").allInnerTexts()).map((text) => text.trim());
      same(labels, ["Season 3", "Season 1", "Season 2", "Kollege Days", "v0.18", "Config"], "selector order");
      check(await menu.getByRole("separator").count() === 1, "one separator before the ordinary target");
      await toggle.click();
    } else {
      const labels = (await list.locator("option").allInnerTexts()).map((text) => text.trim());
      same(labels.slice(1), ["Season 3", "Season 1", "Season 2", "Kollege Days", "v0.18", "────────", "Config"], "selector order");
    }

    const detail = page.getByRole("dialog").filter({ has: page.locator("#game-detail-title") });
    const openDetail = async (title, tab) => {
      await page.getByRole("row", { name: title, exact: true }).press("Enter");
      await detail.getByRole("heading", { name: title, exact: true }).waitFor();
      if (tab) await detail.getByRole("tab", { name: tab, exact: true }).click();
    };
    const card = (id) => detail.locator(`[data-target-id="${id}"]`);
    const gameNow = (id) => page.evaluate((id) => {
      const game = JSON.parse(localStorage.getItem("wlib-mock-games")).find((entry) => entry.id === id);
      return [game.default_target_label, game.version, game.default_part?.version ?? null];
    }, id);
    await openDetail("Seasons", "Launch");
    await card(15).waitFor();
    same(await detail.locator("[data-target-id]").evaluateAll((cards) => cards.map((item) => item.dataset.targetId)), ["15", "12", "14", "13", "11"], "Game Detail order");
    check(await card(15).getByText("v0.7", { exact: true }).isVisible(), "Season 1 must show its version");
    check(await detail.getByTestId("default-part-version").innerText() === "S3 v0.19", "the default must show its version");
    await card(15).getByTestId("make-default-btn").click();
    const undo = page.getByRole("button", { name: "Undo", exact: true });
    await undo.waitFor();
    same(await gameNow(2), ["Season 1", "S3 v0.19", "0.7"], "Make default keeps the installed version");
    check((await card(15).innerText()).includes("Season 3"), "Season 3 must be a part now");
    check(await detail.getByTestId("default-part-version").innerText() === "v0.7", "the new default must show its own version");
    await undo.click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games")).find((game) => game.id === 2).default_target_label === "Season 3");
    same(await gameNow(2), ["Season 3", "S3 v0.19", null], "Undo must restore the default");
    // A kept version made the default: the old default becomes a part, Undo gives the kind back.
    await card(13).getByTestId("make-default-btn").click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-launch-targets")).find((target) => target.id === 13).version_kind === "part");
    same(await gameNow(2), ["v0.18", "S3 v0.19", "0.18"], "a kept version as the default");
    await undo.last().click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-launch-targets")).find((target) => target.id === 13).version_kind === "kept");
    same(await gameNow(2), ["Season 3", "S3 v0.19", null], "Undo after a kept version");

    // Unmark and mark.
    await card(12).getByRole("button", { name: "Edit", exact: true }).click();
    await card(12).getByRole("button", { name: "Not a part", exact: true }).click();
    await detail.locator('[data-target-id="12"][data-target-kind="ordinary"]').waitFor();
    await card(12).getByRole("button", { name: "Edit", exact: true }).click();
    await card(12).getByTestId("mark-part-btn").click();
    await detail.locator('[data-target-id="12"][data-target-kind="part"]').waitFor();
    check(await card(12).getByRole("button", { name: "Uninstall this part…", exact: true }).isVisible(), "a marked part must offer to uninstall");
    await page.screenshot({ path: ".playwright-cli/game-parts-detail.png" });

    // The Mods tab offers every part.
    await detail.getByRole("tab", { name: /^Mods/ }).click();
    const mods = detail.getByLabel("Part with the mods");
    await mods.waitFor();
    same((await mods.locator("option").allInnerTexts()).map((text) => text.trim()), ["Season 3", "Season 1", "Season 2", "Kollege Days", "v0.18"], "Mods tab");

    // Uninstall one part.
    await detail.getByRole("tab", { name: "Launch", exact: true }).click();
    await card(12).getByRole("button", { name: "Uninstall this part…", exact: true }).click();
    const uninstall = page.getByRole("dialog", { name: /^Uninstall/ });
    await uninstall.waitFor();
    check((await uninstall.innerText()).includes("Season 2"), "the uninstall dialog must name the part");
    await uninstall.getByRole("button", { name: /^Uninstall/ }).click();
    await page.waitForFunction(() => !JSON.parse(localStorage.getItem("wlib-mock-launch-targets")).some((target) => target.id === 12), null, { timeout: 15000 });
    same(await gameNow(2), ["Season 3", "S3 v0.19", null], "uninstalling a part keeps the default");
    evidence.push("selector, Make default, Undo, mark, unmark, mods, uninstall");

    // The newest part goes: the installed version is the default's own.
    await load({ "wlib-theme": "dark" });
    await page.getByRole("row", { name: "Older Default", exact: true }).waitFor();
    await openDetail("Older Default", "Launch");
    await card(16).getByRole("button", { name: "Remove from list", exact: true }).click();
    await page.getByRole("dialog", { name: /^Remove "Season 3"/ }).getByRole("button", { name: "Remove from list", exact: true }).click();
    await card(16).waitFor({ state: "detached" });
    same(await gameNow(5), ["Season 1", "0.7", null], "the installed version after the newest part is gone");

    // A file on disk as a part, from Game Detail.
    await load({ "wlib-theme": "dark" });
    await page.getByRole("row", { name: "Loose File", exact: true }).waitFor();
    await openDetail("Loose File", "Info");
    const url = detail.locator("#detail-url");
    await url.fill("https://f95zone.to/threads/3/");
    await url.press("Enter");
    await detail.getByTestId("offer-part").click();
    const offer = page.getByRole("dialog", { name: "Add as a part of Unknown Part", exact: true });
    await offer.waitFor();
    check(await offer.locator("#add-part-name").evaluate((input) => input === document.activeElement), "the name must take focus");
    const addPart = offer.getByRole("button", { name: "Add part", exact: true });
    check(await addPart.isDisabled(), "a part needs a name");
    await offer.locator("#add-part-name").fill("Part 3");
    check(await addPart.isDisabled(), "the installed part has no name yet");
    await offer.locator("#add-part-installed-name").fill("Part 4");
    await page.screenshot({ path: ".playwright-cli/game-parts-offer.png" });
    await addPart.click();
    await offer.waitFor({ state: "hidden" });
    await page.getByText(/You can now remove “Loose File” from the library/).waitFor();
    check(await url.inputValue() === "", "the thread stays with the other game");
    const merged = await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-launch-targets")).filter((target) => target.game_id === 3));
    same(merged.map((target) => [target.label, target.exe_path, target.version_kind]), [["Part 3", "/games/Loose/game.exe", "part"]], "the file must be a part");
    same((await gameNow(3)).slice(0, 2), ["Part 4", "33a"], "the default gets its name");

    // Add game: the offer, cancel with the draft kept, then accept.
    await load({ "wlib-theme": "light" });
    await page.getByRole("row", { name: "Seasons", exact: true }).waitFor();
    await page.getByRole("button", { name: "Add game", exact: true }).first().click();
    const add = page.getByRole("dialog", { name: "Add game", exact: true });
    // The shared field already knows that the thread is taken.
    await add.locator("#add-game-lookup").fill("https://f95zone.to/threads/2/");
    await add.getByText("Already in your library as Seasons.", { exact: true }).waitFor();
    check(await add.getByTestId("exe-offer-part").count() === 0, "no offer without an executable");
    await add.locator("#add-game-title").fill("Seasons again");
    await add.locator("#add-game-exe").fill("/games/S5/game.exe");
    const offerIt = add.getByTestId("exe-offer-part").getByRole("button");
    await offerIt.click();
    const addOffer = page.getByRole("dialog", { name: "Add as a part of Seasons", exact: true });
    await addOffer.waitFor();
    check(await addOffer.locator("#add-part-installed-name").count() === 0, "Season 3 has a name");
    await addOffer.getByRole("button", { name: "Cancel", exact: true }).click();
    await addOffer.waitFor({ state: "hidden" });
    check(await add.locator("#add-game-title").inputValue() === "Seasons again" && await add.locator("#add-game-exe").inputValue() === "/games/S5/game.exe", "Cancel must keep the draft");
    await offerIt.click();
    await addOffer.locator("#add-part-name").fill("Season 1");
    await addOffer.locator("#add-part-name").press("Enter");
    await addOffer.getByText("The game already has the part Season 1.").waitFor();
    await addOffer.locator("#add-part-name").fill("Season 5");
    await addOffer.locator("#add-part-name").press("Enter");
    await add.waitFor({ state: "hidden" });
    await page.getByText("Season 5 is now a part of Seasons.").waitFor();
    check(await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games")).length) === 7, "no new game");
    evidence.push("offer in Add game and Game Detail");

    // TV mode: the controller reaches the choices and the button.
    await load({ "wlib-theme": "dark", "wlib-tv-mode": "true" });
    await page.getByRole("row", { name: "One Season", exact: true }).waitFor();
    await openInstall({ gameId: 1, archivePath: "/dl/OneSeason-pc.zip" });
    const controller = (action) => page.evaluate(async (action) => {
      const url = "/src/utils/controllerActions.ts";
      (await import(url)).dispatchController(action, () => {});
    }, action);
    await radio("Update this game").focus();
    await controller({ type: "move", direction: "right" });
    await controller({ type: "activate" });
    check(await chosen() === "Add as another part", `the controller must choose a part (${await chosen()})`);
    await page.screenshot({ path: ".playwright-cli/game-parts-tv.png" });
    await closeInstall();
    evidence.push("controller in TV mode");

    // Storage names the group.
    await load({ "wlib-theme": "dark" });
    await page.evaluate(() => {
      const targets = JSON.parse(localStorage.getItem("wlib-mock-launch-targets"));
      targets.push({ id: 30, game_id: 1, label: "Season 1", exe_path: "/games/parts/S1/game.exe", install_root: "/games/parts/S1", version_kind: "part", version: "", sort_order: 9 });
      targets.push({ id: 31, game_id: 2, label: "v0.7", exe_path: "/games/old/game.exe", install_root: "/games/old", version_kind: "kept", version: "0.7", sort_order: 9 });
      localStorage.setItem("wlib-mock-launch-targets", JSON.stringify(targets.filter((target) => target.game_id === 1 || target.id === 31)));
    });
    await page.goto(new URL("/#/storage", previousUrl).toString());
    await page.reload();
    await page.getByRole("button", { name: "Scan now", exact: true }).click();
    const group = page.getByText(/^Other parts and versions/);
    await group.waitFor();
    check(await page.getByText(/^Other versions/).count() === 1, "a game without parts keeps the old name");
    await group.click();
    await page.getByRole("button", { name: "Uninstall this part…", exact: true }).waitFor();
    evidence.push("Storage");

    check(errors.length === 0, `Page errors: ${errors.join("; ")}`);
    return evidence;
  } catch (error) {
    await page.screenshot({ path: ".playwright-cli/game-parts-failure.png" });
    throw error;
  } finally {
    page.setDefaultTimeout(30000);
    page.off("pageerror", onError);
    await page.evaluate((entries) => {
      localStorage.clear();
      for (const [key, value] of entries) localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
    if (previousViewport) await page.setViewportSize(previousViewport);
  }
}
