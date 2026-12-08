// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite dev server with playwright-cli run-code --filename.
async (page) => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const installed = "Installed game";
  const wishlisted = "Wishlisted game";
  const key = "wlib-mock-folder-in-use";
  const keys = [
    key, "wlib-theme", "wlib-ui-motion", "wlib-library-view-state", "wlib-mock-platform",
    "wlib-mock-games", "wlib-mock-settings", "wlib-mock-onboarding",
  ];
  const saved = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const menuFor = title => page.getByRole("dialog", { name: `Actions for ${title}` });
  const rowFor = title => page.getByRole("row", { name: title, exact: true });
  const button = (within, name) => within.getByRole("button", { name, exact: true });
  const setUse = mode => page.evaluate(({ key, mode }) => {
    if (mode) localStorage.setItem(key, mode);
    else localStorage.removeItem(key);
  }, { key, mode });

  try {
    for (const theme of ["light", "dark"]) {
      await page.evaluate(({ theme, installed, wishlisted }) => {
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "list" }));
        localStorage.setItem("wlib-mock-onboarding", JSON.stringify({ status: "done" }));
        localStorage.setItem("wlib-mock-platform", "linux");
        localStorage.setItem("wlib-mock-settings", JSON.stringify({ library_folders: ["/other"] }));
        localStorage.setItem("wlib-mock-games", JSON.stringify([
          { id: 1, title: installed, exe_path: "/games/Installed/Game.exe" },
          { id: 2, title: wishlisted, exe_path: "" },
        ]));
      }, { theme, installed, wishlisted });
      await page.goto(new URL("/#/", page.url()).href);
      await page.reload();
      await rowFor(installed).waitFor();
      check(await page.evaluate(() => document.documentElement.classList.contains("light")) === (theme === "light"), `${theme} theme should be active`);

      await rowFor(wishlisted).click({ button: "right" });
      const wishlistMenu = menuFor(wishlisted);
      await button(wishlistMenu, "Remove from library").waitFor();
      for (const verb of ["Move", "Uninstall"]) {
        check(await button(wishlistMenu, `${verb}…`).count() === 0, `${verb} should be absent for wishlisted games`);
      }
      await page.keyboard.press("Escape");
      await wishlistMenu.waitFor({ state: "hidden" });

      const menu = menuFor(installed);
      if (theme === "light") {
        await button(rowFor(installed), installed).press("Shift+F10");
        await menu.waitFor();
        await page.keyboard.press("End");
        for (const verb of ["Uninstall", "Move"]) {
          await page.keyboard.press("ArrowUp");
          check(await button(menu, `${verb}…`).evaluate(el => el === document.activeElement), `Keyboard should reach ${verb}`);
        }

        await button(menu, "Favorite").focus();
        for (const verb of ["Move", "Uninstall"]) {
          await page.evaluate(async () => {
            const { dispatchController } = await import("/src/utils/controllerActions.ts");
            dispatchController({ type: "move", direction: "down" }, () => {});
          });
          check(await button(menu, `${verb}…`).evaluate(el => el === document.activeElement), `Controller should reach ${verb}`);
        }
        await page.keyboard.press("Escape");
        await menu.waitFor({ state: "hidden" });
      }

      for (const verb of ["Uninstall", "Move"]) {
        const action = verb === "Uninstall" ? "delete" : "move";
        const warning = `Open in dolphin. wLib can still ${action} it.`;
        const blocked = "Game.exe still runs from this folder. Close it first.";
        const dialog = page.getByRole("dialog", { name: new RegExp(`^${verb} ${installed}`) });
        const open = async (mode) => {
          await setUse(mode);
          await rowFor(installed).click({ button: "right" });
          await button(menu, `${verb}…`).click();
          await dialog.waitFor();
          if (verb === "Move") await dialog.getByLabel("Move to").selectOption("/other");
        };
        const close = async () => {
          await button(dialog, "Cancel").click();
          await dialog.waitFor({ state: "hidden" });
        };
        const row = dialog.getByRole("listitem");
        const confirm = button(dialog, verb);
        const recheck = button(dialog, "Check again");

        await open("other");
        await row.getByText(warning, { exact: true }).waitFor();
        const anyway = button(dialog, `${verb} anyway`);
        check(await anyway.isEnabled(), `${verb} anyway should be enabled`);
        check(await row.getByText("Skipped", { exact: true }).count() === 0, "A warning should keep the game in the plan");
        await setUse(null);
        await recheck.click();
        await row.getByText(warning, { exact: true }).waitFor({ state: "hidden" });
        await confirm.waitFor();
        check(await confirm.isEnabled(), `${verb} should still be enabled after rechecking`);
        check(await recheck.count() === 0, "Check again should disappear when there is no warning or block");
        if (verb === "Move") check(await dialog.getByLabel("Move to").inputValue() === "/other", "Rechecking should keep the destination");
        await close();

        await open("game");
        await row.getByText("Skipped", { exact: true }).waitFor();
        check(await row.getByText(blocked, { exact: true }).count() === 1, "The reason should appear in the row");
        check(await dialog.getByText(blocked, { exact: true }).count() === 1, "The reason should appear only once");
        check(await confirm.isDisabled(), `${verb} should be disabled while the game is running`);
        await setUse(null);
        await recheck.click();
        await row.getByText("Skipped", { exact: true }).waitFor({ state: "hidden" });
        await confirm.waitFor();
        check(await confirm.isEnabled(), `${verb} should be enabled after the game closes`);
        await close();
      }
    }
    return "Move and Uninstall verified in both themes, with keyboard and controller navigation.";
  } finally {
    await page.evaluate(saved => {
      for (const [key, value] of saved) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, saved);
    await page.reload();
  }
}
