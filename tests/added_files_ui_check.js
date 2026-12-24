// SPDX-License-Identifier: GPL-3.0-or-later
// Added files in the update window, its result, the toast and the Mods tab,
// against the Vite dev server with mocks:
//   playwright-cli open http://localhost:5173 && playwright-cli run-code --filename tests/added_files_ui_check.js
async (page) => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const origin = new URL(page.url()).origin;
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);
  page.setDefaultTimeout(8000);

  // With a second part the window first asks which one the file replaces.
  const targets = [
    { id: 11, game_id: 1, label: "Season 2", version: "0.6", version_kind: "part", install_root: "/games/Added Test/S2", exe_path: "/games/Added Test/S2/Game.exe" },
    { id: 12, game_id: 1, label: "Config", version: "", version_kind: "", install_root: "", exe_path: "/games/Added Test/0.6/Config.exe" },
  ];
  const start = async ({ files = "", theme = "dark", scale = "100", part = false, extra = {} } = {}) => {
    await page.goto(`${origin}/#/`);
    await page.evaluate(({ files, theme, scale, extra, targets }) => {
      delete window.pywebview;
      localStorage.clear();
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Added Test", exe_path: "/games/Added Test/0.6/Game.exe", version: "0.6", latest_version: "0.7", engine: "RenPy" },
      ]));
      localStorage.setItem("wlib-mock-launch-targets", JSON.stringify(targets));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ library_folders: ["/games"], library_folder: "/games" }));
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-theme", theme);
      localStorage.setItem("wlib-interface-scale", scale);
      if (files) localStorage.setItem("wlib-mock-added-files", files);
      for (const [key, value] of Object.entries(extra)) localStorage.setItem(key, value);
    }, { files, theme, scale, extra, targets: part ? targets : targets.slice(1) });
    await page.reload();
    await page.locator(".game-card, [role=row]", { hasText: "Added Test" }).first().waitFor();
  };
  const dialog = page.getByRole("dialog", { name: /Install update for Added Test/ });
  const section = dialog.getByTestId("added-files");
  const keep = dialog.getByTestId("keep-added-files");
  const outcome = dialog.locator("#added-files-outcome");
  const installButton = dialog.getByRole("button", { name: "Install update", exact: true });
  const openUpdate = async ({ part = false } = {}) => {
    await page.evaluate(() => window.dispatchEvent(new CustomEvent("wlib-install-archive", { detail: { gameId: 1, archivePath: "/downloads/Added-Test-0.7.zip" } })));
    if (part) await page.getByRole("radio", { name: "Update this game" }).check();
    await dialog.waitFor();
  };
  const ready = () => page.waitForFunction(() => {
    const button = [...document.querySelectorAll("[role=dialog] button")].find((item) => item.textContent.trim() === "Install update");
    return button && !button.disabled;
  });
  const closeUpdate = async () => {
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "detached" });
  };
  const contrast = (locator) => locator.evaluate((element) => {
    const canvas = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
    const layers = [];
    for (let node = element; node; node = node.parentElement) layers.unshift(getComputedStyle(node).backgroundColor);
    const paint = (colors) => {
      canvas.clearRect(0, 0, 1, 1);
      for (const color of colors) { canvas.fillStyle = color; canvas.fillRect(0, 0, 1, 1); }
      const [r, g, b] = [...canvas.getImageData(0, 0, 1, 1).data].map((value) => value / 255)
        .map((value) => (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4));
      return r * 0.2126 + g * 0.7152 + b * 0.0722;
    };
    const back = paint(layers);
    const front = paint([...layers, getComputedStyle(element).color]);
    return (Math.max(back, front) + 0.05) / (Math.min(back, front) + 0.05);
  });

  let step = "";
  try {
    await page.setViewportSize({ width: 1280, height: 800 });

    step = "Nothing added shows nothing";
    await start();
    await openUpdate();
    await ready();
    check(await section.count() === 0, "The section shows without added files");
    await closeUpdate();

    step = "Install waits for the check";
    await start({ files: "slow" });
    await openUpdate();
    await dialog.getByTestId("added-files-checking").waitFor();
    check(await installButton.isDisabled(), "Install is on before the check ended");
    await section.waitFor();
    await ready();
    check(await dialog.getByTestId("added-files-checking").count() === 0, "The progress line stays after the check");
    await closeUpdate();

    for (const theme of ["dark", "light"]) {
      for (const scale of ["100", "150"]) {
        step = `Window in ${theme} at ${scale}%`;
        await start({ files: "mixed", theme, scale });
        await openUpdate();
        await section.waitFor();
        const text = await section.textContent();
        check(text.includes("230 files were added to this version"), `Added line: ${text}`);
        check(text.includes("1 added file is not kept and will be deleted with the old version"), `Not kept line: ${text}`);
        check(text.includes("2 game files were changed after the install. These changes are not kept."), `Changed line: ${text}`);
        check(await keep.isChecked(), "The box is not ticked at the start");
        const added = dialog.getByTestId("added-files-added");
        await added.locator("summary").click();
        check(await added.locator("li").count() === 201, "The list does not show 200 paths and the rest");
        check((await added.locator("li").last().textContent()).includes("and 30 more"), "The rest is not counted");
        const overflow = await dialog.evaluate((el) => Math.max(el.scrollWidth - el.clientWidth, ...[...el.querySelectorAll("*")]
          .filter((item) => /auto|scroll/.test(getComputedStyle(item).overflowY)).map((item) => item.scrollWidth - item.clientWidth)));
        check(overflow <= 1, `Horizontal overflow of ${overflow}px`);
        const box = await dialog.boundingBox();
        check(box.x >= -1 && box.y >= -1 && box.x + box.width <= 1281 && box.y + box.height <= 801, `The dialog leaves the window: ${JSON.stringify(box)}`);
        await keep.uncheck();
        check((await outcome.textContent()) === "They will be deleted with the old version.", "No warning about the deleted files");
        for (const [name, locator] of [
          ["added", added.locator("summary")], ["path", added.locator("li").first()], ["warning", outcome],
          ["changed", dialog.getByTestId("added-files-changed").locator("summary")],
        ]) {
          const ratio = await contrast(locator);
          check(ratio >= 4.5, `Contrast of ${name} is ${ratio.toFixed(2)}`);
        }
        await closeUpdate();
      }
    }

    step = "The text follows the choice for the old version";
    await start({ files: "files", part: true });
    await openUpdate({ part: true });
    await dialog.locator("#install-part").selectOption({ index: 0 });
    await section.waitFor();
    await keep.uncheck();
    await dialog.getByTestId("old-version-keep").check();
    check((await outcome.textContent()) === "They stay in the previous version only.", `Keep text: ${await outcome.textContent()}`);
    await keep.check();
    check((await outcome.textContent()).startsWith("They will be kept as a mod that is turned off."), "Kept text missing");

    step = "Another launch target asks again";
    await keep.uncheck();
    await dialog.locator("#install-part").selectOption("12");
    await dialog.getByTestId("added-files-not-kept").waitFor();
    check((await section.textContent()).includes("it has no Mods tab"), "The launch target does not give the reason");
    check(await keep.count() === 0, "A launch target without mods offers the box");
    await dialog.locator("#install-part").selectOption("11");
    await keep.waitFor();
    check(await keep.isChecked(), "The box keeps the answer for another target");
    await closeUpdate();

    step = "An answer for the previous target is dropped";
    await start({ files: "slow" });
    await openUpdate();
    await dialog.getByTestId("added-files-checking").waitFor();
    await page.waitForTimeout(700);
    await dialog.locator("#install-part").selectOption("12");
    await page.waitForTimeout(1100);
    check(await section.count() === 0 && await installButton.isDisabled(), "The answer for the first target was used");
    await dialog.getByTestId("added-files-not-kept").waitFor();
    await closeUpdate();

    step = "Versions that cannot be checked";
    for (const [files, reason] of [["no-list", "it has no list of its original files"], ["unavailable", "could not be checked in time"]]) {
      await start({ files });
      await openUpdate();
      const line = dialog.getByTestId("added-files-undetected");
      await line.waitFor();
      const text = await line.textContent();
      check(text.includes(reason) && text.includes("Keep as previous version"), `${files}: ${text}`);
      await ready();
      await dialog.getByTestId("old-version-keep").check();
      const kept = await line.textContent();
      check(kept.includes(reason) && !kept.includes("If you added files"), `${files}, old version kept: ${kept}`);
      await closeUpdate();
    }

    step = "Keyboard";
    await start({ files: "files" });
    await openUpdate();
    await section.waitFor();
    const summary = dialog.getByTestId("added-files-added").locator("summary");
    await summary.focus();
    await page.keyboard.press("Enter");
    check(await summary.evaluate((el) => el.parentElement.open), "Enter does not open the list");
    await page.keyboard.press("Tab");
    check(await page.evaluate(() => document.activeElement.classList.contains("added-paths")), "Tab does not reach the list");
    await page.keyboard.press("Tab");
    check(await keep.evaluate((el) => el === document.activeElement), "Tab does not reach the box");
    await page.keyboard.press("Space");
    check(!(await keep.isChecked()), "Space does not change the box");
    await closeUpdate();

    step = "Controller in TV mode";
    await start({ files: "files", extra: { "wlib-tv-mode": "on" } });
    await openUpdate();
    await section.waitFor();
    const pad = (action) => page.evaluate(async (action) => {
      document.documentElement.dataset.inputModality = "controller";
      const { dispatchController } = await import("/src/utils/controllerActions.ts");
      dispatchController(action, () => {});
    }, action);
    await summary.focus();
    await pad({ type: "activate" });
    check(await summary.evaluate((el) => el.parentElement.open), "A does not open the list");
    await pad({ type: "activate" });
    for (let i = 0; i < 4 && !(await keep.evaluate((el) => el === document.activeElement)); i++) await pad({ type: "move", direction: "down" });
    check(await keep.evaluate((el) => el === document.activeElement), "The controller does not reach the box");
    await pad({ type: "activate" });
    check(!(await keep.isChecked()), "A does not change the box");
    await pad({ type: "move", direction: "up" });
    check(await summary.evaluate((el) => el === document.activeElement), "The controller does not go back to the list");
    await closeUpdate();

    step = "Result and one toast with Review mods";
    await start({ files: "files", extra: { "wlib-mock-install-mods": "2", "wlib-mock-mods": "added" } });
    await openUpdate();
    await section.waitFor();
    await ready();
    await installButton.click();
    await page.getByTestId("added-files-result").waitFor({ timeout: 10000 });
    check((await page.getByTestId("added-files-result").textContent()) === "12 added files are in the Mods tab, turned off.", "Wrong result line");
    await page.getByText("2 mods were turned off after the update. 12 added files are in the Mods tab, turned off.").waitFor();
    check(await page.getByRole("button", { name: "Review mods" }).count() === 1, "More than one toast about mods");
    await page.getByRole("button", { name: "Close", exact: true }).first().click();
    await page.getByRole("button", { name: "Review mods" }).click();
    await page.getByRole("tab", { name: /^Mods/, selected: true }).waitFor();

    step = "The mod in the Mods tab";
    const row = page.locator("[data-mod-id=c0ffee123456]");
    await row.waitFor();
    const rowText = await row.textContent();
    check(rowText.includes("Files added by hand to") && rowText.includes("Off after the update to"), `Mod row: ${rowText}`);
    check(!rowText.includes("Turned off after"), "The mod says that it was turned off");
    const notice = page.locator("[data-mods-restore]");
    check((await notice.textContent()).includes("Files you added by hand were kept as a mod that is off: Added files from"), `Notice: ${await notice.textContent()}`);
    await notice.getByRole("button").first().click();
    const question = page.getByRole("dialog", { name: "Turn the same mods on?" });
    check((await question.textContent()).includes("Added files from"), "The question does not name the added files");
    await question.getByRole("button", { name: "Turn on" }).click();
    await notice.waitFor({ state: "detached" });
    check(await row.getByRole("switch").isChecked(), "The button did not turn the mod on");

    step = "Unticked box and failed copy";
    await start({ files: "files" });
    await openUpdate();
    await section.waitFor();
    await keep.uncheck();
    await ready();
    await installButton.click();
    await page.getByRole("button", { name: "Close", exact: true }).first().waitFor({ timeout: 10000 });
    await page.waitForFunction(() => !document.querySelector("[data-testid=keep-added-files]"), null, { timeout: 10000 });
    check(await page.getByTestId("added-files-result").count() === 0, "A result line shows for files that were not kept");
    await start({ files: "error" });
    await openUpdate();
    await section.waitFor();
    await ready();
    await installButton.click();
    await page.getByTestId("added-files-result").waitFor({ timeout: 10000 });
    check((await page.getByTestId("added-files-result").textContent()).includes("Could not copy the added files"), "The error is not shown");

    check(errors.length === 0, `Page errors: ${errors.join("; ")}`);
  } catch (error) {
    throw new Error(`${step}: ${error.message}`);
  } finally {
    page.off("pageerror", onError);
    page.setDefaultTimeout(30000);
  }
  return "added files UI check passed";
}
