// SPDX-License-Identifier: GPL-3.0-or-later
// Run against Vite in an isolated playwright-cli session.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const game = {
    id: 91, title: "Versioned Quest", developer: "Dev", version: "1.0", latest_version: "1.0",
    exe_path: "/games/Dev/Versioned Quest/1.0/Game.sh", ownership: "owned",
  };
  const archivePath = "/downloads/Versioned_Quest-1.0.zip";
  const initial = await page.evaluate(() => Object.entries(localStorage));
  const viewport = page.viewportSize();
  const url = page.url();
  const errors = [];
  const onError = error => errors.push(String(error));
  page.on("pageerror", onError);
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const tv of [false, true]) {
      await page.evaluate(({ game, archivePath, tv }) => {
        localStorage.setItem("wlib-mock-download-demo", "1");
        localStorage.setItem("wlib-mock-games", JSON.stringify([game]));
        localStorage.setItem("wlib-mock-launch-targets", "[]");
        localStorage.setItem("wlib-mock-browse-archive", archivePath);
        localStorage.setItem("wlib-mock-settings", JSON.stringify({
          library_folder: "/games", library_folders: ["/games"], library_folder_pattern: "{creator}/{title}/{version}",
        }));
        localStorage.setItem("wlib-theme", tv ? "dark" : "light");
        localStorage.setItem("wlib-ui-motion", "off");
        if (tv) localStorage.setItem("wlib-tv-mode", "on");
        else localStorage.removeItem("wlib-tv-mode");
      }, { game, archivePath, tv });
      await page.goto("http://localhost:5173/");
      const title = page.getByText(game.title).first();
      await title.waitFor();
      await page.getByRole("link", { name: /Downloads/ }).click({ timeout: 5000 });
      await page.getByRole("button", { name: "Install update", exact: true }).click({ timeout: 5000 });
      const dialog = page.locator('[aria-labelledby="install-archive-title"]');
      const update = dialog.getByRole("radio", { name: "Update this game" });
      const another = dialog.getByRole("radio", { name: "Add as another version" });
      await dialog.getByPlaceholder("1.0", { exact: true }).waitFor();
      check(await dialog.getByPlaceholder("1.0", { exact: true }).inputValue() === "0.7", "Keep the downloaded version");
      check(await update.isChecked(), "Updates should start selected");
      await update.focus();
      if (tv) {
        await page.waitForFunction(() => performance.now() > 650);
        await page.evaluate(async () => {
          const pad = { mapping: "standard", axes: [], buttons: Array.from({ length: 16 }, () => ({ pressed: false })) };
          Object.defineProperty(navigator, "getGamepads", { configurable: true, value: () => [pad] });
          window.dispatchEvent(new CustomEvent("wlib-controller-presence", { detail: { present: true } }));
          window.dispatchEvent(new Event("gamepadconnected"));
          const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
          for (const index of [15, 15, 0]) {
            pad.buttons[index].pressed = true;
            await frame(); await frame();
            pad.buttons[index].pressed = false;
            await frame();
          }
        });
      } else {
        // "Add as another part" is between the two.
        await page.keyboard.press("ArrowRight");
        await page.keyboard.press("ArrowRight");
        await page.keyboard.press("Space");
      }
      check(await another.evaluate(el => el === document.activeElement && el.checked), "Mode focus and selection, TV " + tv);
      await page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });
      await page.goto("http://localhost:5173/");
      await title.click();
      await page.getByRole("tab", { name: /^Launch/ }).click();
      await page.getByRole("button", { name: "Install another version…" }).click();
      await another.waitFor();
      check(await another.isChecked(), "Game Detail should preselect another version");
      await dialog.getByRole("button", { name: "Browse", exact: true }).click();
      const name = dialog.getByLabel("Version name", { exact: true });
      await name.waitFor();
      check(await name.inputValue() === "v1.0", "Prefill name");
      const version = dialog.getByPlaceholder("1.0", { exact: true });
      await version.fill("1.2");
      check(await name.inputValue() === "v1.2", "Name follows version");
      await name.fill("");
      await dialog.getByText("Enter a version name.").waitFor();
      const install = dialog.getByRole("button", { name: "Install version" });
      check(await install.isDisabled(), "Empty name should disable install");
      await name.fill("Japanese");
      await version.fill("1.0");
      const root = "/games/Dev/Versioned Quest/1.0 (Japanese)";
      await dialog.getByText("Installs to: " + root, { exact: true }).waitFor({ timeout: 5000 });
      await install.click();
      const action = page.locator(".toast-action", { hasText: "Make default" });
      await page.getByText("Installed Japanese in a separate folder.").waitFor({ timeout: 8000 });
      const stored = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0].exe_path);
      check(await stored() === game.exe_path, "Default changed before toast action");
      await action.click({ timeout: 4000 });
      await page.getByText(/Default version switched to Japanese/).waitFor({ timeout: 4000 });
      check(await stored() === root + "/Game.exe", "Make default did not swap the target");
      await page.getByRole("button", { name: "Undo", exact: true }).click();
      await page.waitForFunction(path => JSON.parse(localStorage.getItem("wlib-mock-games"))[0].exe_path === path, game.exe_path);
    }
    check(!errors.length, errors.join("\n"));
    return "Passed desktop and TV mode";
  } finally {
    page.off("pageerror", onError);
    await page.evaluate(entries => {
      localStorage.clear();
      for (const [key, value] of entries) localStorage.setItem(key, value);
    }, initial);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
