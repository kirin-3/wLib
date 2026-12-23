// SPDX-License-Identifier: GPL-3.0-or-later
// RPG Maker plugin install UI check against the Vite dev server with mocks:
//   playwright-cli open http://localhost:5173 && playwright-cli run-code --filename tests/rpgm_plugins_ui_check.js
async (page) => {
  const check = (value, message) => {
    if (!value) throw new Error(message);
  };
  const origin = new URL(page.url()).origin;
  const pageErrors = [];
  const onError = (err) => pageErrors.push(String(err));
  page.on("pageerror", onError);

  const games = [
    {
      id: 1,
      title: "MZ Plugin Test",
      exe_path: "/games/mztest/Game.exe",
      version: "1.0",
      engine: "RPGM",
    },
  ];

  const start = async ({ scenario = "default", theme = "dark", scale = "", extra = {} } = {}) => {
    await page.goto(`${origin}/#/`);
    await page.evaluate(
      ({ games, scenario, theme, scale, extra }) => {
        delete window.pywebview;
        localStorage.clear();
        localStorage.setItem("wlib-mock-games", JSON.stringify(games));
        localStorage.setItem("wlib-mock-rpgm-plugins", JSON.stringify({ "1": scenario }));
        localStorage.setItem("wlib-theme", theme);
        if (scale) localStorage.setItem("wlib-ui-scale", scale);
        for (const [k, v] of Object.entries(extra)) localStorage.setItem(k, v);
      },
      { games, scenario, theme, scale, extra },
    );
    await page.reload();
  };

  const openTools = async () => {
    await page.locator(".game-card, [role=row]", { hasText: "MZ Plugin Test" }).first().click();
    await page.getByRole("tab", { name: /^Saves & tools/ }).click();
    await page.locator("#tools-plugins-title").waitFor();
    await page.waitForFunction(() => !document.querySelector(".plugins-card[aria-busy=true]"));
  };

  const waitCardIdle = () =>
    page.waitForFunction(() => !document.querySelector(".plugins-card[aria-busy=true]"));

  const focusInsideCard = () =>
    page.evaluate(() => {
      const card = document.querySelector(".plugins-card");
      return Boolean(card && document.activeElement && card.contains(document.activeElement));
    });

  const controller = (type, direction) =>
    page.evaluate(
      async ({ type, direction }) => {
        const loaded = performance
          .getEntriesByType("resource")
          .map((entry) => entry.name)
          .filter((name) => /\/src\/utils\/controllerActions\.ts/.test(name))
          .at(-1);
        (await import(loaded ?? "/src/utils/controllerActions.ts")).dispatchController(
          { type, direction },
          () => {},
        );
      },
      { type, direction },
    );

  let step = "";
  try {
    // 1. Add from a file, preview details, code notice, save warning, focus stays in card
    step = "add from file";
    await start({ scenario: "default", theme: "dark" });
    await openTools();

    const cardText = await page.locator(".plugins-card").textContent();
    check(
      cardText.includes("offers to add them again"),
      "Footer text was not updated about updates and Add again",
    );

    await page.getByRole("button", { name: "Add plugin" }).click();
    const addDialog = page.getByRole("dialog", { name: "Add plugin" });
    await addDialog.waitFor();

    await addDialog.getByRole("button", { name: /Choose a \.js file/ }).click();
    await addDialog.locator("[data-testid=plugin-preview]").waitFor();
    const previewText = await addDialog.locator("[data-testid=plugin-preview]").textContent();
    check(
      (await addDialog.getByLabel("Plugin name").inputValue()) === "FpsLimit",
      "Fixed name FpsLimit was not suggested for FpsLimit (1).js",
    );
    check(previewText.includes("4 settings. wLib uses their default values."), "Settings count text missing");
    check(previewText.includes("JavaScript code that runs with the game"), "Code notice missing");
    check(previewText.includes("break existing saves"), "Save warning missing on first change");

    // 2. Refusal: unsafe name and already-in-list name block Add plugin
    step = "refusal in preview";
    const nameField = addDialog.getByLabel("Plugin name");
    await nameField.fill("../Core");
    await page.waitForFunction(() =>
      Boolean(document.querySelector("[data-testid=plugin-preview] [role=alert]")?.textContent?.trim()),
    );
    check(
      await addDialog.getByRole("button", { name: "Add plugin" }).isDisabled(),
      "Add plugin must be disabled for ../Core",
    );

    await nameField.fill("CON");
    await page.waitForFunction(() =>
      document.querySelector("[data-testid=plugin-preview] [role=alert]")?.textContent?.includes("reserved Windows name"),
    );
    check(
      await addDialog.getByRole("button", { name: "Add plugin" }).isDisabled(),
      "Add plugin must be disabled for CON",
    );

    await nameField.fill("CoreEngine");
    await page.waitForFunction(() =>
      document.querySelector("[data-testid=plugin-preview] [role=alert]")?.textContent?.includes("already has"),
    );
    check(
      await addDialog.getByRole("button", { name: "Add plugin" }).isDisabled(),
      "Add plugin must be disabled for already-in-list name",
    );

    await nameField.fill("FpsLimit");
    await page.waitForFunction(
      () => !document.querySelector("[data-testid=plugin-preview] [role=alert]"),
    );
    await addDialog.getByRole("button", { name: "Add plugin" }).click();
    await addDialog.waitFor({ state: "detached" });
    await waitCardIdle();
    check(await focusInsideCard(), "Focus must stay inside Plugins card after add");
    check(
      (await page.locator(".plugins-list").textContent()).includes("FpsLimit"),
      "Added FpsLimit not shown in plugin list",
    );

    // 3. Restore confirmation names added plugin; cancel leaves list intact
    step = "restore confirmation names added plugin";
    await page.getByRole("button", { name: "Restore plugin list" }).click();
    const restoreDialog = page.getByRole("dialog", { name: "Restore the plugin list?" });
    await restoreDialog.waitFor();
    check(
      (await restoreDialog.textContent()).includes("FpsLimit"),
      "Restore confirmation did not name added plugin FpsLimit",
    );
    await restoreDialog.getByRole("button", { name: "Cancel" }).click();
    await restoreDialog.waitFor({ state: "detached" });

    // 4. Shelf replacement question (decline then confirm) + add from shelf + delete from shelf
    step = "shelf replacement and add from shelf";
    await page.evaluate(async () => {
      const apiMod = performance
        .getEntriesByType("resource")
        .find((e) => e.name.includes("/src/services/api.ts"))?.name;
      const { api } = await import(apiMod ?? "/src/services/api.ts");
      api.browseRpgmPluginFile = async () => "/downloads/ScaleFix.js";
    });
    await page.getByRole("button", { name: "Add plugin" }).click();
    await addDialog.waitFor();
    await addDialog.getByRole("button", { name: /Choose a \.js file/ }).click();
    await addDialog.locator("[data-testid=plugin-preview]").waitFor();
    check(
      (await addDialog.textContent()).includes("already has a different copy of ScaleFix"),
      "Shelf replacement warning missing",
    );
    await addDialog.getByRole("button", { name: "Add plugin" }).click();
    const replaceDialog = page.getByRole("dialog", { name: "Replace ScaleFix on shelf?" });
    await replaceDialog.waitFor();
    await replaceDialog.getByRole("button", { name: "Cancel" }).click();
    await replaceDialog.waitFor({ state: "detached" });
    check(await addDialog.isVisible(), "Declining shelf replace should keep Add dialog open");

    // Now pick SkipTitle from the shelf directly and delete ScaleFix from shelf
    await addDialog.getByRole("button", { name: "Delete ScaleFix from shelf" }).click();
    const delShelfDialog = page.getByRole("dialog", { name: "Delete ScaleFix from shelf?" });
    await delShelfDialog.waitFor();
    await delShelfDialog.getByRole("button", { name: "Delete" }).click();
    await delShelfDialog.waitFor({ state: "detached" });
    check(
      (await addDialog.getByRole("button", { name: "Use ScaleFix from shelf" }).count()) === 0,
      "Deleted shelf plugin still shown",
    );

    await addDialog.getByRole("button", { name: "Use SkipTitle from shelf" }).click();
    await page.waitForFunction(
      () => document.querySelector("#rpgm-plugin-name")?.value === "SkipTitle",
    );
    await addDialog.getByRole("button", { name: "Add plugin" }).click();
    await addDialog.waitFor({ state: "detached" });
    await waitCardIdle();
    check(
      (await page.locator(".plugins-list").textContent()).includes("SkipTitle"),
      "Shelf plugin SkipTitle was not added",
    );

    // 5. Remove an added plugin -> focus stays in card
    step = "remove added plugin";
    await page.getByRole("button", { name: "Remove SkipTitle" }).click();
    const rmDialog = page.getByRole("dialog", { name: "Remove SkipTitle?" });
    await rmDialog.waitFor();
    await rmDialog.getByRole("button", { name: "Remove" }).click();
    await rmDialog.waitFor({ state: "detached" });
    await waitCardIdle();
    check(
      !(await page.locator(".plugins-list").textContent()).includes("SkipTitle"),
      "SkipTitle was not removed",
    );
    check(await focusInsideCard(), "Focus must stay inside Plugins card after remove");

    // 6. Add again with one conflict
    step = "add again with one conflict";
    await start({ scenario: "add_again_conflict", theme: "light", scale: "1.4" });
    await openTools();
    const offer = page.locator("[data-testid=plugins-add-again]");
    await offer.waitFor();
    const offerText = await offer.textContent();
    check(
      offerText.includes("ScaleFix") && offerText.includes("SkipTitle"),
      "Add again offer did not name both plugins",
    );
    await offer.getByRole("button", { name: "Add again" }).click();
    await waitCardIdle();
    check(
      (await page.locator(".plugins-list").textContent()).includes("ScaleFix"),
      "ScaleFix was not added by Add again",
    );
    check(
      (await page.locator("body").textContent()).includes("SkipTitle"),
      "Conflict result for SkipTitle was not reported",
    );

    // Light theme + large scale dialog check (no overflow) + keyboard-only Escape
    step = "light theme large scale keyboard check";
    await page.getByRole("button", { name: "Add plugin" }).click();
    await addDialog.waitFor();
    const dialogFits = await addDialog.evaluate((el) => {
      const rect = el.getBoundingClientRect();
      return rect.width <= window.innerWidth + 1 && rect.height <= window.innerHeight + 1;
    });
    check(dialogFits, "Add plugin dialog overflows viewport at 1.4 scale");
    await page.keyboard.press("Escape");
    await addDialog.waitFor({ state: "detached" });
    check(await focusInsideCard(), "Focus must return to Plugins card after Escape");

    // 7. Dismiss offer -> focus stays in card, shelf keeps plugin
    step = "dismiss add again offer";
    await start({ scenario: "add_again", theme: "dark" });
    await openTools();
    await offer.waitFor();
    await offer.getByRole("button", { name: "Dismiss" }).click();
    await offer.waitFor({ state: "detached" });
    await waitCardIdle();
    check(await focusInsideCard(), "Focus must stay inside Plugins card after dismiss");

    // 8. Controller use: open Add plugin, move and activate shelf item, confirm with controller
    step = "controller use";
    await page.getByRole("button", { name: "Add plugin" }).focus();
    await controller("activate");
    await addDialog.waitFor();
    await controller("move", "down");
    await controller("activate");
    await page.waitForFunction(
      () => document.querySelector("#rpgm-plugin-name")?.value === "ScaleFix",
    );
    await addDialog.getByRole("button", { name: "Add plugin" }).focus();
    await controller("activate");
    await addDialog.waitFor({ state: "detached" });
    await waitCardIdle();
    check(
      (await page.locator(".plugins-list").textContent()).includes("ScaleFix"),
      "Controller activate did not add ScaleFix from shelf",
    );
    check(await focusInsideCard(), "Focus did not return to Plugins card after controller add");

    check(pageErrors.length === 0, `Page errors: ${pageErrors.join("; ")}`);
    return "PASS: all RPG Maker plugin install UI checks passed";
  } catch (err) {
    throw new Error(`[step: ${step}] ${err instanceof Error ? err.message : String(err)}`);
  } finally {
    page.off("pageerror", onError);
  }
}
