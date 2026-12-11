// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/game_detail_state_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-mock-platform",
    "wlib-mock-launch-targets",
    "wlib-mock-attachments",
    "wlib-mock-play-sessions",
    "wlib-theme",
  ];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.setViewportSize({ width: 1200, height: 800 });
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Aurora", developer: "Dev", exe_path: "/games/aurora/game.exe", f95_url: "https://f95zone.to/threads/1/", version: "1.0", engine: "Unity", tags: "A", progress: "" },
        { id: 2, title: "Vista", exe_path: "/games/vista/game.exe", version: "1.0", engine: "Ren'Py" },
      ]));
      const settings = JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}");
      settings.collections = ["Race Collection"];
      settings.custom_play_statuses = [];
      localStorage.setItem("wlib-mock-settings", JSON.stringify(settings));
      localStorage.setItem("wlib-theme", "dark");
    });
    const url = new URL(previousUrl); url.hash = "/";
    await page.goto(url.toString());
    await page.reload();

    const card = () => page.getByRole("row", { name: /^Aurora(?: .*)?$/ });
    const openAurora = async () => {
      const locator = card();
      await locator.waitFor({ timeout: 5000 }).catch(async () => {
        const state = await page.evaluate(() => ({ url: location.href, text: document.body.innerText.slice(-400) }));
        throw new Error("Aurora card did not appear: " + JSON.stringify(state));
      });
      await locator.press("Enter");
      const dialog = page.getByRole("dialog");
      await dialog.getByRole("heading", { name: /^Aurora/ }).waitFor();
      return dialog;
    };

    const storedTitle = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games")).find(game => game.id === 1).title);

    // 1. A field edited again while its save runs saves both edits in order,
    // and the dialog stays open.
    let dialog = await openAurora();
    const tab = name => dialog.getByRole("tab", { name, exact: true });
    const title = () => dialog.getByLabel("Title", { exact: true });
    check(await dialog.getByRole("button", { name: "Save changes", exact: true }).count() === 0, "The dialog must have no Save changes button");
    await tab("Info").click();
    await page.evaluate(() => {
      window.pywebview = {
        api: {
          update_game: (id, fields) => new Promise(resolve => {
            setTimeout(() => {
              const games = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
              const game = games.find(entry => entry.id === Number(id));
              if (game) Object.assign(game, fields);
              localStorage.setItem("wlib-mock-games", JSON.stringify(games));
              resolve({ success: true, mock: true });
            }, 900);
          }),
        },
      };
    });
    await title().fill("Aurora first edit");
    await title().press("Tab");
    await dialog.getByText("Saving…", { exact: true }).waitFor();
    await title().fill("Aurora second edit");
    await title().press("Enter");
    await page.waitForFunction(() => {
      const stored = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
      return stored.find(game => game.id === 1)?.title === "Aurora first edit";
    });
    await page.waitForFunction(() => {
      const stored = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
      return stored.find(game => game.id === 1)?.title === "Aurora second edit";
    }, null, { timeout: 5000 }).catch(() => { throw new Error("The edit made during a save must be saved after it"); });
    check(await dialog.isVisible(), "A field save must not close the dialog");
    check(await title().inputValue() === "Aurora second edit", "The newer title must stay in the form");
    await page.evaluate(() => { delete window.pywebview; });
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });

    // 2. Leaving for Settings saves the fields first. Only a field that is not
    // valid stops it, and the question names that field.
    dialog = await openAurora();
    await tab("Info").click();
    await title().fill("");
    await tab("Compatibility").click();
    await dialog.getByRole("button", { name: "Set up", exact: true }).waitFor();
    await dialog.getByRole("button", { name: "Set up", exact: true }).click();
    const confirmation = page.getByRole("dialog", { name: "Close without saving?", exact: true });
    await confirmation.getByText("Title is not valid. Close without saving it?", { exact: true }).waitFor();
    await confirmation.getByRole("button", { name: "Keep editing", exact: true }).click();
    check(await dialog.isVisible(), "Keep editing must keep the game dialog open");
    check(!page.url().includes("/settings"), "Keep editing must not navigate away");
    await tab("Info").click();
    await title().fill("Aurora saved on leave");
    await tab("Compatibility").click();
    await dialog.getByRole("button", { name: "Set up", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    await page.getByRole("heading", { name: "Sandbox", exact: true }).waitFor();
    check(page.url().includes("/settings#sandbox"), "Set up must navigate to Sandbox settings");
    check(await storedTitle() === "Aurora saved on leave", "Leaving must save the edited title");
    await page.goto(new URL("/#/", previousUrl).toString());

    // 3. A failed collection change shows next to the chips, goes back, and can be tried again.
    await page.evaluate(() => {
      window.pywebview = {
        api: {
          set_game_collections: () => ({ success: false, mock: true, error: "Simulated collection failure" }),
        },
      };
    });
    dialog = await openAurora();
    await dialog.getByRole("button", { name: "+ Collection", exact: true }).click();
    const chip = dialog.getByRole("menuitemcheckbox", { name: /Race Collection$/ });
    await chip.waitFor();
    await chip.click();
    await dialog.getByText("Not saved. Simulated collection failure.", { exact: true }).waitFor();
    check(await dialog.isVisible(), "A failed collection save must keep the dialog open");
    check(await chip.getAttribute("aria-checked") === "false", "A failed collection change must go back");
    await page.evaluate(() => { delete window.pywebview; });
    await chip.click();
    await page.waitForFunction(() => {
      const game = JSON.parse(localStorage.getItem("wlib-mock-games")).find(entry => entry.id === 1);
      return (game.collections || []).includes("Race Collection");
    }, null, { timeout: 5000 }).catch(() => { throw new Error("Trying again must save the collection membership"); });
    check(await dialog.isVisible(), "A collection save must keep the dialog open");
    await page.keyboard.press("Escape");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });

    return "PASS: edits made during a save are saved after it, leaving saves fields and names an invalid one, and failed collection changes go back and can be tried again";
  } finally {
    await page.evaluate(previous => {
      delete window.pywebview;
      if (window.__originalConfirm) window.confirm = window.__originalConfirm;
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
