// SPDX-License-Identifier: GPL-3.0-or-later
// Run against Vite in an isolated playwright-cli browser session.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-mock-switch-backup-fail",
    "wlib-mock-switch-backup-delay",
    "wlib-mock-platform",
    "wlib-interface-scale",
    "wlib-tv-mode",
    "wlib-library-view-state",
    "wlib-theme",
    "wlib-ui-motion",
  ];
  const previous = await page.evaluate(
    (list) => list.map((key) => [key, localStorage.getItem(key)]),
    keys,
  );
  const errors = [];
  const onError = (error) => errors.push(String(error));
  page.on("pageerror", onError);

  const seed = async (theme, scale) => {
    await page.evaluate(
      ({ theme, scale }) => {
        delete window.pywebview;
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-mock-platform", "linux");
        localStorage.setItem("wlib-interface-scale", String(scale));
        localStorage.removeItem("wlib-tv-mode");
        localStorage.removeItem("wlib-library-view-state");
        localStorage.removeItem("wlib-mock-settings");
        localStorage.setItem("wlib-mock-switch-backup-delay", "350");
        localStorage.setItem("wlib-mock-switch-backup-fail", "Backup failed: No space left on device");
        localStorage.setItem(
          "wlib-mock-games",
          JSON.stringify([
            {
              id: 91,
              title: "Switch Backup Game",
              developer: "Dev",
              exe_path: "/games/Dev/Switch/0.9/Game.sh",
              version: "0.9",
              latest_version: "0.9",
            },
          ]),
        );
      },
      { theme, scale },
    );
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
    await page.getByRole("row", { name: "Switch Backup Game", exact: true }).waitFor();
  };

  const evidence = [];
  try {
    await page.setViewportSize({ width: 1280, height: 900 });

    for (const [theme, scale] of [
      ["dark", 100],
      ["light", 150],
    ]) {
      await seed(theme, scale);

      // 1. Settings: switch exists near save backup limit, defaults on, toggles and persists.
      await page.goto(new URL("/#/settings", previousUrl).toString());
      const switchInput = page.getByRole("switch", {
        name: "Back up saves before a version switch",
        exact: true,
      });
      await switchInput.waitFor();
      check(await switchInput.isChecked(), `${theme}@${scale}% switch must default to on`);
      await switchInput.click({ force: true });
      await page.waitForTimeout(100);
      check(!(await switchInput.isChecked()), `${theme}@${scale}% switch must toggle off`);
      const storedOff = await page.evaluate(
        () => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").backup_saves_on_version_switch,
      );
      check(storedOff === false, `${theme}@${scale}% off state must persist`);
      await switchInput.click({ force: true });
      await page.waitForTimeout(100);
      check(await switchInput.isChecked(), `${theme}@${scale}% switch must toggle back on`);

      // 2. Library: Play shows "Backing up saves…", then confirm dialog with reason + "Launch anyway" + "Cancel".
      await page.goto(new URL("/#/", previousUrl).toString());
      const card = page.getByRole("row", { name: "Switch Backup Game", exact: true });
      await card.waitFor();
      await card.getByRole("button", { name: "Play Switch Backup Game", exact: true }).click();

      // Busy text appears while waiting on backup.
      await card.getByText("Backing up saves…").first().waitFor({ timeout: 2000 });

      // Confirm dialog appears on failure with reason, Cancel, and Launch anyway.
      const dialog = page.getByRole("alertdialog").or(page.getByRole("dialog"));
      await dialog.getByText("No space left on device", { exact: false }).waitFor({ timeout: 3000 });
      const cancelBtn = dialog.getByRole("button", { name: "Cancel", exact: true });
      const launchAnywayBtn = dialog.getByRole("button", { name: "Launch anyway", exact: true });
      await cancelBtn.waitFor();
      await launchAnywayBtn.waitFor();

      // Cancel does not start the game.
      await cancelBtn.click();
      await page.waitForTimeout(150);
      check(
        (await card.getByRole("button", { name: "Stop Switch Backup Game", exact: true }).count()) === 0,
        `${theme}@${scale}% Cancel must not start the game`,
      );

      // Launch again -> click "Launch anyway" -> game starts without backup.
      await card.getByRole("button", { name: "Play Switch Backup Game", exact: true }).click();
      await dialog.getByRole("button", { name: "Launch anyway", exact: true }).waitFor({ timeout: 3000 });
      await dialog.getByRole("button", { name: "Launch anyway", exact: true }).click();
      await card.getByRole("button", { name: "Stop Switch Backup Game", exact: true }).waitFor({ timeout: 3000 });

      evidence.push(`${theme}@${scale}%: Settings switch, Backing up saves… state, Cancel refusal, Launch anyway start`);
    }

    check(errors.length === 0, `Unexpected browser errors: ${errors.join("; ")}`);
    return { status: "PASS", evidence };
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((prev) => {
      delete window.pywebview;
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
