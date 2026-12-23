// SPDX-License-Identifier: GPL-3.0-or-later
// Automatic save backups: the Saves section, its message without a saves
// folder, and the warning after a failure. Run against Vite in an isolated
// playwright-cli browser session, in the dark and the light theme.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const keys = [
    "wlib-mock-games", "wlib-mock-settings", "wlib-mock-platform", "wlib-mock-auto-backup-fail",
    "wlib-mock-saves-several", "wlib-mock-save-backup-missing", "wlib-interface-scale", "wlib-tv-mode",
    "wlib-library-view-state", "wlib-mock-game-saves", "wlib-theme", "wlib-ui-motion",
  ];
  const previous = await page.evaluate((list) => list.map((key) => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);

  const seed = async (theme, extra) => {
    await page.evaluate(({ list, theme, extra }) => {
      delete window.pywebview;
      for (const key of list) localStorage.removeItem(key);
      localStorage.setItem("wlib-theme", theme);
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ auto_backup_saves: true }));
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 91, title: "Auto Backup Game", developer: "Dev", exe_path: "/games/Dev/Auto/0.9/Game.sh", version: "0.9", latest_version: "0.9" },
      ]));
      for (const [key, value] of Object.entries(extra)) localStorage.setItem(key, value);
    }, { list: keys, theme, extra });
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
    await page.getByRole("row", { name: "Auto Backup Game", exact: true }).waitFor();
  };
  const openSaves = async () => {
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.getByRole("row", { name: "Auto Backup Game", exact: true }).waitFor();
    await page.getByRole("row", { name: "Auto Backup Game", exact: true }).press("Enter");
    await page.getByRole("tab", { name: /^Saves/ }).click();
    await page.getByRole("heading", { name: "Backups", exact: true }).waitFor();
  };
  const playAndStop = async () => {
    await page.evaluate(async () => {
      const { api } = await import("/src/services/api.ts");
      await api.launchGame(91, "/games/Dev/Auto/0.9/Game.sh");
      await api.stopGame(91);
    });
  };

  const evidence = [];
  try {
    await page.setViewportSize({ width: 1280, height: 900 });
    for (const theme of ["dark", "light"]) {
      // 1. The open Saves section shows the new backup without a click.
      await seed(theme, {});
      await openSaves();
      await playAndStop();
      await page.getByText("After playing · version 0.9").first().waitFor({ timeout: 3000 });
      await page.getByText("Keeping the newest 5 automatic backups and all other backups.").waitFor();
      check((await page.getByTestId("auto-backup-note").count()) === 0, `${theme}: a game with a saves folder must show no message`);

      // 2. A failure names the game and the reason.
      await page.evaluate(() => localStorage.setItem("wlib-mock-auto-backup-fail", "Save backup folder not available"));
      await playAndStop();
      await page.getByText("Auto Backup Game: saves not backed up").waitFor({ timeout: 3000 });
      await page.getByText("Save backup folder not available").first().waitFor();

      // 3. Two detected folders: the message, until the user chooses one.
      await seed(theme, { "wlib-mock-saves-several": "1" });
      await openSaves();
      const note = page.getByTestId("auto-backup-note");
      await note.waitFor();
      check(/do not run for this game until you choose a saves folder/.test(await note.innerText()), `${theme}: wrong message`);
      await page.getByRole("button", { name: /^Use this/ }).first().click();
      await note.waitFor({ state: "detached" });

      // 4. No message while the setting is off.
      await seed(theme, { "wlib-mock-saves-several": "1", "wlib-mock-settings": "{}" });
      await openSaves();
      check((await note.count()) === 0, `${theme}: no message while automatic backups are off`);
      evidence.push(`${theme}: new row after exit, failure toast, message without a saves folder`);
    }
    check(errors.length === 0, `Unexpected browser errors: ${errors.join("; ")}`);
    return { status: "PASS", evidence };
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((prev) => {
      for (const [key, value] of prev) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
    if (viewport) await page.setViewportSize(viewport);
  }
}
