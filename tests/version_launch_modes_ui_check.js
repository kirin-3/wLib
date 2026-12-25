// SPDX-License-Identifier: GPL-3.0-or-later
// A launch target's own Runtime mode in Game Detail (version-launch-modes), mock UI.
// Run with: playwright-cli run-code --filename tests/version_launch_modes_ui_check.js
// Screenshots go to the folder in localStorage key "wlib-check-shots" when set.
async (page) => {
  let step = "start";
  const check = (ok, message) => { if (!ok) throw new Error(`${step}: ${message}`); };
  const url = page.url();
  const viewport = page.viewportSize();
  const keys = [
    "wlib-mock-games", "wlib-mock-launch-targets", "wlib-mock-platform", "wlib-mock-settings", "wlib-mock-version-events",
    "wlib-interface-scale", "wlib-tv-mode", "wlib-library-view-state", "wlib-theme", "wlib-ui-motion",
  ];
  const previous = await page.evaluate((list) => list.map((key) => [key, localStorage.getItem(key)]), keys);
  const shots = await page.evaluate(() => localStorage.getItem("wlib-check-shots") || "");
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);

  const dialog = page.getByRole("dialog");
  const panel = dialog.locator(".launch-target-panel");
  const card = (id) => panel.locator(`[data-target-id="${id}"]`);
  const defaultCard = panel.locator(".launch-target-card").first();
  const badge = (scope) => scope.getByTestId("target-mode-badge");
  const editDefault = panel.getByTestId("edit-default-target");
  const defaultSelect = panel.getByTestId("default-target-mode");
  const targetSelect = panel.getByTestId("edit-target-mode");
  const save = (scope) => scope.getByRole("button", { name: "Save target", exact: true }).click();
  const optionsOf = (select) => select.locator("option").allInnerTexts();
  const tab = (name) => dialog.getByRole("tab", { name, exact: true }).click();
  const stored = () => page.evaluate(() => ({
    game: JSON.parse(localStorage.getItem("wlib-mock-games")).find((game) => game.id === 71),
    targets: Object.fromEntries(JSON.parse(localStorage.getItem("wlib-mock-launch-targets")).map((target) => [target.id, target])),
  }));
  const pad = (action) => page.evaluate(async (act) => {
    document.documentElement.dataset.inputModality = "controller";
    const module = "/src/utils/controllerActions.ts";
    (await import(module)).dispatchController(act, () => {});
  }, action);

  const open = async ({ game = {}, targets = {}, platform = "linux", theme = "dark", extra = {} } = {}) => {
    await page.evaluate(({ game, targets, platform, theme, extra, keys }) => {
      delete window.pywebview;
      for (const key of keys) localStorage.removeItem(key);
      const target = (id, label, version, kind, exe) => ({
        id, game_id: 71, label, exe_path: exe, sort_order: id, version, version_kind: kind,
        install_root: kind ? exe.slice(0, exe.lastIndexOf("/")) : "",
        created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", ...targets[id],
      });
      const values = {
        "wlib-mock-platform": platform,
        "wlib-theme": theme,
        "wlib-ui-motion": "off",
        "wlib-library-view-state": JSON.stringify({ layoutMode: "list" }),
        "wlib-mock-games": JSON.stringify([{
          id: 71, title: "Two Builds", developer: "Dev", exe_path: "/g/0.9/Game.sh", version: "0.9", latest_version: "0.9",
          launch_mode: "native", custom_prefix: "/prefix", proton_version: "/proton/GE", ...game,
        }]),
        "wlib-mock-launch-targets": JSON.stringify([
          target(711, "v0.8", "0.8", "kept", "/g/0.8/Game.exe"),
          target(712, "Config", "", "", "/g/0.9/Config.sh"),
        ]),
        ...extra,
      };
      for (const [key, value] of Object.entries(values)) localStorage.setItem(key, value);
    }, { game, targets, platform, theme, extra, keys });
    await page.goto(new URL("/#/", url).toString());
    await page.reload();
    await page.getByRole("row", { name: "Two Builds", exact: true }).press("Enter");
    await dialog.waitFor();
    await tab("Launch");
    await card(711).waitFor();
  };
  // Starts a target and returns the values that reach the backend.
  const start = async (scope) => {
    await page.evaluate(() => {
      window.__launched = null;
      window.pywebview = { api: { launch_game: async (...args) => { window.__launched = args; return { success: false, error: "check" }; } } };
    });
    await scope.getByRole("button", { name: "Play", exact: true }).click();
    await page.waitForFunction(() => window.__launched);
    const args = await page.evaluate(() => { delete window.pywebview; return window.__launched; });
    return { exe: args[1], prefix: args[6], proton: args[7], mode: args[8] };
  };
  const contrast = (locator) => locator.evaluate((element) => {
    const luminance = (rgb) => {
      const [r, g, b] = rgb.match(/[\d.]+/g).slice(0, 3).map((part) => {
        const value = Number(part) / 255;
        return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
      });
      return r * 0.2126 + g * 0.7152 + b * 0.0722;
    };
    const a = luminance(getComputedStyle(element).color);
    const b = luminance(getComputedStyle(element).backgroundColor);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  });

  try {
    await page.setViewportSize({ width: 1280, height: 900 });

    for (const theme of ["dark", "light"]) {
      step = `Choose and clear (${theme})`;
      await open({ theme });
      check(await badge(panel).count() === 0, "no target has a mode at first");
      await tab("Compatibility");
      check(await dialog.locator("#game-runner").count() === 0, "a native game hides the runner");
      check(await dialog.getByTestId("default-target-mode-note").count() === 0, "no note without an own mode");
      await tab("Launch");

      await card(711).getByRole("button", { name: "Edit", exact: true }).click();
      const texts = await optionsOf(targetSelect);
      check(texts[0] === "Same as game (Linux native)", `first choice is ${texts[0]}`);
      check(["Auto detect", "Linux native", "Wine / Proton"].every((name) => texts.includes(name)), `choices are ${texts.join()}`);
      check(!texts.some((text) => text.includes("Custom command")), "Custom command is offered");
      await targetSelect.selectOption("wine_proton");
      if (shots) await panel.screenshot({ path: `${shots}/target-mode-form-${theme}.png` });
      await save(card(711));
      await badge(card(711)).waitFor();
      check(await badge(card(711)).innerText() === "Wine / Proton", "the badge names the mode");
      check((await stored()).targets[711].launch_mode === "wine_proton", "the mode is stored");
      check(await contrast(badge(card(711))) >= 4.5, "badge contrast");
      check(await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 2), "the panel overflows");
      if (shots) await panel.screenshot({ path: `${shots}/target-mode-badge-${theme}.png` });

      // The Wine controls serve that version now, and only its start sends their values.
      await tab("Compatibility");
      await dialog.locator("#game-runner").waitFor();
      check(await dialog.locator("#detail-runtime").inputValue() === "native", "the game's mode changed");
      await tab("Launch");
      const wine = await start(card(711));
      check(JSON.stringify(wine) === JSON.stringify({ exe: "/g/0.8/Game.exe", prefix: "/prefix", proton: "/proton/GE", mode: "native" }), `Wine version sent ${JSON.stringify(wine)}`);
      for (const scope of [defaultCard, card(712)]) {
        const native = await start(scope);
        check(native.prefix === "" && native.proton === "" && native.mode === "native", `native target sent ${JSON.stringify(native)}`);
      }

      await card(711).getByRole("button", { name: "Edit", exact: true }).click();
      check(await targetSelect.inputValue() === "wine_proton", "the form shows the stored mode");
      await targetSelect.selectOption("");
      await save(card(711));
      await badge(card(711)).waitFor({ state: "detached" });
      check((await stored()).targets[711].launch_mode === "", "the mode is cleared");
    }

    step = "Default target";
    await open();
    check((await editDefault.innerText()).trim() === "Edit", "the default's button says Edit");
    await editDefault.click();
    check(await defaultSelect.inputValue() === "", "the default follows the game");
    await panel.getByPlaceholder("Default", { exact: true }).fill("English");
    await defaultSelect.selectOption("wine_proton");
    await save(defaultCard);
    await badge(defaultCard).waitFor();
    let state = await stored();
    check(state.game.default_launch_mode === "wine_proton" && state.game.default_target_label === "English", "label and mode are stored");
    check(state.game.launch_mode === "native", "the game's mode stays");
    check((await start(defaultCard)).prefix === "/prefix", "the default starts with the prefix");
    await tab("Compatibility");
    const note = dialog.getByTestId("default-target-mode-note");
    check((await note.innerText()).trim() === "Play uses Wine / Proton. It is set on the default target in Launch.", "note text");
    if (shots) await dialog.screenshot({ path: `${shots}/runtime-mode-note.png` });
    await tab("Launch");

    step = "Failed save";
    await page.evaluate(() => {
      const fail = async () => ({ success: false, error: "disk is full" });
      window.pywebview = { api: { update_game: fail, update_launch_target: fail } };
    });
    await editDefault.click();
    await defaultSelect.selectOption("auto");
    await save(defaultCard);
    await page.getByText("disk is full").first().waitFor();
    check(await defaultSelect.isVisible(), "the form stays open");
    await panel.getByRole("button", { name: "Cancel", exact: true }).click();
    check(await badge(defaultCard).innerText() === "Wine / Proton", "the default keeps its mode");
    await card(711).getByRole("button", { name: "Edit", exact: true }).click();
    await targetSelect.selectOption("auto");
    await save(card(711));
    await page.getByText("Failed to save launch target: disk is full").first().waitFor();
    await card(711).getByRole("button", { name: "Cancel", exact: true }).click();
    check(await badge(card(711)).count() === 0, "the target keeps its mode");
    await page.evaluate(() => { delete window.pywebview; });
    state = await stored();
    check(state.game.default_launch_mode === "wine_proton" && !state.targets[711].launch_mode, "nothing is stored");

    step = "Refusal of a custom command";
    const refused = await page.evaluate(async () => {
      const module = "/src/services/api.ts";
      const { api } = await import(module);
      return [await api.updateGame(71, { default_launch_mode: "custom" }), await api.updateLaunchTarget(711, { launch_mode: "custom" })];
    });
    check(refused.every((reply) => reply.success === false && reply.error_code === "invalid_launch_mode"), JSON.stringify(refused));

    step = "Make default and Undo";
    await open({ targets: { 711: { launch_mode: "wine_proton" } } });
    await card(711).getByTestId("make-default-btn").click();
    await badge(defaultCard).waitFor();
    check(await badge(defaultCard).innerText() === "Wine / Proton", "the mode moves to the default");
    check(await badge(card(711)).count() === 0, "the old default follows the game");
    check((await start(defaultCard)).prefix === "/prefix", "the new default starts with the prefix");
    await page.getByRole("button", { name: "Undo", exact: true }).first().click();
    await badge(card(711)).waitFor();
    check(await badge(defaultCard).count() === 0, "Undo gives the default its mode back");
    state = await stored();
    check(state.targets[711].launch_mode === "wine_proton" && !state.game.default_launch_mode && state.game.launch_mode === "native", "stored after Undo");

    step = "Update makes the default follow the game";
    await open({ game: { default_launch_mode: "wine_proton" } });
    await badge(defaultCard).waitFor();
    await page.evaluate(() => {
      const games = JSON.parse(localStorage.getItem("wlib-mock-games"));
      games[0].default_launch_mode = "";
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      window.dispatchEvent(new Event("wlib-refresh-library"));
    });
    await badge(defaultCard).waitFor({ state: "detached" });

    step = "Auto detect and Opens in use the target's mode";
    await open({ game: { exe_path: "/g/0.9/rm2k/RPG_RT.exe", launch_mode: "native", custom_prefix: "", proton_version: "" } });
    await tab("Compatibility");
    check(await dialog.getByTestId("easyrpg-choice").count() === 0, "a native game asks nothing");
    await tab("Launch");
    await editDefault.click();
    await defaultSelect.selectOption("auto");
    await save(defaultCard);
    await tab("Compatibility");
    await dialog.getByTestId("easyrpg-choice").waitFor();
    await open({ game: { exe_path: "/g/0.9/index.html", launch_mode: "wine_proton" } });
    const opensIn = dialog.locator("#detail-html-player").locator("xpath=following-sibling::p").last();
    check((await opensIn.innerText()).startsWith("This launch mode runs the file as a program"), "Wine opens no player");
    await editDefault.click();
    await defaultSelect.selectOption("auto");
    await save(defaultCard);
    await badge(defaultCard).waitFor();
    check((await opensIn.innerText()).startsWith("The built-in player"), "Auto detect opens the player");

    step = "RPG Maker runner is gone";
    await open({ targets: { 711: { launch_mode: "rpgmaker_linux" } } });
    check(await badge(card(711)).innerText() === "RPG Maker Linux runner", "the badge stays");
    await card(711).getByRole("button", { name: "Edit", exact: true }).click();
    check(await targetSelect.inputValue() === "rpgmaker_linux", "the select shows the stored mode");
    await targetSelect.selectOption("auto");
    await save(card(711));
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-launch-targets"))[0].launch_mode === "auto");

    step = "Keyboard and controller";
    await open();
    await editDefault.focus();
    await page.keyboard.press("Enter");
    await defaultSelect.waitFor();
    await page.keyboard.press("Tab");
    check(await defaultSelect.evaluate((el) => el === document.activeElement), "Tab does not reach the mode");
    await page.keyboard.press("Escape");
    await defaultSelect.waitFor({ state: "detached" });
    check(await dialog.isVisible(), "Escape closed the window");
    await open({ extra: { "wlib-tv-mode": "on" } });
    await card(711).getByRole("button", { name: "Edit", exact: true }).focus();
    await pad({ type: "activate" });
    await targetSelect.waitFor();
    await card(711).getByTestId("edit-target-version").focus();
    await pad({ type: "move", direction: "right" });
    check(await targetSelect.evaluate((el) => el === document.activeElement), "the controller does not reach the mode");

    step = "Windows";
    await open({ platform: "windows", game: { default_launch_mode: "wine_proton", launch_mode: "auto" }, targets: { 711: { launch_mode: "native" } } });
    check(await badge(panel).count() === 0, "Windows shows a badge");
    await editDefault.click();
    check(await defaultSelect.count() === 0, "Windows shows the default's mode");
    await panel.getByPlaceholder("Default", { exact: true }).fill("English");
    await save(defaultCard);
    await panel.getByPlaceholder("Default", { exact: true }).waitFor({ state: "detached" });
    await card(711).getByRole("button", { name: "Edit", exact: true }).click();
    check(await targetSelect.count() === 0, "Windows shows a target's mode");
    await save(card(711));
    await card(711).getByRole("button", { name: "Edit", exact: true }).waitFor();
    state = await stored();
    check(state.game.default_launch_mode === "wine_proton" && state.targets[711].launch_mode === "native", "Windows keeps the stored modes");
    await tab("Compatibility");
    check(await dialog.getByTestId("default-target-mode-note").count() === 0, "Windows shows the note");

    check(errors.length === 0, `browser errors: ${errors.join("; ")}`);
    return { status: "PASS" };
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((prev) => {
      delete window.pywebview;
      for (const [key, value] of prev) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.goto(url);
    await page.reload();
    if (viewport) await page.setViewportSize(viewport);
  }
}
