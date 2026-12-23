// SPDX-License-Identifier: GPL-3.0-or-later
// Settings, "Data folder": the question, refusals, the hand-over to Sync, the
// override, the result after the restart, keyboard and controller, at 100 %
// (dark) and 150 % (light). Run against Vite in an isolated playwright-cli
// browser session.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const KEY = "wlib-mock-data-folder";
  const keys = [
    "wlib-mock-settings", "wlib-mock-platform", KEY, "wlib-interface-scale", "wlib-tv-mode", "wlib-theme",
    "wlib-ui-motion", "wlib-mock-sync",
  ];
  const previous = await page.evaluate((list) => list.map((key) => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);

  const DEFAULT = "/home/me/.local/share/wLib";
  const row = page.locator('[data-settings-row="advanced-data-folder"]');
  const field = page.locator("#settings-data-folder");
  const error = page.locator("#data-folder-error");
  const dialog = page.getByRole("alertdialog").or(page.getByRole("dialog"));
  const stored = () => page.evaluate((key) => JSON.parse(localStorage.getItem(key) || "{}"), KEY);
  const enabled = () => page.waitForFunction(() => document.querySelector("#settings-data-folder")?.disabled === false);
  const open = async (theme, scale, state = {}, path = "/#/settings") => {
    await page.evaluate(({ list, key, theme, scale, state }) => {
      delete window.pywebview;
      for (const item of list) localStorage.removeItem(item);
      localStorage.setItem("wlib-theme", theme);
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-interface-scale", String(scale));
      localStorage.setItem(key, JSON.stringify(state));
    }, { list: keys, key: KEY, theme, scale, state });
    await page.goto(new URL(path, previousUrl).toString());
    await page.reload();
  };
  const settings = async (...args) => { await open(...args); await field.waitFor(); await enabled(); };
  const submit = async (value) => { await field.fill(value); await field.press("Enter"); };

  const evidence = [];
  try {
    await page.setViewportSize({ width: 1280, height: 900 });
    for (const [theme, scale] of [["dark", 100], ["light", 150]]) {
      const at = `${theme}@${scale}%`;
      await settings(theme, scale);
      check((await field.inputValue()) === DEFAULT, `${at}: the current path must show`);
      check((await row.getByRole("button", { name: "Use default folder" }).count()) === 0, `${at}: nothing to go back to`);

      // Keyboard only. Escape in the question changes nothing.
      await field.focus();
      await page.keyboard.press("ControlOrMeta+a");
      await page.keyboard.type("/mnt/root");
      await page.keyboard.press("Enter");
      await dialog.getByText("moves 3.0 GB to /mnt/root/wLib, and starts again", { exact: false }).waitFor();
      check((await dialog.getByText("saved logins").count()) === 0, `${at}: no warning for a private folder`);
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "detached" });
      check((await field.inputValue()) === DEFAULT && (await stored()).path === undefined, `${at}: Cancel must change nothing`);
      const box = await row.boundingBox();
      check(box && box.x >= 0 && box.x + box.width <= 1280, `${at}: the row must fit the window`);
      check(await row.evaluate((element) => element.scrollWidth <= element.clientWidth + 1), `${at}: the row must not overflow`);

      // Refusals show beside the field and keep the text.
      for (const [bad, text] of [["relative/x", /absolute path/], ["/mnt/missing", /does not exist/], ["/mnt/exfat", /links that the Wine prefix/]]) {
        await submit(bad);
        await error.waitFor();
        await page.waitForFunction((source) => new RegExp(source).test(document.querySelector("#data-folder-error")?.textContent ?? ""), text.source);
        check((await error.innerText()).includes(`wLib still uses ${DEFAULT}.`), `${at}: the folder in use must be named`);
        check((await field.inputValue()) === bad, `${at}: the refused text must stay`);
        check((await row.getByRole("button", { name: "Set up Sync there" }).count()) === 0, `${at}: Sync is only for network folders`);
      }
      await row.getByRole("button", { name: "Cancel: Data folder", exact: true }).click();
      check((await field.inputValue()) === DEFAULT && (await error.count()) === 0, `${at}: Cancel must restore the path`);
      // An empty field is no wish to move the data.
      await field.fill("");
      await field.press("Tab");
      check((await field.inputValue()) === DEFAULT && (await dialog.count()) === 0, `${at}: an empty field must restore the path`);

      // Running work refuses the change after the question.
      await settings(theme, scale, { busy: "A game is running. Close it, then try again.", exposed: true });
      await submit("/mnt/big");
      await dialog.getByText("may be able to read your saved logins", { exact: false }).waitFor();
      await dialog.getByRole("button", { name: "Move and restart", exact: true }).click();
      await error.waitFor();
      check(/A game is running/.test(await error.innerText()), `${at}: the reason must show`);

      // The change, the restart, and its result.
      await settings(theme, scale);
      await submit("/mnt/big");
      await dialog.getByRole("button", { name: "Move and restart", exact: true }).click();
      await row.getByText("wLib closes now and starts again…").waitFor();
      check(await field.isDisabled(), `${at}: the field must be locked while wLib closes`);
      await page.getByText("wLib's data is now in /mnt/big.", { exact: false }).waitFor({ timeout: 10000 });
      await enabled();
      check((await field.inputValue()) === "/mnt/big", `${at}: the new folder must show`);
      await page.waitForFunction((key) => JSON.parse(localStorage.getItem(key)).result === "", KEY);
      await page.reload();
      await enabled();
      await page.waitForTimeout(500);
      check((await page.getByText("Data folder changed", { exact: true }).count()) === 0, `${at}: the result shows once`);

      // Back to the default folder with a button.
      await row.getByRole("button", { name: "Use default folder", exact: true }).click();
      await dialog.getByText(`to ${DEFAULT}, and starts again`, { exact: false }).waitFor();
      await dialog.getByRole("button", { name: "Move and restart", exact: true }).click();
      await page.getByText(`wLib's data is now in ${DEFAULT}.`, { exact: false }).waitFor({ timeout: 10000 });

      // An existing library.
      await enabled();
      await submit("/mnt/library");
      await dialog.getByText("copies and merges nothing", { exact: false }).waitFor();
      await dialog.getByRole("button", { name: "Use it and restart", exact: true }).click();
      await page.getByText("wLib now uses the library in /mnt/library.", { exact: false }).waitFor({ timeout: 10000 });

      // A failed move, on any page; files that are left, in Settings.
      await open(theme, scale, { result: "failed", error: "The drive was disconnected." }, "/#/updates");
      await page.getByText(`The drive was disconnected. wLib still uses ${DEFAULT}.`, { exact: true }).waitFor({ timeout: 10000 });
      // In Settings the reason stays beside the field, also when the message is gone.
      await settings(theme, scale, { result: "failed", error: "The drive was disconnected.", wanted: "/mnt/usb" });
      await error.waitFor();
      check((await error.innerText()).includes("The drive was disconnected."), `${at}: the reason must show beside the field`);
      check((await field.inputValue()) === "/mnt/usb", `${at}: the wanted folder must stay in the field`);
      await field.press("Escape");
      check((await error.count()) === 0 && (await field.inputValue()) === DEFAULT, `${at}: Escape must take the reason away`);
      await settings(theme, scale, { path: "/mnt/big", left_in: DEFAULT, left: ["wlib.db"], left_count: 1, left_kept: true });
      check(/Another wLib used the library.*left that folder as it is/.test(await page.getByTestId("data-folder-left").innerText()), `${at}: a kept folder must show`);
      await settings(theme, scale, { path: "/mnt/big", left_in: DEFAULT, left: ["covers/a.png"], left_count: 1 });
      check(/could not delete 1 file in .*covers\/a\.png/.test(await page.getByTestId("data-folder-left").innerText()), `${at}: files that are left must show`);

      // The environment variable wins: read only.
      await settings(theme, scale, { path: "/tmp/test", override: true });
      check(await field.evaluate((element) => element.readOnly), `${at}: the field must be read only`);
      check((await row.getByRole("button").count()) === 0, `${at}: no buttons with the variable`);
      check(/WLIB_DATA_DIR/.test(await page.locator("#data-folder-override").innerText()), `${at}: the variable must be named`);

      // A network folder goes on to Sync, and nothing syncs before the user says so.
      await settings(theme, scale);
      await submit("/mnt/nas/wLib");
      await error.waitFor();
      check(/network drive.*use Sync/.test(await error.innerText()), `${at}: the reason must name Sync`);
      await row.getByRole("button", { name: "Set up Sync there", exact: true }).click();
      const offer = page.getByTestId("sync-suggestion");
      await offer.waitFor();
      check((await offer.innerText()).includes("/mnt/nas/wLib"), `${at}: the folder must be filled in`);
      check((await page.locator("#sync-location").inputValue()) === "folder", `${at}: Folder must be selected`);
      await page.waitForTimeout(700);
      await page.getByText("Sync is off", { exact: true }).waitFor();
      check((await page.getByRole("button", { name: "Disconnect" }).count()) === 0, `${at}: nothing is connected yet`);
      await offer.getByRole("button", { name: "Not now", exact: true }).click();
      check((await offer.count()) === 0 && (await page.locator("#sync-location").inputValue()) === "", `${at}: Not now must leave Sync off`);
      await page.goto(new URL("/#/settings", previousUrl).toString());
      await enabled();
      await submit("/mnt/nas/wLib");
      await row.getByRole("button", { name: "Set up Sync there", exact: true }).click();
      await offer.getByRole("button", { name: "Use this folder", exact: true }).click();
      await page.getByRole("button", { name: "Disconnect" }).waitFor();
      check((await page.locator(".sync-path").innerText()).includes("/mnt/nas/wLib"), `${at}: Sync must use the folder after the confirmation`);

      // Controller: from the row's button to the question and back.
      await settings(theme, scale, { path: "/mnt/big" });
      const back = row.getByRole("button", { name: "Use default folder", exact: true });
      // A button that is held while the page loads is ignored.
      await page.waitForFunction(() => performance.now() > 650);
      await page.evaluate(async () => {
        const pad = { mapping: "standard", axes: [], buttons: Array.from({ length: 16 }, () => ({ pressed: false })) };
        Object.defineProperty(navigator, "getGamepads", { configurable: true, value: () => [pad] });
        window.dispatchEvent(new CustomEvent("wlib-controller-presence", { detail: { present: true } }));
        window.dispatchEvent(new Event("gamepadconnected"));
        const frame = () => new Promise((resolve) => requestAnimationFrame(resolve));
        window.__press = async (index) => {
          pad.buttons[index].pressed = true;
          await frame(); await frame();
          pad.buttons[index].pressed = false;
          await frame(); await frame();
        };
      });
      await back.focus();
      await page.evaluate(() => window.__press(0));
      await dialog.getByRole("button", { name: "Move and restart", exact: true }).waitFor();
      await page.evaluate(() => window.__press(1));
      await dialog.waitFor({ state: "detached" });
      check((await stored()).path === "/mnt/big", `${at}: B must cancel the question`);
      evidence.push(`${at}: question, refusals, busy, move, result once, default folder, existing library, failure, left files, override, Sync, controller`);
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
