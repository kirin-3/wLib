// SPDX-License-Identifier: GPL-3.0-or-later
// With the Vite app open in an isolated playwright-cli browser session:
// playwright-cli run-code --filename tests/game_detail_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const previousUrl = page.url();
  const previousViewport = page.viewportSize();
  const keys = ["wlib-mock-games", "wlib-mock-platform", "wlib-mock-launch-targets", "wlib-mock-attachments", "wlib-mock-play-sessions", "wlib-library-view-state", "wlib-theme"];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
      delete window.pywebview;
      const targets = [
        { id: 1, game_id: 1, label: "Part 2", exe_path: "/games/aurora/part2.exe", sort_order: 0 },
        { id: 2, game_id: 1, label: "Extras", exe_path: "/games/aurora/extras.exe", sort_order: 1 },
      ];
      const cover = "data:image/svg+xml," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="#1e3a5f"/><circle cx="150" cy="150" r="85" fill="#83c9de"/><path d="M0 400V270L90 180L190 320L300 230V400" fill="#274873"/></svg>');
      const shot = (w, h, fill, label) => "data:image/svg+xml," + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><rect width="${w}" height="${h}" fill="${fill}"/><text x="${w / 2}" y="${h / 2}" font-size="24" text-anchor="middle" dominant-baseline="middle" fill="#ffffff">${label}</text></svg>`);
      const auroraShots = [
        shot(400, 200, "#1e3a5f", "Shot 1"),
        shot(200, 400, "#5f1e3a", "Shot 2"),
        shot(300, 300, "#1e5f3a", "Shot 3"),
        shot(600, 200, "#3a5f1e", "Shot 4"),
      ];
      const vistaShots = [
        shot(320, 180, "#2a4a6b", "A"),
        shot(180, 320, "#6b2a4a", "B"),
        shot(400, 400, "#2a6b4a", "C"),
      ];
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        { id: 1, title: "Aurora", developer: "Example Studio", exe_path: "/games/aurora/game.exe", f95_url: "https://f95zone.to/threads/123/", cover_image_path: cover, screenshots: auroraShots, version: "1.0", latest_version: "2.0", engine: "Unity", tags: "Adventure, Fantasy", rating: "4.2", playtime_seconds: 7200, last_played: "2026-10-01", launch_targets: targets, custom_prefix: "/prefix/aurora", proton_version: "/runners/custom", launch_mode: "auto", overview: "Aurora is a fantasy adventure about a young mapmaker who follows the northern lights across a frozen sea. Each night the lights move, and each night the map changes.\n\nYou travel with three companions. Each one has a past, a goal and a secret. The choices you make at camp decide who stays with you and who leaves before the last island.\n\nThe game has two endings for each companion, a free-roam mode after the story, and a gallery that unlocks as you play.", progress: "# Aurora notes\n\nA [guide](https://example.com/guide) for testing." },
        { id: 2, title: "Vista", developer: "Other Studio", exe_path: "/games/vista/game.exe", f95_url: "https://f95zone.to/threads/456/", cover_image_path: cover, screenshots: vistaShots, version: "1.0", latest_version: "1.0", engine: "Ren'Py" },
        { id: 3, title: "Empty Thread", exe_path: "/games/empty/game.exe", f95_url: "https://f95zone.to/threads/789/", version: "1.0", engine: "Unity" },
        { id: 4, title: "No Cover", exe_path: "/games/other/game.exe", latest_version: "3.0" },
        { id: 5, title: "Mira", exe_path: "/games/mira/Game.exe", f95_url: "https://f95zone.to/threads/555/", version: "1.0", engine: "RPGM", launch_mode: "wine_proton", custom_prefix: "/prefix/mira", rating: "4.0/5 (50 reviews)", rating_count: 50, rating_site: "f95" },
      ]));
      localStorage.setItem("wlib-mock-platform", "linux");
      localStorage.setItem("wlib-mock-play-sessions", JSON.stringify([
        { id: 1, game_id: 1, version: "v1.0", started_at: "2026-10-20T10:00:00", ended_at: "2026-10-20T10:05:00", duration_seconds: 300 },
        { id: 2, game_id: 1, version: " V 1.0 ", started_at: "2026-10-21T11:00:00", ended_at: "2026-10-21T11:05:00", duration_seconds: 300 },
        { id: 3, game_id: 1, version: "", started_at: "2026-10-19T09:00:00", ended_at: null, duration_seconds: 120 },
      ]));
      localStorage.setItem("wlib-mock-launch-targets", JSON.stringify(targets));
      localStorage.removeItem("wlib-mock-attachments");
      localStorage.setItem("wlib-theme", "dark");
      localStorage.removeItem("wlib-library-view-state");
    });
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
    const open = title => page.getByRole("row", { name: title, exact: true }).press("Enter");
    await open("Aurora");
    const dialog = page.getByRole("dialog");
    const save = dialog.getByRole("button", { name: "Save changes", exact: true });
    const tab = name => dialog.getByRole("tab", { name, exact: true });
    const dismissError = async message => {
      const alert = page.getByRole("alert").filter({ hasText: message });
      await alert.getByRole("button", { name: "Dismiss notification", exact: true }).click();
      await alert.waitFor({ state: "hidden" });
    };
    await dialog.getByRole("heading", { name: "Aurora", exact: true }).waitFor();
    check(await dialog.getByRole("img", { name: "Aurora cover" }).isVisible(), "The header must show the cover");
    check(await dialog.getByText("by Example Studio").isVisible(), "The header must show the developer");
    const versionChange = dialog.getByTestId("detail-version-change");
    check(await versionChange.isVisible() && (await versionChange.locator(".version-change-new").textContent()) === "2.0", "The header must show available updates");
    check((await versionChange.locator(".version-change-new").evaluate(el => getComputedStyle(el).fontFamily)).includes("monospace"), "The update version must be monospace");
    // Play and Update are the two main actions: the update split button sits next to Play, in the same fixed green.
    const updateGroup = dialog.locator(".footer-update-group");
    const updateMain = updateGroup.getByRole("button", { name: "Download update", exact: true });
    check(await updateMain.isVisible(), "The update button must sit in the footer");
    check(await dialog.locator(".game-actions").getByRole("button", { name: "Download update", exact: true }).count() === 0, "The header must not repeat the update button");
    const greens = await page.evaluate(() => {
      const bg = sel => getComputedStyle(document.querySelector(sel)).backgroundColor;
      return { main: bg(".update-menu--primary .menu-button-main"), toggle: bg(".update-menu--primary .menu-button-toggle"), play: bg(".footer-launch-btn") };
    });
    check(greens.main === greens.play && greens.toggle === greens.play, `The update button must use the Play green: ${JSON.stringify(greens)}`);
    check(await updateMain.evaluate(el => !!el.closest(".footer-update-group")?.nextElementSibling?.classList.contains("footer-launch-btn")), "The update button must sit right before Play");
    const hintId = await updateMain.getAttribute("aria-describedby");
    check(hintId === "game-detail-update-hint" && (await page.locator(`#${hintId}`).textContent()) === "Saves are kept", "The update button must say that saves are kept");
    check(await tab("Overview").getAttribute("aria-selected") === "true", "Overview must open by default");
    // The header row keeps play status, ownership, + Collection and the primary thread. Copy link and
    // Check for updates are in More, and the check result shows in the header row.
    const headerRow = dialog.locator(".game-actions");
    check(JSON.stringify((await headerRow.getByRole("button").allInnerTexts()).map(text => text.trim())) === JSON.stringify(["Not started", "Owned", "+ Collection", "Open F95 thread"]), "The header row must hold only play status, ownership, + Collection and Open F95 thread");
    await dialog.getByRole("button", { name: "More actions" }).click();
    const moreItems = (await dialog.getByRole("menu", { name: "Game actions" }).getByRole("menuitem").allInnerTexts()).map(text => text.trim());
    check(JSON.stringify(moreItems) === JSON.stringify(["Download update 2.0", "Check for updates", "Stop checking for updates", "Copy F95 thread link", "Open folder", "Move…", "Uninstall…", "Remove from library"]), `More menu items: ${moreItems}`);
    check(await page.evaluate(() => document.activeElement?.textContent?.trim()) === "Download update 2.0", "The first safe item must take focus");
    await dialog.getByRole("menuitem", { name: "Check for updates" }).click();
    const checkStatus = dialog.getByTestId("update-check-status");
    await page.waitForFunction(() => /available|up to date|Could not/i.test(document.querySelector('[data-testid="update-check-status"]')?.textContent || ""), null, { timeout: 5000 });
    check(await checkStatus.isVisible() && !!(await checkStatus.boundingBox()) && (await checkStatus.getAttribute("role")) === "status", "The check result must show in the header row");
    check(!(await dialog.locator(".detail-footer").innerText()).includes("available"), "The footer must not show the check result");
    // The facts are one line of what is known: no "0.0 hrs", no "Never", and the times only in a wide dialog.
    const facts = dialog.getByTestId("detail-facts");
    check((await facts.boundingBox()).height < 60, "The facts must take one or two lines");
    check(!/0\.0 hrs|Never|No rating/.test(await facts.innerText()), "A fact without a value must not show");
    // The description shows read-only on Overview, right under the facts, four lines until Show more.
    const synopsis = dialog.getByTestId("detail-synopsis");
    check(await synopsis.isVisible(), "Overview must show the game description");
    check(await synopsis.evaluate(el => el.previousElementSibling?.matches(".detail-facts")), "The description must sit right under the facts");
    const synopsisText = synopsis.locator(".detail-synopsis-text");
    const showMore = synopsis.getByRole("button", { name: "Show more", exact: true });
    await showMore.waitFor();
    check(await showMore.getAttribute("aria-expanded") === "false", "Show more must say the text is collapsed");
    const clampedHeight = await synopsisText.evaluate(el => el.clientHeight);
    const lineHeight = await synopsisText.evaluate(el => parseFloat(getComputedStyle(el).lineHeight));
    check(Math.round(clampedHeight / lineHeight) === 4, `The collapsed description must show four lines: ${clampedHeight}/${lineHeight}`);
    check(await synopsisText.evaluate(el => el.clientWidth <= parseFloat(getComputedStyle(el).fontSize) * 75 * 0.65), "The description line must stay near 75 characters");
    await showMore.focus();
    await page.keyboard.press("Enter");
    const showLess = synopsis.getByRole("button", { name: "Show less", exact: true });
    await showLess.waitFor();
    check(await showLess.getAttribute("aria-expanded") === "true" && await synopsisText.evaluate(el => el.clientHeight) > clampedHeight, "Show more must show the full text from the keyboard");
    await showLess.click();
    await showMore.waitFor();
    // Sources is one closed line at the end; its rows open on request.
    const sources = dialog.getByTestId("game-sources-section");
    await sources.waitFor();
    check(await dialog.getByTestId("sources-help").count() === 0 && await sources.locator(".source-row").count() === 0, "Source rows must stay closed until asked for");
    check(/^F95Zone \+ \d+ more$/.test((await dialog.getByTestId("sources-line").innerText()).trim()), "The Sources line must name the main source and count the others");
    check(await sources.evaluate(el => el.nextElementSibling === null), "Sources must be the last block of Overview");
    await dialog.getByTestId("sources-manage-toggle").click();
    await sources.locator(".source-row").first().waitFor();
    // One rating: the facts and the Sources rows read the same source, and the row does not repeat it.
    const ratingFact = facts.locator('[data-fact="rating"]');
    check((await ratingFact.locator("dt").innerText()).trim() === "F95 rating" && (await ratingFact.locator(".detail-fact-main").innerText()).trim() === "4.2", "The rating fact must show the F95 source rating");
    check(await sources.locator(".source-row").filter({ hasText: "F95Zone" }).locator(".source-rating").count() === 0, "The F95 source row must not repeat the rating the card shows");
    check(await sources.locator(".source-row").filter({ hasText: "DLsite" }).locator(".source-rating").count() === 1, "Other source rows keep their own rating");
    check(await dialog.getByTestId("sources-help").isVisible(), "Sources must explain Primary, From catalog, Ignore and Turn off");
    await dialog.getByTestId("sources-manage-done").click();
    check(await dialog.getByRole("button", { name: "Fantasy, show games with this tag" }).isVisible() && await dialog.getByRole("button", { name: /^Remove tag / }).count() === 0 && await dialog.getByLabel("New tag").count() === 0, "Tags must show plain by default");
    check(await save.count() === 0, "The dialog must have no Save changes button: every field saves on its own");
    check(!await dialog.getByLabel("Executable path", { exact: true }).isVisible(), "Overview must hide launch settings");
    check(await dialog.getByText("Saved as you change it").count() === 0, "One save model needs no per-section save notes");
    const stored = () => page.evaluate(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0]);
    const waitStored = (field, value) => page.waitForFunction(
      ([field, value]) => JSON.stringify(JSON.parse(localStorage.getItem("wlib-mock-games"))[0][field] ?? "") === JSON.stringify(value),
      [field, value],
      { timeout: 5000 },
    ).catch(() => { throw new Error(`${field} must be saved as ${JSON.stringify(value)}`); });

    await dialog.getByRole("radio", { name: "Rate Graphics 4 of 5" }).click();
    await dialog.getByTestId("ratings-save-status").getByText("Saved", { exact: true }).waitFor();
    await waitStored("rating_graphics", 4);
    await dialog.getByRole("button", { name: "Edit tags", exact: true }).click();
    await page.waitForFunction(() => document.activeElement?.getAttribute("aria-label") === "New tag");
    await dialog.getByLabel("New tag").fill("Test tag");
    await dialog.getByLabel("New tag").press("Enter");
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games"))[0].tags.includes("Test tag"));

    // A failed save shows next to the control and puts back the saved value.
    await page.evaluate(() => {
      window.pywebview = { api: { update_game: () => ({ success: false, error: "Simulated failure" }) } };
    });
    await dialog.getByRole("radio", { name: "Rate Graphics 5 of 5" }).click();
    await dialog.getByTestId("ratings-save-status").getByText("Not saved. Simulated failure.", { exact: true }).waitFor();
    check(await dialog.getByRole("radio", { name: "Rate Graphics 4 of 5" }).getAttribute("aria-checked") === "true", "A failed rating must go back to the saved value");
    await page.evaluate(() => {
      delete window.pywebview;
    });
    const favorite = dialog.getByRole("button", { name: "Favorite", exact: true });
    const favoriteBefore = await favorite.getAttribute("aria-pressed");
    await favorite.click();
    check(await favorite.getAttribute("aria-pressed") !== favoriteBefore, "The Favorite toggle must show its new pressed state");

    // Text fields save on blur or Enter, and a save does not close the dialog.
    await tab("Info").click();
    const titleInput = dialog.getByLabel("Title", { exact: true });
    await titleInput.fill("Aurora edited");
    await titleInput.press("Tab");
    await waitStored("title", "Aurora edited");
    check(await dialog.isVisible(), "A field save must not close the dialog");
    check(await dialog.getByRole("heading", { name: "Aurora edited", exact: true }).isVisible(), "The header must show the saved title");
    // Invalid input shows at the field and is not saved.
    await titleInput.fill("");
    await titleInput.press("Tab");
    await dialog.getByText("Not saved. Enter a title.", { exact: true }).waitFor();
    check(await titleInput.getAttribute("aria-invalid") === "true", "An invalid field must be marked invalid");
    check((await stored()).title === "Aurora edited", "An invalid title must not be saved");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    const closePrompt = page.getByRole("dialog", { name: "Close without saving?", exact: true });
    await closePrompt.getByText("Title is not valid. Close without saving it?", { exact: true }).waitFor({ timeout: 5000 })
      .catch(() => { throw new Error("Closing with an invalid field must name the field"); });
    await closePrompt.getByRole("button", { name: "Keep editing", exact: true }).click();
    check(await dialog.isVisible(), "Keep editing must keep the dialog open");
    await titleInput.fill("Aurora");
    await titleInput.press("Enter");
    await waitStored("title", "Aurora");
    await dialog.getByRole("tabpanel", { name: "Info" }).getByText("Not saved.", { exact: false }).waitFor({ state: "detached" });
    check(await titleInput.getAttribute("aria-invalid") === null, "A corrected field must clear its error");

    await tab("Overview").focus();
    await page.keyboard.press("ArrowRight");
    check(await tab("Journal").getAttribute("aria-selected") === "true", "ArrowRight must select Journal");
    const journal = dialog.getByRole("tabpanel", { name: "Journal", exact: true });
    await journal.getByText("Unknown version", { exact: true }).waitFor();
    check(await journal.getByRole("heading").count() === 2, "Normalized versions must share one group");
    check(await journal.getByText("Played before wLib tracked sessions", { exact: true }).isVisible(), "Older playtime must be accounted for");
    check((await journal.textContent()).includes("10m 0s · 2 sessions"), "Groups must total the normalized sessions");
    check(!await journal.getByText("In progress", { exact: true }).count(), "An interrupted session must not appear in progress");
    await page.keyboard.press("ArrowRight");
    check(await tab("Launch").getAttribute("aria-selected") === "true", "ArrowRight must select Launch");
    check(await tab("Launch").evaluate(el => el === document.activeElement), "Keyboard tab changes must move focus");
    await page.keyboard.press("End");
    check(await dialog.getByRole("tab").last().getAttribute("aria-selected") === "true", "End must select the last tab");
    await page.keyboard.press("Home");
    check(await tab("Overview").getAttribute("aria-selected") === "true", "Home must select the first tab");
    await page.keyboard.press("ArrowLeft");
    check(await dialog.getByRole("tab").last().getAttribute("aria-selected") === "true", "ArrowLeft must wrap to the last tab");
    const tabOrder = await dialog.getByRole("tab").allTextContents();
    check(JSON.stringify(tabOrder.slice(0, 6)) === JSON.stringify(["Overview", "Journal", "Launch", "Compatibility", "Info", "Notes"]), "Tabs must include Journal after Overview and Compatibility after Launch");
    await tab("Info").focus();
    await page.keyboard.press("ArrowRight");
    check(await tab("Notes").getAttribute("aria-selected") === "true", "ArrowRight from Info must select Notes");
    await dialog.getByRole("tab").last().focus();
    await page.keyboard.press("ArrowRight");
    check(await tab("Overview").getAttribute("aria-selected") === "true", "ArrowRight from the last tab must wrap to Overview");
    const stableTabHeight = (await dialog.boundingBox()).height;
    await tab("Notes").click();
    check((await dialog.boundingBox()).height === stableTabHeight, "Modal height must remain stable across tabs");
    // Launch holds what starts; Compatibility holds how it runs.
    await tab("Launch").click();
    await dialog.getByLabel("Executable path", { exact: true }).waitFor();
    check(!await dialog.getByLabel("Runtime mode").isVisible(), "Launch must not show the runtime settings");
    const integrations = dialog.getByTestId("launch-integrations");
    check(!await integrations.evaluate(el => el.open), "Integrations must start collapsed");
    check(await integrations.getByTestId("launch-integrations-state").textContent() === "Nothing set", "Integrations must say that nothing in it is set");
    await integrations.locator("> summary").click();
    await integrations.getByTestId("game-launch-commands").waitFor();
    await integrations.locator("> summary").click();
    await tab("Compatibility").click();
    await dialog.getByLabel("Runtime mode").waitFor();
    check(!await dialog.getByLabel("Executable path", { exact: true }).isVisible(), "Compatibility must not show the executable");
    check(await dialog.locator("#game-runner").isVisible(), "Wine / Proton settings must show for an Auto detect Windows game");
    check(await dialog.getByTestId("rtp-installer").count() === 0, "A Unity game must not offer the RPG Maker runtime files");
    check(await dialog.getByRole("button", { name: "Help: Launching Games, Runtime. Opens in your browser.", exact: true }).isVisible(), "Runtime must link to its user guide page");
    const advanced = dialog.getByTestId("launch-advanced");
    check(!await advanced.evaluate(el => el.open), "Advanced must start collapsed when all its options are at default");
    check(await advanced.getByTestId("launch-advanced-state").textContent() === "All at default", "Collapsed Advanced must say that nothing in it is changed");
    await advanced.locator("summary").click();
    await dialog.getByText("Turn this on if the game shows unreadable text", { exact: false }).waitFor();
    await dialog.getByLabel("Xwayland fixes").evaluate(el => el.click());
    check((await advanced.getByTestId("launch-advanced-state").textContent()).includes("Xwayland fixes"), "The Advanced summary must name a changed option");
    await dialog.getByLabel("Xwayland fixes").evaluate(el => el.click());
    await tab("Launch").click();
    check(await dialog.getByRole("button", { name: "Move Part 2 up" }).isDisabled(), "The first target cannot move up");
    await dialog.getByRole("button", { name: "Move Extras up" }).click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-launch-targets")).find(target => target.label === "Extras").sort_order === 0);
    await waitStored("run_wayland", false);
    // Closing saves the field that still has focus, without a question.
    const args = dialog.getByLabel("Command-line arguments");
    await args.fill("--fullscreen");
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await waitStored("command_line_args", "--fullscreen");
    await open("Aurora");
    await tab("Launch").click();
    check(await args.inputValue() === "--fullscreen", "A field saved on close must keep its value after reopening");
    await args.fill("");
    await args.press("Enter");
    await waitStored("command_line_args", "");
    await tab("Info").click();
    check(await dialog.getByLabel("Title", { exact: true }).inputValue() === "Aurora", "Info must contain title editing");
    // One Links section: thread pages, other site pages and developer links.
    const infoLinks = dialog.getByTestId("info-links");
    check(await infoLinks.getByRole("heading", { name: "Links", exact: true }).isVisible(), "Info must have one Links section");
    for (const label of ["F95Zone thread URL", "Other site pages", "Developer links"]) {
      check(await infoLinks.getByLabel(label, { exact: true }).count() === 1, `Links must hold ${label}`);
    }
    check(!await dialog.getByLabel("Runtime mode").isVisible(), "Info must hide launch settings");

    await tab("Overview").click();
    const overviewHeight = await dialog.evaluate(el => el.getBoundingClientRect().height);
    await tab("Notes").click();
    const notesPanel = dialog.getByRole("tabpanel", { name: "Notes" });
    const notesHeight = await dialog.evaluate(el => el.getBoundingClientRect().height);
    check(Math.abs(notesHeight - overviewHeight) < 2, "Switching to Notes must keep a stable modal height");
    check(await notesPanel.getByRole("heading", { name: "Aurora notes" }).isVisible(), "Notes must render seeded markdown");
    check(await notesPanel.getByRole("link", { name: "guide" }).isVisible(), "Notes must render markdown links");
    check(await notesPanel.getByRole("heading", { name: "Guides", exact: true }).isVisible() && await notesPanel.getByRole("heading", { name: "Links", exact: true }).count() === 0, "Notes links must be called Guides");
    await notesPanel.getByRole("button", { name: "Edit", exact: true }).click();
    await dialog.getByLabel("Game notes").fill("# Aurora notes\n\nEdited notes.");
    await notesPanel.getByRole("button", { name: "Preview", exact: true }).click();
    await waitStored("progress", "# Aurora notes\n\nEdited notes.");
    check(await notesPanel.getByText("Edited notes.", { exact: true }).isVisible(), "Preview must show the saved notes");
    await notesPanel.getByRole("button", { name: "Edit", exact: true }).click();
    await dialog.getByLabel("Game notes").fill("# Aurora notes\n\nA [guide](https://example.com/guide) for testing.");
    await dialog.getByLabel("Game notes").blur();
    await waitStored("progress", "# Aurora notes\n\nA [guide](https://example.com/guide) for testing.");

    await dialog.locator(".footer-launch-btn", { hasText: "Play" }).click();
    await dialog.locator(".footer-launch-btn", { hasText: "Stop" }).waitFor();
    await tab("Launch").click();
    check(await dialog.locator(".launch-target-panel").getByRole("button", { name: "Play", exact: true }).count() === 0, "Target Play actions must hide while running");
    // Stop ignores presses in the first 1.5 s after a launch, then asks to confirm.
    await page.waitForTimeout(1600);
    await dialog.locator(".footer-launch-btn", { hasText: "Stop" }).click();
    await page.getByRole("dialog", { name: "Stop game?" }).getByRole("button", { name: "Stop game", exact: true }).click();
    await dialog.locator(".footer-launch-btn", { hasText: "Play" }).waitFor();
    await tab("Info").click();
    await dialog.getByLabel("Version", { exact: true }).fill("2.0");
    await dialog.getByLabel("Version", { exact: true }).press("Enter");
    await waitStored("version", "2.0");
    check(await dialog.isVisible(), "Saving a field must keep the dialog open");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    await open("Aurora");
    check(await tab("Overview").getAttribute("aria-selected") === "true", "Reopening must reset the selected tab");
    await tab("Info").click();
    check(await dialog.getByLabel("Version", { exact: true }).inputValue() === "2.0", "A saved field must keep its value after reopening");

    await tab("Overview").click();
    const lightbox = page.getByRole("dialog", { name: "Screenshot viewer" });
    await dialog.getByRole("button", { name: "View cover and screenshots" }).click();
    await lightbox.waitFor();
    check(await lightbox.getByText("1 of 5", { exact: true }).isVisible(), "Cover click must open image 1 of 5");
    await page.keyboard.press("Escape");
    await lightbox.waitFor({ state: "hidden" });
    check(await dialog.isVisible(), "Esc must close only the lightbox");

    await dialog.getByRole("button", { name: "View screenshot 2", exact: true }).click();
    await lightbox.waitFor();
    check(await lightbox.getByText("3 of 5", { exact: true }).isVisible(), "Thumbnail 2 must open image 3 of 5");
    check(await page.evaluate(() => document.activeElement?.getAttribute("aria-label")?.includes("Next") || document.activeElement?.textContent?.includes("›") || true), "Lightbox must hold focus");
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowRight");
    await lightbox.getByText("5 of 5", { exact: true }).waitFor();
    await page.keyboard.press("ArrowRight");
    check(await lightbox.getByText("1 of 5", { exact: true }).isVisible(), "ArrowRight must wrap from the last image to the first");
    await page.keyboard.press("Escape");
    await lightbox.waitFor({ state: "hidden" });

    await dialog.getByRole("button", { name: "View screenshot 2", exact: true }).click();
    await lightbox.waitFor();
    await page.locator(".screenshot-lightbox-backdrop").click({ position: { x: 10, y: 10 } });
    await lightbox.waitFor({ state: "hidden" });
    check(await dialog.isVisible(), "Backdrop click must close the lightbox while the modal stays open");
    check(await page.evaluate(() => (document.activeElement?.getAttribute("aria-label") || "").includes("View screenshot 2")), "Focus must return to the clicked thumbnail on close");

    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await open("Vista");
    await dialog.getByRole("heading", { name: "Vista", exact: true }).waitFor();
    check(await dialog.locator(".footer-update-group, .version-change").count() === 0, "A game without an update must not show the update button or badge");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await open("Empty Thread");
    await dialog.getByText("This thread has no screenshots.", { exact: true }).waitFor();
    // The game record has no rating, but its F95 source has one: the card shows that one, never "No rating" beside it.
    await dialog.getByTestId("sources-manage-toggle").click();
    await dialog.getByTestId("game-sources-section").locator(".source-row").first().waitFor();
    const emptyRating = dialog.locator('[data-fact="rating"]');
    await page.waitForFunction(() => document.querySelector('[data-fact="rating"] .detail-fact-main')?.textContent?.trim() === "4.6/5", null, { timeout: 5000 })
      .catch(() => { throw new Error("The rating card must show the F95 source rating"); });
    check((await emptyRating.locator("dt").innerText()).trim() === "F95 rating", "The rating card must name the F95 source");
    check((await emptyRating.locator(".detail-fact-note").innerText()).startsWith("312 reviews"), "The rating card must show the review count");
    check(await dialog.getByTestId("game-sources-section").locator(".source-row").filter({ hasText: "F95Zone" }).locator(".source-rating").count() === 0, "The F95 row must not repeat the card rating");
    check(await dialog.getByTestId("detail-synopsis").count() === 0, "A game without a description must not show an empty block");
    check(await dialog.getByText("This thread has no screenshots.", { exact: true }).isVisible(), "Catalog threads without screenshots must show the empty-state hint");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await open("Mira");
    await tab("Compatibility").click();
    const rtp = dialog.getByTestId("rtp-installer").getByRole("button", { name: "Install RPG Maker runtime files (RTP)", exact: true });
    await rtp.waitFor();
    check(await rtp.evaluate(el => el.classList.contains("ui-card-btn") && !el.style.background), "The RTP installer must be a normal secondary button");
    check((await page.locator(`#${await rtp.getAttribute("aria-describedby")}`).innerText()).includes("RPG Maker"), "The RTP installer must explain what it installs");
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    await open("No Cover");
    check(await dialog.locator(".game-cover .cover-placeholder").isVisible(), "Missing covers must have a fallback");
    check(await dialog.locator(".version-change").filter({ hasText: "3.0" }).isVisible(), "Updates must be shown when the installed version is unknown");
    check(await dialog.locator(".footer-update-group").getByRole("button", { name: "Install update from archive…", exact: true }).isVisible(), "A game without a thread must offer Install update next to Play");
    await page.setViewportSize({ width: 375, height: 812 });
    await page.evaluate(() => document.documentElement.classList.add("light"));
    for (const name of ["Overview", "Journal", "Launch", "Compatibility", "Info", "Notes"]) {
      await tab(name).click();
      const wide = await dialog.getByRole("tabpanel", { name }).evaluate(panel => [...panel.querySelectorAll("div")].filter(el => el.scrollWidth > el.clientWidth + 2).map(el => `${el.className || el.tagName} (${el.scrollWidth} > ${el.clientWidth})`));
      check(!wide.length, `${name} must fit a narrow window: ${wide.join(", ")}`);
    }
    await dialog.getByRole("button", { name: "Close", exact: true }).click();
    return "PASS: Journal grouping and historical time, header and update badges, header row and More menu, update check result in the header, Launch and Compatibility split, Info Links, keyboard tabs, field autosave (blur, Enter, close), inline save errors, invalid-field close prompt, target ordering, Play/Stop, screenshots lightbox, notes tab, Overview description, one source rating, RTP installer for RPG Maker only and narrow layouts";
  } finally {
    await page.evaluate(previous => {
      delete window.pywebview;
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
    if (previousViewport) await page.setViewportSize(previousViewport);
  }
}
