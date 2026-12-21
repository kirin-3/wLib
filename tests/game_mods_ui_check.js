// SPDX-License-Identifier: GPL-3.0-or-later
// The Mods tab against the Vite dev server with mocks:
//   playwright-cli open http://localhost:5173 && playwright-cli run-code --filename tests/game_mods_ui_check.js
async (page) => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const origin = new URL(page.url()).origin;
  const games = [
    { id: 1, title: "Mod Test", exe_path: "/games/modtest/Game.exe", version: "0.6", engine: "RPGM", f95_url: "https://f95zone.to/threads/mod-test.1/" },
    { id: 2, title: "Wish Game", exe_path: "", version: "1.0" },
  ];
  const start = async ({ mods = "", preview = "clear", theme = "dark", extra = {} } = {}) => {
    await page.goto(`${origin}/#/`);
    await page.evaluate(({ games, mods, preview, theme, extra }) => {
      delete window.pywebview;
      localStorage.clear();
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      if (mods) localStorage.setItem("wlib-mock-mods", mods);
      localStorage.setItem("wlib-mock-mod-preview", preview);
      localStorage.setItem("wlib-theme", theme);
      for (const [key, value] of Object.entries(extra)) localStorage.setItem(key, value);
    }, { games, mods, preview, theme, extra });
    await page.reload();
    await page.evaluate(async () => {
      const { api } = await import(performance.getEntriesByType("resource").find(e => e.name.includes("/src/services/api.ts"))?.name ?? "/src/services/api.ts");
      api.browseArchiveFile = async () => "/downloads/Big-Uncensor-v2.zip";
      api.browseDirectory = async () => "/downloads/Translation folder";
    });
  };
  const openMods = async (title = "Mod Test") => {
    await page.locator(".game-card, [role=row]", { hasText: title }).first().click();
    await page.getByRole("tab", { name: /^Mods/ }).click();
    await page.getByRole("heading", { name: "Mods", exact: true }).waitFor();
  };
  const closeDetail = async () => {
    await page.keyboard.press("Escape");
    await page.getByRole("tab", { name: /^Mods/ }).waitFor({ state: "detached" });
  };
  const rows = () => page.locator("[data-mod-id]");
  const waitIdle = () => page.waitForFunction(() => !document.querySelector(".mods-tab[aria-busy=true]"));

  let step = "";
  try {
    // Wishlisted games have no Mods tab; an installed game without mods offers the add buttons.
    step = 'Wishlisted games have no Mods tab; an installed game withou';
    await start();
    await page.locator(".game-card, [role=row]", { hasText: "Wish Game" }).first().click();
    await page.getByRole("tab", { name: "Overview" }).waitFor();
    check(await page.getByRole("tab", { name: /^Mods/ }).count() === 0, "Wishlisted game shows a Mods tab");
    await closeDetail().catch(() => page.keyboard.press("Escape"));
    await page.waitForTimeout(300);
    await openMods();
    await page.locator("[data-mods-empty]").waitFor();
    check(await page.getByRole("button", { name: "Add mod from file" }).isVisible(), "No Add mod from file");
    check(await page.getByRole("button", { name: "Add mod from folder" }).isVisible(), "No Add mod from folder");

    // Clear match: preview with counts, "Add and turn on" adds it last and on.
    step = 'Clear match: preview with counts, "Add and turn on" adds it';
    await page.getByRole("button", { name: "Add mod from file" }).click();
    const dialog = page.getByRole("dialog", { name: "Add mod" });
    await dialog.waitFor();
    check(await dialog.getByLabel("Name").inputValue() === "Big-Uncensor-v2", "Preview name is not the archive name");
    check(await dialog.getByLabel("Made for game version").inputValue() === "0.6", "Made for is not the game version");
    check((await dialog.textContent()).includes("1 replaced game file"), "Preview counts missing");
    check(await dialog.getByLabel("Mod folder").count() === 0, "Root picker shown for a clear match");
    await dialog.getByRole("button", { name: "Change" }).click();
    await dialog.getByLabel("Target folder in the game").selectOption("www");
    await page.waitForFunction(() => document.querySelector("[aria-labelledby=mod-preview-title]")?.textContent?.includes("3 new files"));
    await dialog.getByLabel("Target folder in the game").selectOption("");
    await dialog.getByRole("button", { name: "Add and turn on" }).click();
    await dialog.waitFor({ state: "detached" });
    await waitIdle();
    check(await rows().count() === 1, "Mod was not added");
    check(await page.getByRole("switch", { name: "Turn off Big-Uncensor-v2" }).isChecked(), "Add and turn on left it off");

    // No clear match asks for the mod folder; cancel deletes the preview.
    step = 'No clear match asks for the mod folder; cancel deletes the ';
    await page.evaluate(() => localStorage.setItem("wlib-mock-mod-preview", "unclear"));
    await page.getByRole("button", { name: "Add mod from folder" }).click();
    await dialog.waitFor();
    check((await dialog.textContent()).includes("could not tell which folder"), "No-clear-match text missing");
    await dialog.getByLabel("Mod folder").selectOption("Part B");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await dialog.waitFor({ state: "detached" });
    check(await rows().count() === 1, "Cancel added a mod");

    // A patcher is not a drop-in mod and has no add button.
    step = 'A patcher is not a drop-in mod and has no add button.';
    await page.evaluate(() => localStorage.setItem("wlib-mock-mod-preview", "patcher"));
    await page.getByRole("button", { name: "Add mod from file" }).click();
    await dialog.waitFor();
    check((await dialog.textContent()).includes("not a drop-in mod"), "Patcher warning missing");
    check(await dialog.getByRole("button", { name: /Add mod|Add and turn on/ }).count() === 0, "Patcher offers an add button");
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "detached" });

    // Rename autosaves; Remove asks first.
    step = 'Rename autosaves; Remove asks first.';
    const name = rows().first().getByLabel("Mod name");
    await name.fill("Uncensor v2");
    await name.press("Enter");
    await page.locator(".mods-tab").getByText("Saved").first().waitFor();
    await rows().first().getByRole("button", { name: "Remove Uncensor v2" }).click();
    await page.getByRole("dialog", { name: "Remove mod?" }).getByRole("button", { name: "Remove" }).click();
    await page.locator("[data-mods-empty]").waitFor();
    await closeDetail();

    // After an update: badge until opened, notes, changed files, order and restore with a question.
    step = 'After an update: badge until opened, notes, changed files, ';
    await start({ mods: "updated" });
    await page.locator(".game-card, [role=row]", { hasText: "Mod Test" }).first().click();
    await page.locator("[data-mods-badge]").waitFor();
    await page.getByRole("tab", { name: /^Mods/ }).click();
    await page.locator("[data-mods-badge]").waitFor({ state: "detached" });
    const text = await page.locator("#game-detail-panel-Mods").textContent();
    check(text.includes("Turned off after the update to 0.6"), "Update note missing");
    check(text.includes("Replaces 1 file that the update changed"), "Changed files note missing");
    check(text.includes("Made for 0.5, game is 0.6"), "Version note missing");
    check(text.includes("Shares 4 files with Walkthrough mod") && text.includes("Shares 4 files with Uncensor patch"), "Shared-file summaries missing");
    await page.getByText("Replaces 1 file that the update changed").click();
    await page.getByText("www/js/plugins.js").first().waitFor();
    await rows().nth(1).getByRole("button", { name: "Move Walkthrough mod up" }).click();
    await waitIdle();
    check(await rows().first().getAttribute("data-mod-id") === "0f1e2d3c4b5a", "Move up did not reorder");
    await page.getByRole("button", { name: "Turn the same mods on" }).click();
    const question = page.getByRole("dialog", { name: "Turn the same mods on?" });
    await question.waitFor();
    const questionText = await question.textContent();
    check(questionText.includes("Walkthrough mod: made for 0.5"), `Question does not name version mismatch: ${questionText}`);
    check(questionText.includes("Uncensor patch: replaces files the update changed, made for 0.5"), `Question does not name both reasons: ${questionText}`);
    await question.getByRole("button", { name: "Turn on" }).click();
    await waitIdle();
    await page.locator("[data-mods-restore]").waitFor({ state: "detached" });
    check(await page.getByRole("switch", { name: "Turn off Uncensor patch" }).isChecked(), "Restore did not turn the mod on");

    // A mod change undone at start shows a toast whose "Review mods" opens the Mods tab.
    step = 'A mod change undone at start shows a toast whose "Review mo';
    await page.goto(`${origin}/#/`);
    await page.evaluate(({ games }) => {
      localStorage.clear();
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      localStorage.setItem("wlib-mock-mods", "demo");
      localStorage.setItem("wlib-mock-mod-notices", "repaired");
    }, { games });
    await page.reload();
    await page.getByText("An unfinished mod change was undone.").waitFor();
    await page.getByRole("button", { name: "Review mods" }).click();
    await page.getByRole("tab", { name: /^Mods/, selected: true }).waitFor();
    await closeDetail();

    // An update that turned mods off says so in the install dialog and offers "Review mods".
    step = 'An update that turned mods off says so in the install dialog';
    await start({ mods: "updated" });
    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-install-mods", "2");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ library_folders: ["/games"], library_folder: "/games" }));
    });
    await page.reload();
    await page.locator(".game-card, [role=row]", { hasText: "Mod Test" }).first().waitFor();
    await page.evaluate(() => window.dispatchEvent(new CustomEvent("wlib-install-archive", { detail: { gameId: 1, archivePath: "/downloads/Mod-Test-0.7.zip" } })));
    const install = page.getByRole("button", { name: "Install update", exact: true });
    await install.waitFor();
    await install.click();
    await page.locator("[data-install-mods]").first().waitFor({ timeout: 10000 });
    const lines = await page.locator("[data-install-mods]").allTextContents();
    check(lines.some((line) => line.includes("2 mods were turned off")), `Install result lines: ${lines.join(" | ")}`);
    await page.getByText("2 mods were turned off after the update.").waitFor();
    await page.getByRole("button", { name: "Close", exact: true }).first().click();
    await page.getByRole("button", { name: "Review mods" }).click();
    await page.getByRole("tab", { name: /^Mods/, selected: true }).waitFor();
    await closeDetail();
    await page.evaluate(() => localStorage.removeItem("wlib-mock-install-mods"));

    // Update dialog lists enabled mods made for another version and updates when Version is edited.
    step = 'Update dialog lists mismatched mods and follows version edits';
    await start({ mods: "demo", extra: { "wlib-mock-settings": JSON.stringify({ library_folders: ["/games"], library_folder: "/games" }) } });
    await page.locator(".game-card, [role=row]", { hasText: "Mod Test" }).first().waitFor();
    await page.evaluate(() => window.dispatchEvent(new CustomEvent("wlib-install-archive", { detail: { gameId: 1, archivePath: "/downloads/Mod-Test-0.7.zip" } })));
    const mismatchBox = page.getByTestId("update-mod-mismatches");
    await mismatchBox.waitFor();
    const mismatchText = await mismatchBox.textContent();
    check(mismatchText.includes("Uncensor patch") && mismatchText.includes("made for 0.6"), `Missing Uncensor patch mismatch: ${mismatchText}`);
    check(mismatchText.includes("Walkthrough mod") && mismatchText.includes("made for 0.5"), `Missing Walkthrough mod mismatch: ${mismatchText}`);
    check(!mismatchText.includes("English translation"), "Disabled mod listed in update mismatch");
    check(await page.getByRole("button", { name: "Install update", exact: true }).isEnabled(), "Mod mismatch stopped the update");
    const installDialog = page.getByRole("dialog", { name: /Install update for Mod Test/ });
    const versionInput = installDialog.getByLabel("Version", { exact: true });
    await versionInput.fill("0.6");
    await page.waitForFunction(() => {
      const box = document.querySelector("[data-testid='update-mod-mismatches']");
      return box && !box.textContent.includes("Uncensor patch") && box.textContent.includes("Walkthrough mod");
    });
    await versionInput.fill("");
    await mismatchBox.waitFor({ state: "detached" });
    await page.keyboard.press("Escape");
    await installDialog.waitFor({ state: "detached" });

    // With no mods on, the update dialog shows no mod list.
    step = 'Update dialog shows no mod list when no mods are on';
    await start({ mods: "", extra: { "wlib-mock-settings": JSON.stringify({ library_folders: ["/games"], library_folder: "/games" }) } });
    await page.locator(".game-card, [role=row]", { hasText: "Mod Test" }).first().waitFor();
    await page.evaluate(() => window.dispatchEvent(new CustomEvent("wlib-install-archive", { detail: { gameId: 1, archivePath: "/downloads/Mod-Test-0.7.zip" } })));
    await page.getByRole("button", { name: "Install update", exact: true }).waitFor();
    await page.waitForTimeout(350);
    check(await page.getByTestId("update-mod-mismatches").count() === 0, "Mod list shown when no mods are on");
    await page.keyboard.press("Escape");
    await installDialog.waitFor({ state: "detached" });

    // "Get mod from thread" with no extras in the thread.
    step = 'Get mod from thread with no extras';
    await start({ mods: "demo" });
    await openMods();
    await page.getByRole("button", { name: "Get mod from thread" }).click();
    const picker = page.getByRole("dialog", { name: "Get mod from thread" });
    await picker.waitFor();
    await picker.getByTestId("no-mod-builds").waitFor();
    check(!(await picker.textContent()).includes("Pixeldrain"), "Game builds listed in mod mode");
    await picker.getByRole("button", { name: "Close", exact: true }).first().click();
    await picker.waitFor({ state: "detached" });
    await closeDetail();

    // The picker in mod mode lists only mods and extras and preselects none.
    step = 'Picker in mod mode lists mods only';
    await start({ mods: "demo", extra: { "wlib-mock-thread-mods": "extras" } });
    await openMods();
    await page.getByRole("button", { name: "Get mod from thread" }).click();
    await picker.waitFor();
    await picker.getByText("Walkthrough Mod").waitFor();
    const pickerText = await picker.textContent();
    check(pickerText.includes("Uncensor Patch"), "Uncensor Patch not listed");
    check(!pickerText.includes("Windows/Linux"), "Full game build listed in mod mode");
    check(!pickerText.includes("RPDL"), "RPDL section shown in mod mode");
    check(await picker.locator("[role=radio][aria-checked=true]").count() === 0, "A build is preselected in mod mode");
    await picker.getByRole("radiogroup", { name: "Uncensor Patch" }).getByRole("radio").first().click();
    await picker.getByTestId("mod-patch-note").waitFor();
    await picker.getByRole("radiogroup", { name: "Walkthrough Mod" }).getByRole("radio").first().click();
    await picker.getByRole("button", { name: "Open in browser" }).click();
    await picker.waitFor({ state: "detached" });
    await page.getByText("wLib will look for the mod Walkthrough Mod for Mod Test when you return.").waitFor();
    await closeDetail();

    // The mod browser row offers "Add as mod", which opens the Mods tab preview.
    step = 'Mod browser row offers Add as mod';
    await page.goto(`${origin}/#/downloads`);
    await page.getByRole("button", { name: "Choose file…" }).first().click();
    await page.getByRole("button", { name: "Add as mod" }).first().waitFor();
    check(await page.getByRole("button", { name: /^Install (update|game)$/ }).count() === 0, "Mod row offers an install button");
    await page.getByRole("button", { name: "Add as mod" }).first().click();
    await page.getByRole("tab", { name: /^Mods/, selected: true }).waitFor();
    const seeded = page.getByRole("dialog", { name: "Add mod" });
    await seeded.waitFor({ timeout: 10000 });
    await seeded.getByRole("button", { name: "Cancel" }).click();
    await seeded.waitFor({ state: "detached" });
    await closeDetail();

    step = "Choose a version with the keyboard and return with a controller";
    await start({ extra: { "wlib-mock-launch-targets": JSON.stringify([
      { id: 9, game_id: 1, label: "v0.5", version: "0.5", version_kind: "kept", exe_path: "/games/old/Game.exe" },
    ]) } });
    await openMods();
    const versionPicker = page.getByRole("combobox", { name: "Mod version" });
    await versionPicker.waitFor();
    check(await versionPicker.locator("option:checked").innerText() === "v0.6 (default)", "Wrong default version");
    await versionPicker.focus();
    await page.keyboard.press("ArrowDown");
    check(await versionPicker.inputValue() === "9", "Keyboard did not select the older version");
    await page.keyboard.press("Tab");
    await page.evaluate(async () => {
      const { dispatchController } = await import("/src/utils/controllerActions.ts");
      dispatchController({ type: "move", direction: "left" }, () => {});
    });
    check(await versionPicker.evaluate(el => el === document.activeElement), "Controller did not focus the version picker");
    await page.getByRole("button", { name: "Add mod from file" }).click();
    await dialog.waitFor();
    check(await dialog.getByLabel("Made for game version").inputValue() === "0.5", "Preview used the default version");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await dialog.waitFor({ state: "detached" });
    await closeDetail();

    step = "Version mismatch note follows the default and chosen version";
    await start({ mods: "demo", extra: { "wlib-mock-launch-targets": JSON.stringify([
      { id: 9, game_id: 1, label: "v0.5", version: "0.5", version_kind: "kept", exe_path: "/games/old/Game.exe" },
    ]) } });
    await openMods();
    await page.getByText("Made for 0.5, game is 0.6").waitFor();
    const uncensorRow = rows().nth(0);
    const walkthroughRow = rows().nth(1);
    check(await uncensorRow.locator(".mod-note--version").count() === 0, "Default version showed a note for a matching mod");
    check((await walkthroughRow.textContent()).includes("Made for 0.5, game is 0.6"), "Default version note missing");
    await versionPicker.selectOption("9");
    await page.getByText("Made for 0.4, game is 0.5").waitFor();
    check(await uncensorRow.locator(".mod-note--version").count() === 0, "Chosen version showed a note for a matching mod");
    check((await walkthroughRow.textContent()).includes("Made for 0.4, game is 0.5"), "Chosen version note missing");
    const madeForInput = walkthroughRow.getByLabel("Made for");
    await madeForInput.fill("v0.5 Final");
    await madeForInput.press("Enter");
    await page.waitForFunction(() => document.querySelectorAll("[data-mod-id='0f1e2d3c4b5a'] .mod-note--version").length === 0);
    check(await walkthroughRow.locator(".mod-note--version").count() === 0, "Version-equal spelling still showed a note");
    await closeDetail();

    // Light and dark themes.
    step = 'Light and dark themes.';
    for (const theme of ["light", "dark"]) {
      await start({ mods: "demo", theme });
      await openMods();
      check(await versionPicker.count() === 0, "Version picker shown without versions");
      const background = await page.evaluate(() => getComputedStyle(document.querySelector("[data-mod-id]")).backgroundColor);
      check(background && background !== "rgba(0, 0, 0, 0)", `Rows have no background in ${theme} theme`);
      await page.screenshot({ path: `/tmp/claude-1000/s/729222137328/scratchpad/mods-${theme}.png` });
      await closeDetail();
    }
  } catch (error) {
    throw new Error(`${step}: ${error.message}`);
  }
  return "game mods UI check passed";
}
