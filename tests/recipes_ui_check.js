// SPDX-License-Identifier: GPL-3.0-or-later
// Install recipes in the Mods tab (library-features 6.6), mock UI.
// Run with: playwright-cli run-code --filename tests/recipes_ui_check.js
// Screenshots go to the folder in localStorage key "wlib-check-shots" when set.
async (page) => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const origin = new URL(page.url()).origin;
  const shots = await page.evaluate(() => localStorage.getItem("wlib-check-shots") || "");
  const shot = async (name) => { if (shots) await page.screenshot({ path: `${shots}/${name}.png` }); };
  const games = [
    { id: 1, title: "Mod Test", exe_path: "/games/modtest/Game.exe", version: "0.6", engine: "RPGM", f95_url: "https://f95zone.to/threads/mod-test.1/" },
  ];
  const start = async ({ mods = "", recipes = "demo", recipeCheck = "", theme = "dark" } = {}) => {
    await page.goto(`${origin}/#/`);
    await page.evaluate(({ games, mods, recipes, recipeCheck, theme, shots }) => {
      delete window.pywebview;
      localStorage.clear();
      if (shots) localStorage.setItem("wlib-check-shots", shots);
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      if (mods) localStorage.setItem("wlib-mock-mods", mods);
      if (recipes) localStorage.setItem("wlib-mock-recipes", recipes);
      if (recipeCheck) localStorage.setItem("wlib-mock-recipe-check", recipeCheck);
      localStorage.setItem("wlib-theme", theme);
    }, { games, mods, recipes, recipeCheck, theme, shots });
    await page.reload();
    await browse({ archive: "/downloads/Uncensor-patch.7z" });
  };
  // The mock file dialogs answer from localStorage.
  const browse = (paths) => page.evaluate((paths) => {
    localStorage.setItem("wlib-mock-browse-archive", paths.archive ?? "");
    localStorage.setItem("wlib-mock-browse-directory", paths.folder ?? "/home/user/Shared");
    localStorage.setItem("wlib-mock-browse-recipe", paths.recipe ?? "/home/user/Downloads/shared.wlib-recipe.json");
  }, paths);
  const openMods = async () => {
    await page.locator(".game-card, [role=row]", { hasText: "Mod Test" }).first().click();
    await page.getByRole("tab", { name: /^Mods/ }).click();
    await page.getByTestId("recipes-section").waitFor();
  };
  const closeDetail = async () => {
    await page.keyboard.press("Escape");
    await page.getByRole("tab", { name: /^Mods/ }).waitFor({ state: "detached" });
  };
  const section = () => page.getByTestId("recipes-section");
  const applyDialog = () => page.getByTestId("recipe-apply-dialog");
  const previewDialog = () => page.getByRole("dialog", { name: "Apply recipe" }).filter({ has: page.getByTestId("recipe-preview-pieces") });
  const idle = () => page.waitForFunction(() => !document.querySelector(".mods-tab[aria-busy=true]"));

  let step = "";
  try {
    await page.setViewportSize({ width: 1440, height: 900 });

    step = "Apply: warnings, found and missing pieces, pick, preview, apply";
    await start();
    await openMods();
    check(await section().getByTestId("recipe-make").isDisabled(), "Make a recipe works without mods");
    check(await section().getByTestId("recipe-make-hint").isVisible(), "No hint while the game has no mods");
    check(
      (await section().getByTestId("recipe-make").getAttribute("aria-describedby")) === "recipe-make-hint",
      "The disabled button does not point to the hint",
    );
    await section().getByTestId("recipe-apply-start").click();
    await applyDialog().waitFor();
    check((await applyDialog().getByTestId("recipe-warnings").textContent()).includes("made for version 0.5"), "No version warning");
    check(await applyDialog().getByTestId("recipe-piece-file-0").isVisible(), "Piece 1 not found");
    check(await applyDialog().getByTestId("recipe-piece-missing-1").isVisible(), "Piece 2 not shown as missing");
    check(await applyDialog().getByTestId("recipe-continue").isDisabled(), "Continue works with a missing piece");
    await shot("recipe-check");
    await applyDialog().getByTestId("recipe-piece-pick-1").click();
    await applyDialog().getByTestId("recipe-piece-file-1").getByText("Chosen: Uncensor-patch.7z").waitFor();
    check(await applyDialog().getByTestId("recipe-continue").isDisabled(), "Continue works before the warning is accepted");
    await applyDialog().getByTestId("recipe-accept-warnings").check();
    await applyDialog().getByTestId("recipe-continue").click();
    await previewDialog().waitFor({ timeout: 10000 });
    check(await previewDialog().locator("[data-testid=recipe-preview-pieces] > li").count() === 2, "Preview does not show two pieces");
    const locale = previewDialog().getByTestId("recipe-launch-run_japanese_locale");
    check(await locale.isChecked(), "Launch option is not ticked");
    await shot("recipe-preview");
    await previewDialog().getByTestId("recipe-apply").click();
    await previewDialog().waitFor({ state: "detached", timeout: 10000 });
    await page.getByText("2 mods were added and turned on.").waitFor();
    await idle();
    check(await page.getByTestId("mod-recipe-name").count() === 2, "Mod rows do not name the recipe");
    check((await section().textContent()).includes("applied here"), "Recipe row does not say it is applied");
    check(await section().getByTestId("recipe-make-hint").count() === 0, "The hint stays after mods were added");
    check(!(await section().getByTestId("recipe-make").isDisabled()), "Make a recipe stays off with mods");
    await shot("recipe-applied");
    await closeDetail();

    step = "A wrong file is refused with both hashes";
    await start();
    await browse({ archive: "/downloads/wrong.7z" });
    await openMods();
    await section().getByTestId("recipe-apply-start").click();
    await applyDialog().waitFor();
    await applyDialog().getByTestId("recipe-piece-pick-1").click();
    await applyDialog().getByTestId("recipe-accept-warnings").check();
    await applyDialog().getByTestId("recipe-continue").click();
    await applyDialog().getByTestId("recipe-apply-error").waitFor({ timeout: 10000 });
    const wrong = await applyDialog().getByTestId("recipe-apply-error").textContent();
    check(wrong.includes("SHA-256") && wrong.includes("≠"), `Wrong-file error: ${wrong}`);
    await applyDialog().getByRole("button", { name: "Cancel" }).click();
    await closeDetail();

    step = "A different required file blocks the apply";
    await start({ recipeCheck: "blocked" });
    await openMods();
    await section().getByTestId("recipe-apply-start").click();
    await applyDialog().getByTestId("recipe-blocked").waitFor();
    check((await applyDialog().getByTestId("recipe-requires").textContent()).includes("different from the recipe's file"), "No required file result");
    check(await applyDialog().getByTestId("recipe-continue").isDisabled(), "Continue works while blocked");
    await applyDialog().getByRole("button", { name: "Cancel" }).click();
    await closeDetail();

    step = "Make, export and delete";
    await start({ mods: "demo", recipes: "" });
    await openMods();
    await section().getByTestId("recipe-make").click();
    const make = page.getByTestId("recipe-make-dialog");
    await make.getByTestId("recipe-make-name").fill("My setup");
    check(await make.getByTestId("recipe-make-mod-a1b2c3d4e5f6").isChecked(), "A mod that is on is not ticked");
    check(!(await make.getByTestId("recipe-make-mod-9a8b7c6d5e4f").isChecked()), "A mod that is off is ticked");
    await make.getByTestId("recipe-make-mod-9a8b7c6d5e4f").check();
    await make.getByTestId("recipe-make-require").check();
    await shot("recipe-make");
    await make.getByTestId("recipe-make-save").click();
    await make.waitFor({ state: "detached" });
    await page.getByText(/English translation was added before wLib recorded file hashes/).waitFor();
    const made = section().locator("[data-testid^=recipe-row-]", { hasText: "My setup" });
    await made.waitFor();
    await made.getByRole("button", { name: "Export My setup" }).click();
    await page.getByText("Saved to /home/user/Shared/My setup.wlib-recipe.json").waitFor();
    await made.getByTestId("recipe-delete").click();
    await page.getByRole("button", { name: "Delete", exact: true }).click();
    await made.waitFor({ state: "detached" });
    await closeDetail();

    step = "Import asks before it replaces";
    await start();
    await openMods();
    await section().getByTestId("recipe-import").click();
    await page.getByText("Replace recipe?").waitFor();
    await page.getByRole("button", { name: "Replace", exact: true }).click();
    await page.getByText('Recipe "English translation + uncensor" was imported.').waitFor();
    await browse({ recipe: "/home/user/Downloads/bad.json" });
    await section().getByTestId("recipe-import").click();
    await section().getByTestId("recipe-error").getByText("not a wLib install recipe").waitFor();
    await closeDetail();

    step = "Check again after an update";
    for (const theme of ["light", "dark"]) {
      await start({ mods: "updated", theme });
      await openMods();
      await section().getByTestId("recipe-check-again").click();
      await applyDialog().getByRole("heading", { name: "Check recipe again" }).waitFor();
      check((await applyDialog().getByTestId("recipe-warnings").textContent()).includes("the game is at 0.6"), "No version warning on Check again");
      check(await applyDialog().getByTestId("recipe-requires").isVisible(), "No required file results on Check again");
      await shot(`recipe-check-again-${theme}`);
      await applyDialog().getByTestId("recipe-restore").click();
      await page.getByText("Turn the same mods on?").waitFor();
      await page.getByRole("button", { name: "Turn on", exact: true }).click();
      await idle();
      await page.locator("[data-mods-restore]").waitFor({ state: "detached", timeout: 10000 });
      check(await section().getByTestId("recipe-check-again").count() === 0, "Check again still shows after the mods are on");
      await closeDetail();
    }
  } catch (error) {
    throw new Error(`${step}: ${error.message}`);
  }
  return "recipes UI check passed";
}
