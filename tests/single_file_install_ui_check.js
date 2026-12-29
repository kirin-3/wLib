// SPDX-License-Identifier: GPL-3.0-or-later
// A game that is one launch file in the install dialog (install-single-file-games), mock UI.
// Run with: playwright-cli run-code --filename tests/single_file_install_ui_check.js
// Screenshots go to the folder in localStorage key "wlib-check-shots" when set.
async (page) => {
  let step = "start";
  const check = (ok, message) => { if (!ok) throw new Error(`${step}: ${message}`); };
  const viewport = page.viewportSize();
  const keys = [
    "wlib-mock-games", "wlib-mock-launch-targets", "wlib-mock-platform", "wlib-mock-settings", "wlib-mock-source-hints", "wlib-mock-source-kind",
    "wlib-mock-browse-archive", "wlib-interface-scale", "wlib-tv-mode", "wlib-library-view-state", "wlib-theme", "wlib-ui-motion",
  ];
  const previous = await page.evaluate((list) => list.map((key) => [key, localStorage.getItem(key)]), keys);
  const shots = await page.evaluate(() => localStorage.getItem("wlib-check-shots") || "");
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);
  const calls = [];
  const onConsole = async (message) => {
    if (!/Mocking call to install_archive/.test(message.text())) return;
    calls.push(await Promise.all(message.args().map((arg) => arg.jsonValue().catch(() => null))));
  };
  page.on("console", onConsole);

  const dialog = page.getByRole("dialog").filter({ has: page.locator("#install-archive-file") });
  const file = dialog.locator("#install-archive-file");
  const note = dialog.getByTestId("single-file-note");
  const warnings = dialog.getByTestId("single-file-warning");
  const password = dialog.getByTestId("archive-password-field");
  const installButton = (name) => dialog.getByRole("button", { name, exact: true });
  const old = (id) => dialog.getByTestId(`old-version-${id}`);
  const contrast = (locator) => locator.evaluate((element) => {
    const luminance = (rgb) => {
      const [r, g, b] = rgb.match(/[\d.]+/g).slice(0, 3).map((value) => {
        const channel = Number(value) / 255;
        return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
      });
      return r * 0.2126 + g * 0.7152 + b * 0.0722;
    };
    let back = element;
    while (back && ["rgba(0, 0, 0, 0)", "transparent"].includes(getComputedStyle(back).backgroundColor)) back = back.parentElement;
    const a = luminance(getComputedStyle(element).color);
    const b = luminance(getComputedStyle(back || document.documentElement).backgroundColor);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  });

  const start = async ({ theme, hints = "", oldVersion = "remove", tv = false, scale = "100" }) => {
    await page.evaluate(({ theme, hints, oldVersion, tv, scale, keys }) => {
      delete window.pywebview;
      for (const key of keys) localStorage.removeItem(key);
      const values = {
        "wlib-theme": theme, "wlib-ui-motion": "off", "wlib-mock-platform": "linux", "wlib-interface-scale": scale,
        "wlib-mock-source-hints": hints, ...(tv ? { "wlib-tv-mode": "on" } : {}),
        "wlib-mock-settings": JSON.stringify({
          library_folder: "/games", library_folders: ["/games"], library_folder_pattern: "{creator}/{title}/{version}",
          update_old_version: oldVersion,
        }),
        "wlib-mock-games": JSON.stringify([{
          id: 91, title: "Back to the FU", developer: "Dev", exe_path: "/games/Dev/Back to the FU/0.9/Game.exe",
          version: "0.9", latest_version: "1.0",
        }]),
        "wlib-mock-launch-targets": "[]",
      };
      for (const [key, value] of Object.entries(values)) localStorage.setItem(key, value);
    }, { theme, hints, oldVersion, tv, scale, keys });
    await page.goto("http://localhost:5173/", { waitUntil: "domcontentloaded" });
    await page.getByText("Back to the FU").first().waitFor({ timeout: 10000 });
    calls.length = 0;
  };
  const open = async (detail = {}) => {
    await page.evaluate((value) => window.dispatchEvent(new CustomEvent("wlib-install-archive", { detail: value })), detail);
    await dialog.waitFor({ timeout: 10000 });
  };
  const choose = async (path) => {
    await file.fill(path);
    await file.press("Tab");
  };
  const close = async () => {
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
  };
  const shot = async (name) => {
    if (shots) await page.screenshot({ path: `${shots}/single-file-${name}.png` });
  };
  const sent = () => JSON.stringify(calls);

  try {
    await page.setViewportSize({ width: 1280, height: 900 });
    for (const theme of ["dark", "light"]) {
      step = `${theme} new game`;
      await start({ theme });
      await open();
      check((await dialog.innerText()).includes("single game file"), "the intro does not name game files");
      check(await dialog.getByLabel("Archive or game file").isVisible(), "file label is missing");
      check((await file.getAttribute("placeholder")).includes("Game.exe"), "placeholder has no game file");
      await choose("/downloads/My_Game-1.2.swf");
      await note.waitFor();
      check(await dialog.locator('input[placeholder="Game title"]').inputValue() === "My Game", "title was not guessed");
      check(await dialog.locator('input[placeholder="1.0"]').inputValue() === "1.2", "version was not guessed");
      check(await warnings.count() === 0, "a warning without a hint");
      check(await password.count() === 0, "the password field shows for a single file");
      check(!(await dialog.getByLabel("Delete the file after install").isChecked()), "the user's file would be deleted");
      check(await contrast(note) >= 4.5, "the note is hard to read");
      await installButton("Install game").click();
      await dialog.getByText(/copying \d+%/).waitFor({ timeout: 5000 });
      await dialog.getByRole("progressbar", { name: "Install progress" }).waitFor();
      await dialog.getByText("Installed to").waitFor({ timeout: 8000 });
      await close();

      step = `${theme} a folder has no percent`;
      await page.evaluate(() => localStorage.setItem("wlib-mock-source-kind", "folder"));
      await open();
      await choose("/downloads/Torrent-1.0.zip");
      await installButton("Install game").click();
      // The second look at the progress has a size.
      await dialog.getByText("copying").waitFor({ timeout: 5000 });
      await page.waitForTimeout(1500);
      check(/copying(?! \d)/.test(await dialog.innerText()), "a copied folder shows a percent");
      check(await dialog.getByRole("progressbar").count() === 0, "a copied folder shows a progress bar");
      await dialog.getByText("Installed to").waitFor({ timeout: 8000 });
      await close();
      await page.evaluate(() => localStorage.removeItem("wlib-mock-source-kind"));

      step = `${theme} archive as before`;
      await open();
      await choose("/downloads/Other-1.0.zip");
      await password.waitFor();
      check(await note.count() === 0, "the note shows for an archive");
      check(await dialog.getByLabel("Delete archive after install").isVisible(), "the archive option changed");
      await choose("/downloads/Game.apk");
      await dialog.getByText("cannot install this file type").waitFor();
      check(await installButton("Install game").isDisabled(), "an .apk can be installed");
      await close();

      step = `${theme} update without a warning`;
      await open({ gameId: 91, archivePath: "/downloads/Back to the FU.exe" });
      await note.waitFor();
      check(await old("remove").isChecked(), "the choice from Settings is not preselected");
      await close();

      for (const [hint, text] of [["installer", "looks like an installer"], ["self_extractor", "self-extracting archive"], ["needs_files", "probably not start"]]) {
        step = `${theme} ${hint}`;
        await start({ theme, hints: hint });
        await open({ gameId: 91, archivePath: "/downloads/Back to the FU.exe" });
        await warnings.first().waitFor();
        check((await warnings.innerText()).includes(text), "wrong sentence");
        check(!(await warnings.innerText()).includes("Import folder"), "Import folder is no help for an update");
        check(await contrast(warnings.locator("p")) >= 4.5, "the warning is hard to read");
        check(await old("try").isChecked(), "the old version is not kept by default");
        await shot(`${theme}-${hint}`);
        // The user's own choice stays when the same file is read again.
        await old("remove").focus();
        await page.keyboard.press("Space");
        check(await old("remove").isChecked(), "the keyboard cannot choose Remove");
        await file.focus();
        await file.evaluate((element) => element.dispatchEvent(new Event("change", { bubbles: true })));
        await note.waitFor();
        await page.waitForTimeout(400);
        check(await old("remove").isChecked(), "the user's choice was lost");
        await close();
        await open({ archivePath: "/downloads/New.exe" });
        await warnings.first().waitFor();
        check((await warnings.innerText()).includes("Import folder") === (hint === "needs_files"), "Import folder hint for a new game");
        check(await installButton("Install game").isEnabled(), "a warning blocks the install");
        await close();
      }

      step = `${theme} install after a warning, by keyboard`;
      await start({ theme, hints: "installer", oldVersion: "keep" });
      await open({ gameId: 91, archivePath: "/downloads/Back to the FU.exe" });
      await warnings.first().waitFor();
      check(await old("keep").isChecked(), "Keep from Settings changed");
      await installButton("Install update").focus();
      await page.keyboard.press("Enter");
      await dialog.getByText("Installed to").waitFor({ timeout: 8000 });
      check(calls.length === 1, `one install expected: ${sent()}`);
      await close();
    }

    step = "in-place update";
    await start({ theme: "dark", hints: "installer" });
    await open({ gameId: 91, archivePath: "/downloads/Back to the FU.exe" });
    await warnings.first().waitFor();
    await dialog.locator('input[placeholder="1.0"]').fill("0.9");
    const box = dialog.getByTestId("old-version-checkbox").locator("input");
    await box.waitFor();
    check(!(await box.isChecked()), "the checkbox removes the old version");
    await close();

    step = "controller in TV mode";
    await start({ theme: "dark", hints: "needs_files", tv: true, scale: "150" });
    await open({ archivePath: "/downloads/New.exe" });
    await warnings.first().waitFor();
    const pad = (action) => page.evaluate(async (act) => {
      document.documentElement.dataset.inputModality = "controller";
      const module = "/src/utils/controllerActions.ts";
      (await import(module)).dispatchController(act, () => {});
    }, action);
    // Down to the buttons, then right from Cancel to Install.
    let reached = false;
    for (let i = 0; i < 30 && !reached; i += 1) {
      const onCancel = await installButton("Cancel").evaluate((element) => element === document.activeElement);
      await pad({ type: "move", direction: onCancel ? "right" : "down" });
      reached = await installButton("Install game").evaluate((element) => element === document.activeElement);
    }
    check(reached, "the controller does not reach Install");
    await shot("tv");
    await pad({ type: "activate" });
    await dialog.getByText("Installed to").waitFor({ timeout: 8000 });

    check(errors.length === 0, errors.join("\n"));
    return "single file install UI check passed";
  } finally {
    page.off("pageerror", onError);
    page.off("console", onConsole);
    await page.evaluate((list) => {
      for (const [key, value] of list) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto("http://localhost:5173/");
  }
}
