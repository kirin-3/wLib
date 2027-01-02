// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite browser session with playwright-cli run-code --filename.
async (page) => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const errors = [];
  const verifyContrast = async () => {
    const failures = await page.locator(".sync-panel, .sync-dialog, .backup-passphrase-fields").evaluateAll(roots => {
      const rgb = value => (value.match(/[\d.]+/g) || []).map(Number);
      const luminance = color => rgb(color).slice(0, 3).map(c => c / 255).map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4).reduce((sum, c, index) => sum + c * [.2126, .7152, .0722][index], 0);
      const failed = [];
      for (const root of roots) for (const el of root.querySelectorAll("h3, p, label, strong, span, dt, dd, button, select, input[type=password]")) {
        // Decorative icons are hidden from assistive technology and carry no text.
        if (!el.getClientRects().length || el.disabled || el.closest('[aria-hidden="true"]')) continue;
        let ancestor = el;
        while (ancestor.parentElement && rgb(getComputedStyle(ancestor).backgroundColor).length === 4 && rgb(getComputedStyle(ancestor).backgroundColor)[3] === 0) ancestor = ancestor.parentElement;
        const color = luminance(getComputedStyle(el).color);
        const background = luminance(getComputedStyle(ancestor).backgroundColor);
        const ratio = (Math.max(color, background) + .05) / (Math.min(color, background) + .05);
        if (ratio < 4.5) failed.push({ text: el.textContent?.slice(0, 40), ratio });
      }
      return failed;
    });
    check(failures.length === 0, "Text contrast below 4.5:1: " + JSON.stringify(failures));
  };
  const onError = error => errors.push(error.message);
  page.on("pageerror", onError);
  const keys = ["wlib-mock-games", "wlib-mock-sync", "wlib-theme", "wlib-ui-motion", "wlib-nav-collapsed"];
  const previousViewport = page.viewportSize();
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    // The export checks below count the games, so start from an empty library.
    // The sidebar starts expanded, so its width follows the window only.
    await page.evaluate(() => { localStorage.setItem("wlib-mock-games", "[]"); localStorage.setItem("wlib-nav-collapsed", "false"); });
    await page.keyboard.press("Escape");
    const url = new URL("/#/sync", page.url().startsWith("http") ? page.url() : "http://localhost:5173/").toString();
    const setState = async (state, extra = {}) => {
      await page.evaluate(({ state, extra }) => localStorage.setItem("wlib-mock-sync", JSON.stringify({ state, location: state === "off" ? "" : "folder", folder_path: "/browser/mock/sync", last_synced_at: state === "off" ? "" : "2026-10-09T12:00:00Z", last_device: "Browser mock device", ...extra })), { state, extra });
      await page.goto(url);
      await page.reload();
      await page.getByRole("heading", { name: "Library sync", exact: true }).waitFor();
    };
    for (const theme of ["light", "dark"]) {
      // Motion off: the width checks below must not measure the nav mid-collapse.
      await page.evaluate(theme => { localStorage.setItem("wlib-theme", theme); localStorage.setItem("wlib-ui-motion", "off"); }, theme);
      await setState("off");
      await page.evaluate(theme => document.documentElement.classList.toggle("light", theme === "light"), theme);
      await page.getByLabel("Sync location").selectOption("dropbox");
      await page.getByRole("button", { name: "Connect Dropbox", exact: true }).click();
      await page.getByRole("button", { name: "Sync now", exact: true }).click();
      await verifyContrast();
      await page.getByRole("button", { name: "Disconnect", exact: true }).click();
      await page.getByText("Sync is off", { exact: true }).waitFor();
      await page.getByLabel("Sync location").selectOption("gdrive");
      await page.getByRole("button", { name: "Connect Google Drive", exact: true }).click();
      await page.getByText("Connected account: mock@example.com", { exact: true }).waitFor();
      await verifyContrast();
      await page.getByRole("button", { name: "Disconnect", exact: true }).click();
      await page.getByText("Sync is off", { exact: true }).waitFor();
      await page.getByLabel("Sync location").selectOption("dropbox");
      await page.getByRole("button", { name: "Connect Dropbox", exact: true }).click();
      await page.getByRole("button", { name: "Sync now", exact: true }).click();
      await page.getByRole("checkbox", { name: "Encrypt the sync file with a passphrase", exact: true }).click();
      await page.getByRole("dialog").waitFor();
      await verifyContrast();
      await page.getByLabel("Passphrase", { exact: true }).fill("mock-passphrase");
      await page.getByLabel("Confirm passphrase", { exact: true }).fill("wrong");
      // The fields are checked as the user types; the button stays off until they match.
      await page.getByText("The passphrases do not match.", { exact: true }).waitFor();
      check(await page.getByLabel("Confirm passphrase", { exact: true }).getAttribute("aria-invalid") === "true", "Mismatched confirmation must be invalid");
      check(await page.getByRole("button", { name: "Enable encryption", exact: true }).isDisabled(), "Enable encryption must wait for matching passphrases");
      await page.getByLabel("Confirm passphrase", { exact: true }).fill("mock-passphrase");
      await page.getByText("The passphrases match.", { exact: true }).waitFor();
      await page.getByRole("button", { name: "Enable encryption", exact: true }).click();
      await page.getByRole("dialog").waitFor({ state: "hidden" });
      check(await page.getByRole("checkbox", { name: "Encrypt the sync file with a passphrase", exact: true }).isChecked(), "Encryption must enable after confirmation");
      await page.getByRole("checkbox", { name: "Encrypt the sync file with a passphrase", exact: true }).click();
      check(!await page.getByRole("checkbox", { name: "Encrypt the sync file with a passphrase", exact: true }).isChecked(), "Encryption must disable");
      await page.getByRole("button", { name: "Disconnect", exact: true }).click();
      await page.getByText("Sync is off", { exact: true }).waitFor();
      await page.evaluate(() => {
        window.syncCheckCalls = [];
        window.pywebview = { api: {
          browse_directory: () => "/browser/mock/chosen-folder",
          open_in_browser: url => { window.syncCheckCalls.push(url); return { success: true }; },
          resolve_sync_choice: choice => {
            window.syncCheckCalls.push(choice);
            const status = { ...JSON.parse(localStorage.getItem("wlib-mock-sync")), state: "idle" };
            localStorage.setItem("wlib-mock-sync", JSON.stringify(status));
            return { success: true, ...status };
          },
        } };
      });
      await page.getByLabel("Sync location").selectOption("folder");
      await page.getByRole("button", { name: "Choose folder", exact: true }).click();
      await page.getByText("/browser/mock/chosen-folder", { exact: true }).waitFor();
      await page.getByRole("button", { name: "Privacy policy", exact: true }).click();
      check(await page.evaluate(() => window.syncCheckCalls.includes("https://github.com/kirin-3/wLib/blob/master/PRIVACY.md")), "Privacy policy must call the external browser with the repository policy URL");
      await page.evaluate(() => { delete window.pywebview; delete window.syncCheckCalls; });

      for (const choice of ["Use sync file", "Use this machine", "Merge once"]) {
        await setState("needs_choice");
        await page.getByRole("dialog").waitFor();
        check((await page.getByTestId("sync-choice-history").innerText()).includes("keeps the play sessions of both"), "The choice must say that play sessions of both sides are kept");
        await page.evaluate(() => {
          window.syncChoiceCall = null;
          window.pywebview = { api: { resolve_sync_choice: choice => {
            window.syncChoiceCall = choice;
            const status = { ...JSON.parse(localStorage.getItem("wlib-mock-sync")), state: "idle" };
            localStorage.setItem("wlib-mock-sync", JSON.stringify(status));
            return { success: true, ...status };
          } } };
        });
        await page.getByRole("button", { name: new RegExp("^" + choice) }).click();
        await page.getByRole("dialog").waitFor({ state: "hidden" });
        await page.getByText("Ready to sync", { exact: true }).waitFor();
        check(await page.evaluate(() => window.syncChoiceCall) === ({ "Use sync file": "use-remote", "Use this machine": "use-local", "Merge once": "merge-once" })[choice], "Choice must call the correct bridge action");
        await page.evaluate(() => { delete window.pywebview; delete window.syncChoiceCall; });
      }
      await setState("needs_passphrase");
      await page.getByRole("dialog").waitFor();
      await page.keyboard.press("Tab");
      check(await page.getByLabel("Passphrase", { exact: true }).evaluate(el => el === document.activeElement), "Dialog must accept keyboard focus");
      await page.getByLabel("Passphrase", { exact: true }).fill("wrong");
      await page.getByRole("button", { name: "Unlock and sync", exact: true }).click();
      await page.getByText("The file could not be decrypted.", { exact: true }).waitFor();
      await page.getByLabel("Passphrase", { exact: true }).fill("mock-passphrase");
      await page.getByRole("button", { name: "Unlock and sync", exact: true }).click();
      await page.getByRole("dialog").waitFor({ state: "hidden" });
      await setState("needs_choice");
      await page.getByRole("dialog").waitFor();
      await page.keyboard.press("Escape");
      await page.getByRole("dialog").waitFor({ state: "hidden" });
      await page.getByRole("button", { name: "Choose library", exact: true }).click();
      await page.getByRole("dialog").waitFor();
      await page.getByRole("button", { name: "Cancel", exact: true }).click();
      check(await page.getByRole("button", { name: "Choose library", exact: true }).evaluate(el => el === document.activeElement), "Dialog must return focus to its opener");
      await setState("error", { last_error: "Browser mock folder is unavailable." });
      await page.getByText("Browser mock folder is unavailable.", { exact: true }).waitFor();
      await setState("syncing");
      check(await page.getByRole("button", { name: "Syncing…", exact: true }).isDisabled(), "Running sync must disable actions");
      // Own covers: the question, every state, the paths that cannot be used.
      const ownCovers = page.getByRole("checkbox", { name: "Sync your own covers", exact: true });
      const coverLines = () => page.getByTestId("sync-covers").locator("> p").allInnerTexts();
      await setState("idle", { location: "gdrive" });
      check(await ownCovers.count() === 0, "The cover switch must be hidden where covers cannot sync");
      await setState("idle", { location: "dropbox" });
      check(await ownCovers.count() === 1, "The cover switch must be there for Dropbox");
      await setState("idle", { last_synced_at: "" });
      check(await ownCovers.isDisabled(), "The cover switch must wait for the first sync");
      await setState("idle");
      check(!await ownCovers.isChecked(), "Own covers must be off at first");
      await ownCovers.focus();
      await page.keyboard.press("Space");
      await page.getByRole("dialog", { name: "Sync your own covers?" }).waitFor();
      const question = await page.getByRole("dialog").innerText();
      for (const part of ["312 covers (180.0 MB) go to your sync location.", "2 of them are still paths", "the one you chose last on both", "at each computer"]) check(question.includes(part), "The question must say: " + part);
      await verifyContrast();
      await page.keyboard.press("Escape");
      await page.getByRole("dialog").waitFor({ state: "hidden" });
      check(!await ownCovers.isChecked() && await ownCovers.evaluate(el => el === document.activeElement), "Escape must leave the switch off and give the focus back");
      await ownCovers.click();
      await page.getByRole("dialog").getByRole("button", { name: "Cancel", exact: true }).click();
      check(!await ownCovers.isChecked() && !await page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-sync")).covers?.on), "Cancel must leave the switch off");
      await ownCovers.click();
      await page.getByRole("dialog").getByRole("button", { name: "Turn on", exact: true }).click();
      await page.getByRole("dialog").waitFor({ state: "hidden" });
      await page.getByText("312 of 312 covers left to upload", { exact: true }).waitFor();
      check(await ownCovers.isChecked(), "Turn on must turn the switch on");
      await page.getByText("Ready to sync", { exact: true }).waitFor();
      await ownCovers.click();
      await page.getByTestId("sync-covers").waitFor({ state: "detached" });
      check(!await ownCovers.isChecked() && await page.getByRole("dialog").count() === 0, "Turning off must ask nothing");
      const covers = { available: true, on: true, total: 312, waiting: false, checked: true, to_upload: 0, to_download: 0, not_there: 0, problem: "", problem_code: "", paths: [] };
      for (const [extra, lines] of [
        [{}, ["All covers are synced"]],
        [{ total: 0 }, ["No own covers yet"]],
        [{ checked: false }, ["Checking your covers…"]],
        [{ waiting: true, to_upload: 3 }, ["Covers wait until your library is in sync"]],
        [{ to_upload: 12, to_download: 5, not_there: 3 }, ["12 of 312 covers left to upload", "5 of 312 covers left to download", "3 covers are not in the sync location yet"]],
        [{ to_upload: 12, problem: "The disk with the sync folder is full." }, ["12 of 312 covers left to upload", "The disk with the sync folder is full."]],
      ]) {
        await setState("idle", { covers: { ...covers, ...extra } });
        await page.getByTestId("sync-covers").waitFor();
        check(JSON.stringify(await coverLines()) === JSON.stringify(lines), "Cover state: " + JSON.stringify(await coverLines()));
        check(await page.locator(".sync-error").count() === 0, "A problem with covers is no error of the sync");
      }
      await page.evaluate(theme => document.documentElement.classList.toggle("light", theme === "light"), theme);
      await verifyContrast();
      const paths = Array.from({ length: 12 }, (_, i) => ({ game_id: i + 1, title: `Cover game ${i + 1}`, path: `Z:\\covers\\a very long folder name that has to wrap somewhere\\${i}.png`, reason: i ? "File not found" : "" }));
      await setState("idle", { covers: { ...covers, paths } });
      await page.getByText("12 games have a cover path that wLib cannot use.", { exact: false }).waitFor();
      check(await page.locator(".sync-cover-paths li").count() === 12, "Every path must be listed");
      await page.setViewportSize({ width: 320, height: 900 });
      await page.getByRole("button", { name: "Expand navigation", exact: true }).waitFor();
      const pathSizes = await page.locator(".sync-panel").evaluate(el => ({ client: el.clientWidth, scroll: el.scrollWidth }));
      check(pathSizes.scroll <= pathSizes.client + 1, "The list of paths overflows at 320px");
      await verifyContrast();
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.getByRole("button", { name: "Collapse navigation", exact: true }).waitFor();
      await page.getByRole("button", { name: "Cover game 2", exact: true }).focus();
      await page.keyboard.press("Enter");
      await page.waitForURL(url => !url.toString().includes("#/sync"));
      await setState("idle");
      for (const width of [1280, 390, 320]) {
        await page.setViewportSize({ width, height: 900 });
        // The app collapses the sidebar itself in narrow windows, just after the
        // resize. Wait for that state: a click here would race it and could expand it again.
        await page.getByRole("button", { name: width < 900 ? "Expand navigation" : "Collapse navigation", exact: true }).waitFor();
        await page.evaluate(theme => document.documentElement.classList.toggle("light", theme === "light"), theme);
        const sizes = await page.locator(".sync-panel").evaluate(el => ({ client: el.clientWidth, scroll: el.scrollWidth }));
        check(sizes.scroll <= sizes.client + 1, `Sync panel overflows at ${width}px`);
        await page.getByRole("checkbox", { name: "Encrypt the sync file with a passphrase", exact: true }).click();
        await page.getByRole("dialog").waitFor();
        const dialogSizes = await page.getByRole("dialog").evaluate(el => ({ client: el.clientWidth, scroll: el.scrollWidth }));
        check(dialogSizes.scroll <= dialogSizes.client + 1, `Dialog overflows at ${width}px`);
        await page.keyboard.press("Escape");
      }
      await page.setViewportSize({ width: 1280, height: 900 });
      await page.getByRole("button", { name: "Collapse navigation", exact: true }).waitFor();
      await page.getByRole("link", { name: "Import / Export", exact: true }).click();
      await page.getByRole("button", { name: "Export", exact: true }).click();
      await page.getByPlaceholder("Choose a folder or enter /path/to/wlib-export.json").fill("/browser/mock/export.json");
      await page.getByRole("checkbox", { name: "Encrypt with passphrase", exact: true }).check();
      await verifyContrast();
      await page.getByLabel("Export passphrase", { exact: true }).fill("mock-passphrase");
      await page.getByLabel("Confirm export passphrase", { exact: true }).fill("wrong");
      await page.getByRole("button", { name: "Create Export", exact: true }).click();
      await page.getByText("Enter a passphrase and a matching confirmation.", { exact: true }).waitFor();
      await page.getByLabel("Confirm export passphrase", { exact: true }).fill("mock-passphrase");
      await page.getByRole("button", { name: "Create Export", exact: true }).click();
      await page.getByText(/^Exported 0 games/).waitFor();
      await page.getByRole("button", { name: "Import", exact: true }).click();
      await page.getByPlaceholder("/path/to/wlib-export.json", { exact: true }).fill("/browser/mock/encrypted.json");
      await page.getByRole("button", { name: "Inspect Backup", exact: true }).click();
      await page.getByLabel("Backup passphrase", { exact: true }).fill("wrong");
      await verifyContrast();
      await page.getByRole("button", { name: "Inspect Backup", exact: true }).click();
      await page.getByText("The file could not be decrypted.", { exact: true }).waitFor();
      await page.getByLabel("Backup passphrase", { exact: true }).fill("mock-passphrase");
      await page.getByRole("button", { name: "Inspect Backup", exact: true }).click();
      await page.getByRole("button", { name: "Import Selected", exact: true }).click();
      await page.getByText(/^Imported backup/).waitFor();
    }
    check(errors.length === 0, errors.join("\n"));
    return "PASS: light/dark; connect/disconnect; sync; all choices; own covers; passphrase mismatch/unlock; Escape/focus; 1280/390/320px; encrypted export/import; no page errors";
  } finally {
    page.off("pageerror", onError);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.evaluate(items => { delete window.pywebview; for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, previous);
    await page.reload();
  }
}
