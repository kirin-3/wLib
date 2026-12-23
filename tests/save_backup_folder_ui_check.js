// SPDX-License-Identifier: GPL-3.0-or-later
// Settings, "Save backup folder": move, cancel, errors, a missing folder and
// keyboard use, at 100 % (dark) and 150 % (light). Run against Vite in an
// isolated playwright-cli browser session.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const keys = [
    "wlib-mock-games", "wlib-mock-settings", "wlib-mock-platform", "wlib-mock-save-backup-move",
    "wlib-mock-save-backup-missing", "wlib-interface-scale", "wlib-tv-mode", "wlib-theme", "wlib-ui-motion",
  ];
  const previous = await page.evaluate((list) => list.map((key) => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);

  const row = page.locator('[data-settings-row="save-backup-folder"]');
  const field = page.locator("#settings-save-backup-folder");
  const dialog = page.getByRole("alertdialog").or(page.getByRole("dialog"));
  const folder = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").save_backup_folder || "");
  const enabled = () => page.waitForFunction(() => document.querySelector("#settings-save-backup-folder")?.disabled === false);
  const open = async (theme, scale, extra = {}, path = "/#/settings") => {
    await page.evaluate(({ list, theme, scale, extra }) => {
      delete window.pywebview;
      for (const key of list) localStorage.removeItem(key);
      localStorage.setItem("wlib-theme", theme);
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-interface-scale", String(scale));
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 91, title: "Folder Game", developer: "Dev", exe_path: "/games/Dev/Folder/0.9/Game.sh", version: "0.9", latest_version: "0.9" },
      ]));
      for (const [key, value] of Object.entries(extra)) localStorage.setItem(key, value);
    }, { list: keys, theme, scale, extra });
    await page.goto(new URL(path, previousUrl).toString());
    await page.reload();
  };

  const evidence = [];
  try {
    await page.setViewportSize({ width: 1280, height: 900 });
    for (const [theme, scale] of [["dark", 100], ["light", 150]]) {
      const at = `${theme}@${scale}%`;
      await open(theme, scale);
      await field.waitFor();
      await enabled();
      check((await field.inputValue()) === "", `${at}: the default must be empty`);

      // Keyboard only: type, Enter, Cancel in the question keeps the old folder.
      await field.focus();
      await page.keyboard.type("/mnt/sync");
      await page.keyboard.press("Enter");
      await dialog.getByText("12 save backups (48.0 MB) to /mnt/sync", { exact: false }).waitFor();
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "detached" });
      check((await field.inputValue()) === "" && (await folder()) === "", `${at}: Cancel must keep the old folder`);

      // Confirm: progress, and Cancel move has the focus.
      await field.focus();
      await page.keyboard.type("/mnt/sync");
      await page.keyboard.press("Enter");
      await dialog.getByRole("button", { name: "Move", exact: true }).waitFor();
      await dialog.getByRole("button", { name: "Move", exact: true }).focus();
      await page.keyboard.press("Enter");
      await row.getByText("Moving save backups…", { exact: false }).waitFor();
      await row.getByRole("progressbar").waitFor();
      check(await field.isDisabled(), `${at}: the field must be locked during the move`);
      const cancel = row.getByRole("button", { name: "Cancel move", exact: true });
      check(await cancel.evaluate((element) => element === document.activeElement), `${at}: focus must go to Cancel move`);
      const box = await row.boundingBox();
      check(box && box.x >= 0 && box.x + box.width <= 1280, `${at}: the row must fit the window`);
      check(await row.evaluate((element) => element.scrollWidth <= element.clientWidth + 1), `${at}: the row must not overflow`);
      await page.keyboard.press("Enter");
      await page.getByText("Move cancelled", { exact: true }).waitFor();
      await enabled();
      check((await folder()) === "" && (await field.inputValue()) === "", `${at}: a cancelled move must keep the old folder`);

      // A move that ends.
      await field.fill("/mnt/sync");
      await field.press("Enter");
      await dialog.getByRole("button", { name: "Move", exact: true }).click();
      await page.getByText("Save backup folder changed", { exact: true }).waitFor({ timeout: 5000 });
      await enabled();
      check((await folder()) === "/mnt/sync" && (await field.inputValue()) === "/mnt/sync", `${at}: the new folder must be in use`);

      // A move that goes on while the page was left and opened again.
      await field.fill("/mnt/other");
      await field.press("Enter");
      await dialog.getByRole("button", { name: "Move", exact: true }).click();
      await row.getByRole("progressbar").waitFor();
      await page.evaluate(() => { location.hash = "#/"; });
      await field.waitFor({ state: "detached" });
      await page.evaluate(() => { location.hash = "#/settings"; });
      await row.getByRole("progressbar").waitFor();
      await enabled();
      check((await field.inputValue()) === "/mnt/other", `${at}: the page must show the end of a running move`);

      // A refused folder: the reason, the old value, and the way back.
      await field.fill("relative/folder");
      await field.press("Tab");
      const error = page.locator("#save-backup-folder-error");
      await error.waitFor();
      check(/absolute path.*still uses \/mnt\/other/s.test(await error.innerText()), `${at}: wrong error text: ${await error.innerText()}`);
      check((await field.inputValue()) === "relative/folder", `${at}: the refused text must stay`);
      await row.getByRole("button", { name: "Cancel: Save backup folder", exact: true }).click();
      check((await field.inputValue()) === "/mnt/other" && (await error.count()) === 0, `${at}: Cancel must restore the path`);

      // A failed move keeps the old folder and says why.
      await page.evaluate(() => localStorage.setItem("wlib-mock-save-backup-move", JSON.stringify({ ms: 300, error: "The save backups were not moved: No space left on device" })));
      await field.fill("/mnt/full");
      await field.press("Enter");
      await dialog.getByRole("button", { name: "Move", exact: true }).click();
      await error.waitFor();
      check(/No space left on device/.test(await error.innerText()), `${at}: the reason must show`);
      check((await folder()) === "/mnt/other", `${at}: a failed move must keep the old folder`);
      const toast = page.getByText("Save backups not moved", { exact: true });
      await page.waitForTimeout(200);
      check((await toast.count()) === 0, `${at}: a failure beside the field needs no message too`);

      // It fails while the user is on another page: one message there, and the
      // reason beside the field on return, until the user answers it.
      const visit = async (hash) => { await page.evaluate((hash) => { location.hash = hash; }, hash); };
      await page.evaluate(() => localStorage.setItem("wlib-mock-save-backup-move", JSON.stringify({ ms: 1500, error: "Not enough free space." })));
      await field.fill("/mnt/small");
      await field.press("Enter");
      await dialog.getByRole("button", { name: "Move", exact: true }).click();
      await row.getByRole("progressbar").waitFor();
      await visit("#/updates");
      await toast.waitFor({ timeout: 5000 });
      check((await toast.count()) === 1, `${at}: one message on another page`);
      await page.getByText("Not enough free space. The old folder is still in use.").waitFor();
      await visit("#/settings");
      await error.waitFor();
      check(/Not enough free space\. wLib still uses \/mnt\/other/.test(await error.innerText()), `${at}: the reason must show on return: ${await error.innerText()}`);
      check((await field.inputValue()) === "/mnt/small", `${at}: the refused folder must show on return`);
      check((await toast.count()) <= 1, `${at}: no second message on return`);
      await row.getByRole("button", { name: "Cancel: Save backup folder", exact: true }).click();
      await visit("#/updates");
      await field.waitFor({ state: "detached" });
      await visit("#/settings");
      await enabled();
      check((await error.count()) === 0 && (await field.inputValue()) === "/mnt/other", `${at}: an answered failure must not come back`);

      // Clear without backups: no question.
      await page.evaluate(() => localStorage.setItem("wlib-mock-save-backup-move", JSON.stringify({ count: 0, bytes: 0 })));
      await field.fill("");
      await field.press("Enter");
      await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").save_backup_folder === "");
      check((await dialog.count()) === 0, `${at}: no question without backups`);

      // The drive is gone: say so, and offer the switch without a move.
      const missing = { "wlib-mock-save-backup-missing": "1", "wlib-mock-settings": JSON.stringify({ save_backup_folder: "/mnt/gone" }) };
      await open(theme, scale, missing);
      await page.locator("#save-backup-folder-missing").waitFor();
      await field.fill("");
      await field.press("Enter");
      await dialog.getByText("cannot be moved", { exact: false }).waitFor();
      await dialog.getByRole("button", { name: "Switch", exact: true }).click();
      await page.locator("#save-backup-folder-missing").waitFor({ state: "detached" });
      check((await folder()) === "", `${at}: the switch must leave the missing folder`);

      // Saves section and Storage page of a missing folder.
      await open(theme, scale, missing, "/#/");
      await page.getByRole("row", { name: "Folder Game", exact: true }).press("Enter");
      await page.getByRole("tab", { name: /^Saves/ }).click();
      await page.getByTestId("save-backups-unavailable").waitFor();
      check((await page.getByText("No backups yet.", { exact: true }).count()) === 0, `${at}: a missing folder is not "no backups"`);
      await open(theme, scale, missing, "/#/storage");
      const scan = page.getByRole("button", { name: /scan/i }).first();
      await scan.waitFor();
      await scan.click();
      const line = page.locator("[data-category-unavailable]");
      await line.waitFor({ timeout: 10000 });
      check(/Save backups: the folder was not available/.test(await line.innerText()), `${at}: Storage must say that the folder is missing`);
      evidence.push(`${at}: question, cancel, move, reopened page, refused folder, failure, clear, missing folder, Saves, Storage`);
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
