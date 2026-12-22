// SPDX-License-Identifier: GPL-3.0-or-later
// Catalog match review UI check: the library bar, unselected rows, evidence,
// Not this game, Keep local only, Link selected with Undo, Later, and the
// Game Detail choices (local only switch, rejection reset, Find sources), in
// dark and light themes, at 150% scale and in TV mode, by keyboard.
// Run against the Vite mock app with:
//   playwright-cli run-code --filename tests/match_review_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = [
    "wlib-mock-games",
    "wlib-mock-settings",
    "wlib-mock-match-review",
    "wlib-theme",
    "wlib-tv-mode",
    "wlib-interface-scale",
    "wlib-library-view-state",
  ];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);
  const games = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games") || "[]"));
  const game = async id => (await games()).find(item => item.id === id);

  const seed = async ({ theme = "dark", tv = false, scale = "100" } = {}) => {
    await page.evaluate(({ t, tvMode, s }) => {
      localStorage.setItem("wlib-theme", t);
      if (tvMode) localStorage.setItem("wlib-tv-mode", "on");
      else localStorage.removeItem("wlib-tv-mode");
      localStorage.setItem("wlib-interface-scale", s);
      localStorage.removeItem("wlib-mock-match-review");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ catalog_enabled: true, lc_enabled: true }));
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "CelSector", exe_path: "/games/CelSector-0.9/CelSector.exe" },
        { id: 2, title: "Eternum", exe_path: "/games/Eternum/Eternum.exe" },
        { id: 3, title: "Summertime Saga", exe_path: "/games/sts/game.exe", f95_url: "https://f95zone.to/threads/2777/" },
        { id: 4, title: "My Own Game", exe_path: "/games/own/game.exe" },
      ]));
      localStorage.removeItem("wlib-library-view-state");
    }, { t: theme, tvMode: tv, s: scale });
    await page.goto(new URL("/#/", url).toString());
    await page.reload();
  };

  const openReview = async () => {
    const bar = page.getByTestId("match-review-bar");
    await bar.waitFor();
    await bar.getByTestId("match-review-open").click();
    const dialog = page.getByRole("dialog", { name: "Suggested matches" });
    await dialog.waitFor();
    return dialog;
  };

  try {
    for (const options of [{ theme: "dark" }, { theme: "light" }, { theme: "dark", scale: "150" }, { theme: "light", tv: true }]) {
      await seed(options);
      const bar = page.getByTestId("match-review-bar");
      await bar.waitFor({ timeout: 10000 }).catch(() => { throw Error(`No review bar (${JSON.stringify(options)})`); });
      const barText = (await bar.textContent()).replace(/\s+/g, " ");
      check(barText.includes("2 suggested matches"), `Bar must count 2 games (${JSON.stringify(options)}): ${barText}`);
      const dialog = await openReview();
      const rows = dialog.locator("[data-review-game-id]");
      check(await rows.count() === 2, "Only the two unlinked games with a match are offered");
      // Every row starts unselected.
      const noneChecked = await dialog.getByRole("radio", { name: "None of these" }).evaluateAll(els => els.every(el => el.checked));
      check(noneChecked, "Every row must start at None of these");
      check(await dialog.locator("[data-review-evidence]").first().isVisible(), "Evidence must show");
      const box = await dialog.boundingBox();
      const viewport = page.viewportSize();
      check(box && box.width <= viewport.width && box.height <= viewport.height, "The dialog must fit the window");
      const colors = await dialog.locator("[data-review-reject]").first().evaluate(el => {
        const style = getComputedStyle(el);
        return { color: style.color, bg: style.backgroundColor };
      });
      check(colors.color !== colors.bg, `Reject button must be readable: ${JSON.stringify(colors)}`);
      await page.screenshot({ path: `/tmp/match-review-${options.theme}-${options.scale || "100"}${options.tv ? "-tv" : ""}.png` });
      // Later keeps everything.
      await dialog.getByRole("button", { name: "Later", exact: true }).click();
      await dialog.waitFor({ state: "hidden" });
      check((await game(1)).f95_url === undefined || (await game(1)).f95_url === "", "Later must save nothing");
    }

    // A deferred review is still reachable from Add game. Only the current
    // page renders, and changing pages preserves the selected identities.
    await seed();
    await page.evaluate(() => {
      localStorage.setItem("wlib-mock-games", JSON.stringify(Array.from({ length: 51 }, (_, i) => ({
        id: i + 1, title: "CelSector", exe_path: `/games/${i}/CelSector/play.exe`,
      }))));
    });
    await page.reload();
    await page.getByTestId("match-review-later").click();
    await page.getByTestId("match-review-bar").waitFor({state: "hidden"});
    await page.getByRole("button", {name: "More ways to add"}).click();
    await page.getByRole("menuitem", {name: "Suggested matches"}).click();
    const paged = page.getByRole("dialog", {name: "Suggested matches"});
    await paged.waitFor();
    check(await paged.locator("[data-review-game-id]").count() === 50, "Render 50 rows on page one");
    const first = paged.locator("[data-review-game-id='1'] [data-review-candidate='g:celsector'] input");
    await first.check();
    await paged.getByRole("button", {name: "Next", exact: true}).click();
    check(await paged.locator("[data-review-game-id]").count() === 1, "Only the last row on page two");
    await paged.getByRole("button", {name: "Previous", exact: true}).click();
    check(await first.isChecked(), "Page one must keep its selection");
    await paged.getByRole("button", {name: "Later", exact: true}).click();

    // Keyboard: Not this game on Eternum, then Keep local only on My Own Game is not offered.
    await seed();
    let dialog = await openReview();
    const eternum = dialog.locator("[data-review-game-id='2']");
    const reject = eternum.locator("[data-review-reject]").first();
    await reject.focus();
    await page.keyboard.press("Enter");
    await eternum.waitFor({ state: "detached" });
    check((await game(2)).match_rejections.includes("f95:94189"), "Rejection must store the group IDs");
    check(await dialog.locator("[data-review-game-id]").count() === 1, "The rejected row must leave the review");

    // Pick CelSector by keyboard and link it.
    const cel = dialog.locator("[data-review-game-id='1']");
    await cel.locator("[data-review-candidate='g:celsector'] input[type=radio]").focus();
    await page.keyboard.press("Space");
    await dialog.getByRole("button", { name: "Link selected", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    const linked = await game(1);
    check(String(linked.f95_url || "").includes("184321"), "Approval must save the selected F95 thread");
    check(!linked.lc_url, "Approval must save only the selected identity");
    const toast = page.getByRole("status").filter({ hasText: "Linked 1 game" }).or(page.getByRole("alert").filter({ hasText: "Linked 1 game" }));
    await toast.first().waitFor();
    await toast.first().getByRole("button", { name: "Undo" }).click();
    await page.waitForFunction(() => {
      const list = JSON.parse(localStorage.getItem("wlib-mock-games") || "[]");
      return !list.find(item => item.id === 1)?.f95_url;
    });

    // Keep local only from the review, then reverse it in Game Detail.
    dialog = await openReview();
    await dialog.locator("[data-review-game-id='1'] [data-review-exclude]").click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games") || "[]").find(item => item.id === 1)?.match_excluded === true);
    if (await dialog.isVisible()) await dialog.getByRole("button", { name: "Later", exact: true }).click();

    await page.getByRole("row", { name: "CelSector", exact: true }).press("Enter");
    const detail = page.getByRole("dialog");
    check(await detail.getByTestId("source-needed").count() === 0 && (await detail.getByTestId("sources-line").innerText()) === "Local only", "A game kept local gets no notice");
    await detail.getByTestId("sources-manage-toggle").click();
    const choices = detail.getByTestId("catalog-match-choices");
    await choices.waitFor();
    const toggle = choices.getByTestId("match-excluded-toggle");
    check(await toggle.isChecked(), "Detail must show Keep local only on");
    check(await detail.getByTestId("migrate-source-btn").innerText() === "Find sources…", "An unlinked game offers Find sources");
    await toggle.focus();
    await page.keyboard.press("Space");
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games") || "[]").find(item => item.id === 1)?.match_excluded === false);
    // Without a source the notice stays in view while Sources is closed.
    await page.keyboard.press("Escape");
    await choices.waitFor({ state: "detached" });
    check(await detail.getByTestId("source-needed").getByTestId("migrate-source-btn").isVisible(), "A game without a source offers Find sources in a notice");
    await page.keyboard.press("Escape");

    await page.getByRole("row", { name: "Eternum", exact: true }).press("Enter");
    await page.getByRole("dialog").getByTestId("sources-manage-toggle").click();
    const rejections = page.getByRole("dialog").getByTestId("match-rejections");
    await rejections.waitFor();
    await rejections.locator("summary").click();
    await rejections.getByText("F95 94189", {exact: true}).waitFor();
    await rejections.getByTestId("match-rejections-reset").click();
    await page.waitForFunction(() => (JSON.parse(localStorage.getItem("wlib-mock-games") || "[]").find(item => item.id === 2)?.match_rejections || []).length === 0);
    await rejections.waitFor({ state: "detached" });
    await page.getByRole("dialog").getByTestId("sources-manage-toggle").focus();
    await page.keyboard.press("Escape");

    // Unavailable catalog: no bar.
    await page.evaluate(() => localStorage.setItem("wlib-mock-match-review", "unavailable"));
    await page.reload();
    await page.getByRole("row", { name: "CelSector", exact: true }).waitFor();
    check(await page.getByTestId("match-review-bar").count() === 0, "No bar while the catalog is unavailable");
    return "match review UI check passed";
  } finally {
    await page.evaluate(({ ks, values }) => {
      ks.forEach((k, i) => (values[i] === null ? localStorage.removeItem(k) : localStorage.setItem(k, values[i])));
    }, { ks: keys, values: old });
  }
}
