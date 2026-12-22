// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/settings_runner_path_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-platform", "wlib-theme"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.setViewportSize({ width: 1200, height: 900 });
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem("wlib-mock-games", "[]");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({
        rpgmaker_linux_runner_path: "",
        rpgmaker_linux_runner_status: {
          available: false,
          path: "",
          source: "",
          configured_path: "",
          error: "RPG Maker Linux runner is not installed or configured.",
        },
      }));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-theme", "dark");
    });
    await page.goto(new URL("/#/settings", previousUrl).toString());
    await page.reload();
    await page.locator('#tools .settings-group-toggle').click();
    await page.getByLabel("RPG Maker Linux runner", { exact: true }).waitFor({ timeout: 10000 });

    // The default runner: a select that saves the same proton_path values as the old text field.
    const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").proton_path);
    const waitSaved = value => page.waitForFunction(value => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").proton_path === value, value);
    await page.locator("#wine-proton .settings-group-toggle").click();
    const select = page.locator("#settings-proton-runner"), path = page.locator("#settings-proton-path");
    const steam = "/home/user/.local/share/Steam/compatibilitytools.d/GE-Proton/proton";
    const listed = () => page.waitForFunction(() => [...document.querySelectorAll("#settings-proton-runner option")].some(option => option.text === "Automatic (System Wine)"));
    await listed();
    const options = await select.locator("option").evaluateAll(list => list.map(option => option.text));
    check(options.join("|") === "Automatic (System Wine)|System Wine|UMU-Proton|GE-Proton (latest)|GE-Proton (Steam)|wine-ge (Lutris)|Custom path…", `Runner options: ${options.join("|")}`);
    check(await select.inputValue() === "" && await path.count() === 0, "An empty runner must show Automatic without a path field");
    for (const value of ["wine", "UMU-Proton", "GE-Proton", steam, ""]) {
      await select.selectOption(value);
      await waitSaved(value);
      check(await path.count() === 0, `The path field shows for ${value}`);
    }
    // "Custom path…" alone changes nothing; a blank field gives the choice back.
    await select.selectOption("UMU-Proton"); await waitSaved("UMU-Proton");
    await select.selectOption({ label: "Custom path…" });
    await page.waitForFunction(() => document.activeElement?.id === "settings-proton-path");
    check(await saved() === "UMU-Proton", "Choosing Custom path saved something");
    await path.blur();
    await path.waitFor({ state: "detached" });
    check(await select.inputValue() === "UMU-Proton", "A blank custom path lost the choice");
    await select.selectOption({ label: "Custom path…" });
    await path.fill("/opt/other/proton"); await path.blur();
    await waitSaved("/opt/other/proton");
    // A failed save keeps the typed path, marks the field and repeats with Try again.
    await page.evaluate(() => {
      window.__fail = true;
      window.pywebview = { api: { save_settings: payload => {
        if (window.__fail) return { success: false, error: "database is locked" };
        localStorage.setItem("wlib-mock-settings", JSON.stringify({ ...JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}"), ...payload }));
        return { success: true };
      } } };
    });
    await path.fill("/opt/draft/proton"); await path.blur();
    const row = page.locator('[data-settings-row="wine-proton-static-2"]');
    await row.getByRole("alert").filter({ hasText: "Another task is using the wLib database" }).waitFor();
    check(await path.inputValue() === "/opt/draft/proton" && await path.getAttribute("aria-invalid") === "true", "A failed save lost the path or its mark");
    await page.evaluate(() => { window.__fail = false; });
    await row.getByRole("button", { name: "Try again" }).click();
    await waitSaved("/opt/draft/proton");
    await row.getByRole("alert").waitFor({ state: "detached" });
    check(await path.getAttribute("aria-invalid") === null, "aria-invalid stays after the save");
    // A stored path that wLib did not find shows as Custom after a reload. A detected one shows its name.
    await page.evaluate(() => { delete window.pywebview; });
    await page.reload(); await page.locator("#wine-proton .settings-group-toggle").click(); await listed();
    await path.waitFor();
    check(await path.inputValue() === "/opt/draft/proton" && await saved() === "/opt/draft/proton", "A stored custom path was lost");
    await path.fill(steam); await path.press("Enter"); await waitSaved(steam);
    await path.waitFor({ state: "detached" });
    check(await select.locator("option:checked").textContent() === "GE-Proton (Steam)", "A detected path does not show its name");
    // The GE-Proton download changes the choice, and the select follows.
    await page.evaluate(() => {
      const build = "/data/proton/GE-Proton10-1/proton";
      window.pywebview = { api: {
        download_proton_ge: () => { window.__built = true; localStorage.setItem("wlib-mock-settings", JSON.stringify({ ...JSON.parse(localStorage.getItem("wlib-mock-settings")), proton_path: build })); return { success: true, path: build }; },
        get_available_runners: () => ({ success: true, runners: [{ name: "System Wine", path: "wine" }, ...(window.__built ? [{ name: "GE-Proton10-1", path: build }] : [])] }),
      } };
    });
    await page.getByRole("button", { name: "Download GE-Proton and set as default" }).click();
    await page.waitForFunction(() => document.querySelector("#settings-proton-runner option:checked")?.text === "GE-Proton10-1");
    await page.getByText("GE-Proton10-1 is installed and is now the default runner.").waitFor();

    // A download that runs when the page opens also wins over a runner that the user chose meanwhile.
    await page.evaluate(() => {
      const build = "/data/proton/GE-Proton10-2/proton";
      window.__running = true;
      window.pywebview = { api: {
        get_proton_download_status: () => ({ running: window.__running, stage: "Downloading", done: 1, total: 2 }),
        get_available_runners: () => ({ success: true, runners: [{ name: "System Wine", path: "wine" }, ...(window.__running ? [] : [{ name: "GE-Proton10-2", path: build }])] }),
      } };
      location.hash = "#/";
    });
    await page.locator(".settings-page").waitFor({ state: "detached" });
    await page.evaluate(() => { location.hash = "#/settings"; });
    await page.locator("#wine-proton .settings-group-toggle").click();
    await page.locator("#settings-proton-runner").selectOption({ label: "System Wine" });
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings")).proton_path === "wine");
    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ ...JSON.parse(localStorage.getItem("wlib-mock-settings")), proton_path: "/data/proton/GE-Proton10-2/proton" }));
      window.__running = false;
    });
    await page.waitForFunction(() => document.querySelector("#settings-proton-runner option:checked")?.text === "GE-Proton10-2", null, { timeout: 5000 });

    await page.evaluate(() => { delete window.pywebview; });
    await page.locator("#tools .settings-group-toggle").click();
    await page.evaluate(() => {
      window.pywebview = {
        api: {
          check_path: (path, kind) => {
            const value = String(path || "").trim();
            if (value === "rpgmaker-linux") {
              return kind === "runner"
                ? { ok: true, reason: "" }
                : { ok: false, reason: "File not found" };
            }
            return { ok: false, reason: kind === "runner" ? "Command not found on PATH" : "File not found" };
          },
        },
      };
    });

    const runner = page.getByLabel("RPG Maker Linux runner", { exact: true });
    const status = () => page.evaluate(() => {
      const input = document.querySelector('#settings-rpgm-path');
      return input?.closest(".ui-card-row")?.querySelector(".path-status")?.textContent?.trim() || "";
    });

    // A command name on PATH is valid for this runner, like the Proton runner field.
    await runner.fill("rpgmaker-linux");
    await page.waitForFunction(() => {
      const input = document.querySelector('#settings-rpgm-path');
      return input?.closest(".ui-card-row")?.querySelector(".path-status")?.textContent.includes("Found");
    }, null, { timeout: 3000 });
    check((await status()) === "Found", "A runner command name found on PATH must show Found");

    // A missing runner still reports the reason for a runner field.
    await runner.fill("definitely-missing-runner");
    await page.waitForFunction(() => {
      const input = document.querySelector('#settings-rpgm-path');
      return input?.closest(".ui-card-row")?.querySelector(".path-status")?.textContent.includes("Command not found on PATH");
    }, null, { timeout: 3000 });

    await page.evaluate(() => { delete window.pywebview; });
    await runner.fill("rpgmaker-linux");
    await runner.blur();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").rpgmaker_linux_runner_path === "rpgmaker-linux");
    return "PASS: the RPG Maker runner path accepts a command name and saves on blur";
  } finally {
    await page.evaluate(previous => {
      delete window.pywebview;
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    if (previousViewport) await page.setViewportSize(previousViewport);
    await page.goto(previousUrl);
    await page.reload();
  }
}
