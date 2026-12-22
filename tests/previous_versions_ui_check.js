// SPDX-License-Identifier: GPL-3.0-or-later
// Run against Vite in an isolated playwright-cli browser session.
async (page) => {
  const check = (ok, message) => {
    if (!ok) throw new Error(message);
  };
  const previousUrl = page.url();
  const viewport = page.viewportSize();
  const keys = [
    "wlib-mock-games",
    "wlib-mock-launch-targets",
    "wlib-mock-platform",
    "wlib-mock-settings",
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

  const contrast = async (locator) =>
    locator.evaluate((element) => {
      const luminance = (rgb) => {
        const channels = rgb
          .match(/[\d.]+/g)
          .slice(0, 3)
          .map(Number)
          .map((value) => {
            value /= 255;
            return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
          });
        return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.722;
      };
      let background = element;
      while (
        background &&
        ["rgba(0, 0, 0, 0)", "transparent"].includes(getComputedStyle(background).backgroundColor)
      ) {
        background = background.parentElement;
      }
      const a = luminance(getComputedStyle(element).color);
      const b = luminance(getComputedStyle(background || document.documentElement).backgroundColor);
      return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    });

  const seed = async ({ theme, tvMode = false }) => {
    await page.evaluate(
      ({ theme, tvMode }) => {
        delete window.pywebview;
        localStorage.setItem("wlib-theme", theme);
        localStorage.setItem("wlib-ui-motion", "off");
        localStorage.setItem("wlib-mock-platform", "linux");
        localStorage.setItem("wlib-interface-scale", "100");
        if (tvMode) localStorage.setItem("wlib-tv-mode", "on");
        else localStorage.removeItem("wlib-tv-mode");
        localStorage.removeItem("wlib-library-view-state");
        localStorage.setItem(
          "wlib-mock-settings",
          JSON.stringify({
            library_folder: "/games",
            library_folders: ["/games"],
            library_folder_pattern: "{creator}/{title}/{version}",
            previous_versions_keep: 1,
          }),
        );
        localStorage.setItem(
          "wlib-mock-games",
          JSON.stringify([
            {
              id: 91,
              title: "Versioned Quest",
              developer: "Dev",
              exe_path: "/games/Dev/Versioned Quest/0.9/Game.sh",
              version: "0.9",
              latest_version: "1.0",
              skipped_version: "0.9.5",
              finished_version: "0.8",
              default_target_label: "",
            },
          ]),
        );
        localStorage.setItem(
          "wlib-mock-launch-targets",
          JSON.stringify([
            {
              id: 910,
              game_id: 91,
              label: "v0.8",
              exe_path: "/games/Dev/Versioned Quest/0.8/Game.sh",
              sort_order: 0,
              version: "0.8",
              install_root: "/games/Dev/Versioned Quest/0.8",
              version_kind: "kept",
              trial_root: "/games/Dev/Versioned Quest/0.9",
              trial_seconds: 60,
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
            {
              id: 911,
              game_id: 91,
              label: "Japanese",
              exe_path: "/games/Dev/Versioned Quest/jp/Game.sh",
              sort_order: 1,
              version: "1.2",
              install_root: "/games/Dev/Versioned Quest/jp",
              version_kind: "installed",
              created_at: "2026-01-02T00:00:00Z",
              updated_at: "2026-01-02T00:00:00Z",
            },
            {
              id: 912,
              game_id: 91,
              label: "Config",
              exe_path: "/games/Dev/Versioned Quest/0.9/Config.sh",
              sort_order: 2,
              version: "",
              install_root: "",
              version_kind: "",
              created_at: "2026-01-03T00:00:00Z",
              updated_at: "2026-01-03T00:00:00Z",
            },
          ]),
        );
      },
      { theme, tvMode },
    );
    await page.goto("http://localhost:5173/", { waitUntil: "domcontentloaded" });
    await page.getByText("Versioned Quest").first().waitFor({ state: "visible", timeout: 10000 });
  };

  try {
    await page.setViewportSize({ width: 1280, height: 800 });

    // --- Part 1: InstallArchiveModal keep/try/remove choices & checkbox fallback (keyboard + controller, dark + light) ---
    for (const theme of ["dark", "light"]) {
      await seed({ theme });
      await page.evaluate(() => {
        window.dispatchEvent(
          new CustomEvent("wlib-install-archive", {
            detail: { gameId: 91, archivePath: "/downloads/Versioned_Quest-1.0.zip" },
          }),
        );
      });
      const installDialog = page.getByRole("dialog", { name: /Install update for Versioned Quest/i });
      await installDialog.waitFor({ state: "visible", timeout: 10000 });

      const radios = installDialog.getByTestId("old-version-radios");
      await radios.waitFor({ state: "visible", timeout: 5000 });
      const removeRadio = installDialog.getByTestId("old-version-remove");
      const tryRadio = installDialog.getByTestId("old-version-try");
      const keepRadio = installDialog.getByTestId("old-version-keep");
      check(await removeRadio.isChecked(), `${theme}: Remove old version should be preselected`);
      check(!(await tryRadio.isChecked()), `${theme}: Keep until tried should not be preselected`);
      check(!(await keepRadio.isChecked()), `${theme}: Keep as previous version should not be preselected`);
      check(
        (await installDialog.getByTestId("old-version-checkbox").count()) === 0,
        `${theme}: Checkbox should not show when keep is possible`,
      );
      check(
        (await radios.textContent()).includes("/games/Dev/Versioned Quest/0.9"),
        `${theme}: Old folder path must appear in keep/remove choices`,
      );

      // Keyboard navigation: ArrowDown from Remove -> Try, Space selects Try and shows prune warning + trial note.
      await removeRadio.focus();
      await page.keyboard.press("ArrowDown");
      const afterDown1 = await page.evaluate(() => document.activeElement?.getAttribute("data-testid"));
      check(afterDown1 === "old-version-try", `${theme}: ArrowDown should focus old-version-try, got ${afterDown1}`);
      await page.keyboard.press("Space");
      check(await tryRadio.isChecked(), `${theme}: Space should select Keep until tried`);
      const pruneWarn = installDialog.getByTestId("prune-versions-warning");
      await pruneWarn.waitFor({ state: "visible", timeout: 5000 });
      const warnText = await pruneWarn.textContent();
      check(
        warnText.includes("v0.8") && warnText.includes("/games/Dev/Versioned Quest/0.8") && /saves/i.test(warnText),
        `${theme}: Prune warning should name v0.8 folder and saves: ${warnText}`,
      );
      const trialNote = installDialog.getByTestId("prune-trial-note");
      await trialNote.waitFor({ state: "visible", timeout: 5000 });
      const noteText = await trialNote.textContent();
      check(
        noteText.includes("v0.9") && noteText.includes("v0.8") && noteText.includes("Remove old version"),
        `${theme}: Prune trial note should warn about unconfirmed v0.9 and keeping v0.8: ${noteText}`,
      );

      // ArrowDown again -> Keep, Space selects Keep.
      await page.keyboard.press("ArrowDown");
      const afterDown2 = await page.evaluate(() => document.activeElement?.getAttribute("data-testid"));
      check(afterDown2 === "old-version-keep", `${theme}: Second ArrowDown should focus old-version-keep, got ${afterDown2}`);
      await page.keyboard.press("Space");
      check(await keepRadio.isChecked(), `${theme}: Space should select Keep as previous version`);

      // Controller focus check on try radio.
      await page.evaluate(() => {
        document.documentElement.dataset.inputModality = "controller";
      });
      await tryRadio.focus();
      const ctrlFocused = await page.evaluate(() => document.activeElement?.getAttribute("data-testid"));
      check(ctrlFocused === "old-version-try", `${theme}: Controller focus should land on old-version-try, got ${ctrlFocused}`);

      if (theme === "dark") {
        // Switch Part to update to ordinary target "Config" -> checkbox form appears.
        await installDialog.locator("#install-part").selectOption("912");
        const checkboxLabel = installDialog.getByTestId("old-version-checkbox");
        await checkboxLabel.waitFor({ state: "visible", timeout: 5000 });
        check((await installDialog.getByTestId("old-version-radios").count()) === 0, "Radios should hide for ordinary target");
        const checkboxInput = checkboxLabel.locator('input[type="checkbox"]');
        check(await checkboxInput.isChecked(), "Remove old version checkbox starts checked");
        await checkboxInput.focus();
        await page.keyboard.press("Space");
        check(!(await checkboxInput.isChecked()), "Space should untick Remove old version checkbox");

        // Switch back to default target, then make destination equal old folder (in-place) -> checkbox appears.
        await installDialog.locator("#install-part").selectOption({ index: 0 });
        await radios.waitFor({ state: "visible", timeout: 5000 });
        const versionInput = installDialog.locator('input[placeholder="1.0"]');
        await versionInput.fill("0.9");
        await checkboxLabel.waitFor({ state: "visible", timeout: 5000 });
        check((await installDialog.getByTestId("old-version-radios").count()) === 0, "Radios should hide on in-place update");
      }

      await page.keyboard.press("Escape");
      await installDialog.waitFor({ state: "hidden", timeout: 5000 });
    }

    // --- Part 2: GameDetailModal Make default + Undo across dark, light, TV mode & controller ---
    for (const run of [
      { theme: "dark", tvMode: false },
      { theme: "light", tvMode: false },
      { theme: "dark", tvMode: true },
    ]) {
      await seed(run);
      await page.getByText("Versioned Quest").first().click();
      const detail = page.getByRole("dialog").first();
      await detail.waitFor({ state: "visible", timeout: 10000 });

      const launchTab = detail.getByRole("tab", { name: /^Launch/i });
      if (await launchTab.count()) await launchTab.click();

      const keptCard = detail.locator('[data-target-id="910"]');
      const installedCard = detail.locator('[data-target-id="911"]');
      const ordinaryCard = detail.locator('[data-target-id="912"]');
      await keptCard.waitFor({ state: "visible", timeout: 5000 });

      const makeDefaultKept = keptCard.getByTestId("make-default-btn");
      const makeDefaultInstalled = installedCard.getByTestId("make-default-btn");
      check(await makeDefaultKept.isVisible(), `${run.theme} tv=${run.tvMode}: Make default visible on kept target`);
      check(await makeDefaultInstalled.isVisible(), `${run.theme} tv=${run.tvMode}: Make default visible on installed target`);
      check(
        (await ordinaryCard.getByTestId("make-default-btn").count()) === 0,
        `${run.theme} tv=${run.tvMode}: Make default must not show on ordinary target`,
      );

      // Contrast check in light and dark themes.
      const btnContrast = await contrast(makeDefaultKept);
      check(
        btnContrast >= 4.5,
        `${run.theme} tv=${run.tvMode}: Make default contrast too low (${btnContrast.toFixed(2)})`,
      );

      // Controller focus check on Make default button.
      await page.evaluate(() => {
        document.documentElement.dataset.inputModality = "controller";
      });
      await makeDefaultKept.focus();
      const focusedTestId = await page.evaluate(() =>
        document.activeElement?.getAttribute("data-testid"),
      );
      check(
        focusedTestId === "make-default-btn",
        `${run.theme} tv=${run.tvMode}: controller focus should stay on make-default-btn`,
      );

      // Horizontal overflow check inside detail modal.
      const overflow = await detail.evaluate(
        (el) => el.scrollWidth - el.clientWidth,
      );
      check(overflow <= 2, `${run.theme} tv=${run.tvMode}: horizontal overflow ${overflow}px`);

      // Click Make default on kept v0.8 -> swaps to 0.8 default, target becomes v0.9 (kept), Config relocates.
      await makeDefaultKept.click();
      await page.waitForFunction(() => {
        const card = document.querySelector('[data-target-id="910"]');
        return card && card.textContent && card.textContent.includes("v0.9");
      });
      const ordTextAfter = await ordinaryCard.textContent();
      check(
        ordTextAfter.includes("/0.8/Config.sh"),
        `${run.theme}: ordinary target should relocate to 0.8 folder, got: ${ordTextAfter}`,
      );

      // Click Undo on the toast -> swaps back to 0.9 default and v0.8 target.
      const undoBtn = page.getByRole("button", { name: "Undo", exact: true }).first();
      await undoBtn.waitFor({ state: "visible", timeout: 5000 });
      await undoBtn.click();
      await page.waitForFunction(() => {
        const card = document.querySelector('[data-target-id="910"]');
        return card && card.textContent && card.textContent.includes("v0.8");
      });
      const ordTextUndo = await ordinaryCard.textContent();
      check(
        ordTextUndo.includes("/0.9/Config.sh"),
        `${run.theme}: Undo should relocate ordinary target back to 0.9, got: ${ordTextUndo}`,
      );

      // Click Make default on installed "Japanese" -> old default becomes v0.9 of kind installed.
      await makeDefaultInstalled.click();
      await page.waitForFunction(() => {
        const card = document.querySelector('[data-target-id="911"]');
        return (
          card &&
          card.getAttribute("data-target-kind") === "installed" &&
          card.textContent &&
          card.textContent.includes("v0.9")
        );
      });
      const undoBtn2 = page.getByRole("button", { name: "Undo", exact: true }).first();
      await undoBtn2.waitFor({ state: "visible", timeout: 5000 });
      await undoBtn2.click();
      await page.waitForFunction(() => {
        const card = document.querySelector('[data-target-id="911"]');
        return card && card.textContent && card.textContent.includes("Japanese");
      });
    }

    // --- Part 3: SettingsView rows for update_old_version and previous_versions_keep ---
    await page.goto("http://localhost:5173/#/settings", { waitUntil: "domcontentloaded" });
    const updateOldSelect = page.locator("#update-old-version");
    const prevKeepSelect = page.locator("#previous-versions-keep");
    await updateOldSelect.waitFor({ state: "visible", timeout: 10000 });
    await prevKeepSelect.waitFor({ state: "visible", timeout: 10000 });
    // Verify update_old_version sits above previous_versions_keep.
    const above = await page.evaluate(() => {
      const a = document.querySelector("#update-old-version")?.getBoundingClientRect();
      const b = document.querySelector("#previous-versions-keep")?.getBoundingClientRect();
      return Boolean(a && b && a.top < b.top);
    });
    check(above, "Old version after an update should appear above Previous versions to keep");
    check((await updateOldSelect.inputValue()) === "remove", "Settings update_old_version should default to remove");
    check((await prevKeepSelect.inputValue()) === "1", "Settings previous_versions_keep should show 1");

    // Settings search finds the new row.
    const searchInput = page.locator('input[type="search"], input[placeholder*="Search settings" i]').first();
    await searchInput.fill("rollback");
    const updateOldRow = page.locator('[data-settings-row="general-update-old-version"]');
    check(await updateOldRow.isVisible(), "Settings search should find Old version after an update");
    await searchInput.fill("");

    // Changing update_old_version saves immediately and preselects in Install update.
    await updateOldSelect.selectOption("try");
    await page.waitForFunction(() => {
      const raw = localStorage.getItem("wlib-mock-settings");
      return raw && JSON.parse(raw).update_old_version === "try";
    });
    await prevKeepSelect.selectOption("all");
    await page.waitForFunction(() => {
      const raw = localStorage.getItem("wlib-mock-settings");
      return raw && JSON.parse(raw).previous_versions_keep === "all";
    });

    // Open Install update for a new archive and confirm "try" is preselected.
    await page.evaluate(() => {
      window.dispatchEvent(
        new CustomEvent("wlib-install-archive", {
          detail: { gameId: 91, archivePath: "/downloads/Versioned_Quest-1.1.zip" },
        }),
      );
    });
    const preselectedDialog = page.getByRole("dialog", { name: /Install update for Versioned Quest/i });
    await preselectedDialog.waitFor({ state: "visible", timeout: 10000 });
    check(
      await preselectedDialog.getByTestId("old-version-try").isChecked(),
      "Install update should preselect Keep until I've tried the new version from Settings",
    );
    await page.keyboard.press("Escape");
    await preselectedDialog.waitFor({ state: "hidden", timeout: 5000 });

    check(errors.length === 0, `Page errors occurred: ${errors.join("; ")}`);
    return {
      ok: true,
      checked: [
        "install-modal-radios-dark-light",
        "install-modal-try-and-trial-note",
        "install-modal-checkbox",
        "make-default-dark",
        "make-default-light",
        "make-default-tv",
        "make-default-undo",
        "settings-update-old-version-search-save-preselect",
        "settings-previous-versions-keep",
      ],
    };
  } finally {
    page.off("pageerror", onError);
    if (viewport) await page.setViewportSize(viewport);
    await page.evaluate((entries) => {
      for (const [key, value] of entries) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
      delete document.documentElement.dataset.inputModality;
    }, previous);
    if (previousUrl && previousUrl !== "about:blank") {
      await page.goto(previousUrl, { waitUntil: "domcontentloaded" }).catch(() => {});
    }
  }
}
