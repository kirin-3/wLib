// SPDX-License-Identifier: GPL-3.0-or-later
// Game artwork (customize-game-artwork-and-tags): "Where screenshots come
// from", content labels and the restricted placeholder, the lazy cover
// picker, and the Settings switches.
// Run on the Vite dev server in an isolated playwright-cli session:
// playwright-cli run-code --filename tests/artwork_ui_check.js
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ["wlib-mock-games", "wlib-mock-settings", "wlib-mock-store-gallery", "wlib-mock-gallery-choice", "wlib-mock-cover-candidates", "wlib-theme", "wlib-tv-mode", "wlib-interface-scale", "wlib-ui-motion"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const previousUrl = page.url();
  // Serve the synthetic forum screenshot without contacting an image host. The strip loads it from the preview host.
  await page.route(/^https:\/\/(attachments|preview)\.f95zone\.to\/2026\/01\/one\.png$/, route => route.fulfill({
    contentType: "image/svg+xml", body: '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10"/>',
  }));
  const pageErrors = [];
  const onError = (error) => pageErrors.push(error.message);
  page.on("pageerror", onError);
  const dispatch = (action) => page.evaluate(async (act) => {
    const modUrl = "/src/utils/controllerActions.ts"; // by URL: the resource timing buffer can be full in Vite dev
    (await import(modUrl)).dispatchController(act, () => {});
  }, action);
  const start = async (opts = {}) => {
    await page.evaluate((opts) => {
      localStorage.setItem("wlib-theme", opts.theme || "dark");
      localStorage.setItem("wlib-tv-mode", opts.tv || "off");
      localStorage.setItem("wlib-interface-scale", String(opts.scale || 100));
      localStorage.setItem("wlib-ui-motion", "off");
      localStorage.setItem("wlib-mock-settings", JSON.stringify({
        artwork_show_mature: opts.mature !== false,
        artwork_show_unclassified: opts.unclassified !== false,
      }));
      localStorage.setItem("wlib-mock-store-gallery", JSON.stringify({
        961: opts.onlyMature
          ? { steam: [{ content: "mature" }] }
          : { steam: [{ content: "all_ages" }, { content: "mature" }], vndb: [{ content: "unclassified" }] },
      }));
      localStorage.removeItem("wlib-mock-gallery-choice");
      localStorage.setItem("wlib-mock-cover-candidates", JSON.stringify({
        961: [
          { site: "steam", external_id: "9", role: "cover", content: "all_ages", width: 600, height: 900 },
          { site: "steam", external_id: "9", role: "header", content: "all_ages", width: 920, height: 430 },
          { site: "vndb", external_id: "v9", role: "cover", content: "mature", width: 256, height: 400 },
        ],
      }));
      localStorage.setItem("wlib-mock-games", JSON.stringify([
        {
          id: 961,
          title: "Art game",
          exe_path: "/g/961/game.exe",
          ownership: "owned",
          f95_url: "https://f95zone.to/threads/art-game.961/",
          screenshots: ["https://attachments.f95zone.to/2026/01/one.png"],
          user_screenshots: opts.personal ? ["data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='10'/%3E"] : [],
          locked_fields: opts.locked ? ["screenshots", "cover_image_path"] : [],
        },
      ]));
    }, opts);
    await page.goto(new URL("/#/", previousUrl).toString());
    await page.reload();
    await page.getByRole("heading", { name: "Your library" }).waitFor();
    const card = page.locator('[data-game-id="961"]').first();
    await card.waitFor();
    await card.getByText("Art game", { exact: true }).first().click();
    const detail = page.getByRole("dialog");
    await detail.waitFor();
    return detail;
  };
  const strip = (detail) => detail.locator(".screenshot-thumb-button").evaluateAll((items) =>
    items.map((item) => ({ label: item.getAttribute("aria-label") || "", content: item.dataset.content || "" })));
  // The mock images are data URLs with their content class in the text, so a hidden one shows in its address.
  const hiddenImages = () => page.evaluate(() => [...document.images].map((image) => decodeURIComponent(image.src))
    .filter((src) => /\((mature|unclassified)\)/.test(src)));
  const openGallery = async (detail) => {
    await detail.getByRole("tab", { name: "Info" }).click();
    const toggle = detail.getByTestId("gallery-sources-toggle");
    await toggle.focus();
    await page.keyboard.press("Enter");
    check(await toggle.getAttribute("aria-expanded") === "true", "Enter opens the gallery section");
    await detail.getByTestId("gallery-mode-auto").waitFor();
  };
  let phase = "start";
  try {
    phase = "automatic order";
    let detail = await start();
    await detail.locator(".screenshot-thumb-button").first().waitFor();
    let shots = await strip(detail);
    check(shots.length === 1 && !shots[0].content, `automatic shows the F95 list: ${JSON.stringify(shots)}`);

    phase = "combine by keyboard";
    await openGallery(detail);
    await detail.getByTestId("gallery-mode-combine").focus();
    await page.keyboard.press("Space");
    await detail.getByTestId("gallery-source-steam").waitFor();
    check(await detail.getByTestId("gallery-source-steam").isChecked(), "combine starts with every source that has images");
    await detail.getByTestId("gallery-source-up-steam").focus();
    await page.keyboard.press("Enter");
    await detail.getByRole("tab", { name: "Overview" }).click();
    await page.waitForFunction(() => document.querySelectorAll(".screenshot-thumb-button").length === 4);
    shots = await strip(detail);
    check(shots[0].content === "all_ages" && shots[1].content === "mature", `Steam moved first: ${JSON.stringify(shots)}`);
    check(/mature/.test(shots[1].label), `a mature image says so: ${shots[1].label}`);
    check(await detail.locator(".screenshot-content-badge").count() === 2, "mature and unclassified images have labels");

    phase = "lightbox navigation";
    await detail.locator(".screenshot-thumb-button").first().click();
    const counter = page.getByText(/^\s*1 of 4\s*$/);
    await counter.waitFor();
    await page.keyboard.press("ArrowRight");
    await page.getByText(/^\s*2 of 4\s*$/).waitFor();
    await page.keyboard.press("Escape");
    await page.getByText(/^\s*2 of 4\s*$/).waitFor({ state: "detached" });
    check(await detail.isVisible(), "Escape closes only the lightbox");

    phase = "undo";
    await page.getByRole("button", { name: "Undo" }).last().click();
    await page.waitForFunction(() => {
      const choice = JSON.parse(localStorage.getItem("wlib-mock-gallery-choice") || "{}")["961"];
      return choice && choice.sources[0] === "f95";
    });

    phase = "one source";
    await detail.getByRole("tab", { name: "Info" }).click();
    await detail.getByTestId("gallery-mode-provider").click();
    await detail.getByTestId("gallery-pick-vndb").click();
    await detail.getByRole("tab", { name: "Overview" }).click();
    await page.waitForFunction(() => document.querySelectorAll(".screenshot-thumb-button").length === 1);
    shots = await strip(detail);
    check(shots[0].content === "unclassified", `one source shows only VNDB: ${JSON.stringify(shots)}`);

    phase = "source previews";
    await detail.getByRole("tab", { name: "Info" }).click();
    const previewCount = (site) => detail.locator(`[data-testid="gallery-preview-${site}"] button`).count();
    await detail.locator('[data-testid="gallery-preview-steam"] button').first().waitFor();
    check(await previewCount("steam") === 2 && await previewCount("vndb") === 1, "each store row previews its images");
    const second = detail.locator('[data-testid="gallery-preview-steam"] button').nth(1);
    await second.focus();
    await page.keyboard.press("Enter");
    await page.getByText(/^\s*2 of 2\s*$/).waitFor();
    await page.keyboard.press("Escape");
    await page.getByText(/^\s*2 of 2\s*$/).waitFor({ state: "detached" });
    check(await second.evaluate((el) => el === document.activeElement), "Escape returns to the preview that opened the viewer");
    check(await detail.getByTestId("gallery-only-vndb").count() === 0, "the source shown alone has no Show only these");
    await detail.getByTestId("gallery-only-steam").click();
    await page.waitForFunction(() => {
      const choice = JSON.parse(localStorage.getItem("wlib-mock-gallery-choice") || "{}")["961"];
      return choice && choice.mode === "provider" && choice.sources[0] === "steam";
    });
    await detail.getByTestId("gallery-only-steam").waitFor({ state: "detached" });

    phase = "content switches hide images";
    detail = await start({ mature: false, unclassified: false, personal: true });
    await openGallery(detail);
    await detail.getByTestId("gallery-mode-combine").click();
    await detail.getByTestId("gallery-sources-hidden").waitFor();
    check((await hiddenImages()).length === 0, `no hidden image on Info: ${JSON.stringify(await hiddenImages())}`);
    await detail.getByRole("tab", { name: "Overview" }).click();
    shots = await strip(detail);
    check(shots.every((shot) => shot.content !== "mature" && shot.content !== "unclassified"), `hidden classes never render: ${JSON.stringify(shots)}`);
    check((await hiddenImages()).length === 0, `no hidden image on Overview: ${JSON.stringify(await hiddenImages())}`);

    phase = "restricted placeholder";
    detail = await start({ mature: false, onlyMature: true });
    await detail.getByRole("tab", { name: "Info" }).click();
    await detail.getByTestId("gallery-sources-toggle").click();
    await detail.getByTestId("gallery-mode-provider").click();
    await detail.getByTestId("gallery-pick-steam").waitFor();
    await detail.getByTestId("gallery-pick-steam").click();
    await detail.getByRole("tab", { name: "Overview" }).click();
    await detail.locator("[data-gallery-restricted]").waitFor();

    phase = "locked gallery";
    detail = await start({ locked: true });
    await openGallery(detail);
    await detail.getByTestId("gallery-sources-locked").waitFor();

    phase = "cover picker";
    detail = await start();
    await detail.getByRole("tab", { name: "Info" }).click();
    const pickerToggle = detail.getByTestId("cover-picker-toggle");
    check(await detail.locator(".cover-picker-item").count() === 0, "the picker loads nothing until opened");
    await pickerToggle.focus();
    await page.keyboard.press("Enter");
    await detail.locator(".cover-picker-item").first().waitFor();
    const covers = await detail.locator(".cover-picker-item").evaluateAll((items) => items.map((item) => ({
      choice: item.dataset.choice,
      text: item.textContent.replace(/\s+/g, " ").trim(),
      lazy: item.querySelector("img")?.getAttribute("loading") || "",
    })));
    check(covers.length === 3, `three covers: ${JSON.stringify(covers)}`);
    check(covers.every((item) => item.lazy === "lazy"), "cover images load lazily");
    check(covers.some((item) => item.choice === "steam:9@header" && /920 × 430/.test(item.text) && /Header/.test(item.text)), "the Steam header shows its role and size");
    check(covers.some((item) => item.choice === "vndb:v9" && /Mature/.test(item.text)), "the VNDB cover is labeled mature");
    await detail.getByTestId("cover-use-steam:9@header").click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-games") || "[]")[0]?.metadata_field_choices?.cover_image_path === "steam:9@header");
    await detail.locator('.cover-picker-item[data-choice="steam:9@header"][data-chosen="true"]').waitFor();

    phase = "cover picker hides classes and respects the lock";
    detail = await start({ mature: false, locked: true });
    await detail.getByRole("tab", { name: "Info" }).click();
    await detail.getByTestId("cover-picker-toggle").click();
    await detail.getByTestId("cover-picker-locked").waitFor();
    await detail.getByTestId("cover-picker-hidden").waitFor();
    check(await detail.locator('.cover-picker-item[data-choice="vndb:v9"]').count() === 0, "a hidden cover is not listed");
    check(await detail.getByTestId("cover-use-steam:9@header").isDisabled(), "a locked cover cannot change");

    phase = "controller reach";
    detail = await start();
    await detail.getByRole("tab", { name: "Info" }).click();
    await detail.getByTestId("gallery-sources-toggle").focus();
    await dispatch({ type: "activate" });
    check(await detail.getByTestId("gallery-sources-toggle").getAttribute("aria-expanded") === "true", "A opens the gallery section");
    const reached = [];
    for (let i = 0; i < 6; i++) {
      await dispatch({ type: "move", direction: "down" });
      reached.push(await page.evaluate(() => document.activeElement?.getAttribute("data-testid") || document.activeElement?.textContent?.trim() || ""));
    }
    check(reached.some((item) => /^gallery-mode-/.test(item)), `controller reaches the gallery modes: ${reached.join(" | ")}`);

    phase = "settings switches";
    await page.keyboard.press("Escape");
    await page.goto(new URL("/#/settings", previousUrl).toString());
    const mature = page.locator("#settings-artwork_show_mature");
    await mature.waitFor({ state: "attached" });
    await page.locator('[data-settings-row="artwork_show_mature"]').scrollIntoViewIfNeeded();
    check(await mature.isChecked(), "the mature switch starts on");
    await mature.focus();
    await page.keyboard.press("Space");
    await page.waitForFunction(() => JSON.parse(localStorage.getItem("wlib-mock-settings") || "{}").artwork_show_mature === false);
    check(await page.locator('[data-settings-row="artwork_show_unclassified"]').count() === 1, "the unclassified row exists");

    phase = "layouts";
    for (const cfg of [{ theme: "light" }, { scale: 150 }, { tv: "on" }]) {
      detail = await start(cfg);
      await detail.getByRole("tab", { name: "Info" }).click();
      await detail.getByTestId("gallery-sources-toggle").click();
      await detail.getByTestId("gallery-mode-auto").waitFor();
      await detail.getByTestId("cover-picker-toggle").click();
      await detail.locator(".cover-picker-item").first().waitFor();
      const layout = await detail.evaluate((el) => {
        const section = el.querySelector('[data-testid="gallery-sources"]');
        const picker = el.querySelector('[data-testid="cover-picker"]');
        return {
          gallery: section.scrollWidth - section.clientWidth,
          picker: picker.scrollWidth - picker.clientWidth,
          color: getComputedStyle(section.querySelector(".gallery-sources-name")).color,
          page: document.documentElement.scrollWidth - window.innerWidth,
        };
      });
      check(layout.gallery <= 1 && layout.picker <= 1 && layout.page <= 1, `no side scroll at ${JSON.stringify(cfg)}: ${JSON.stringify(layout)}`);
      check(layout.color !== "rgba(0, 0, 0, 0)", `source names are visible at ${JSON.stringify(cfg)}`);
    }

    check(pageErrors.length === 0, `page errors: ${pageErrors.join("; ")}`);
    return "PASS: automatic order, combine and reorder by keyboard, content labels, undo, one source, source previews and Show only these, hidden classes not requested, restricted placeholder, locked note, lazy cover picker with roles and sizes, hidden and locked covers, controller reach, settings switch, light / 150 % / TV";
  } catch (error) {
    throw new Error(`${phase}: ${error.message}`);
  } finally {
    page.off("pageerror", onError);
    await page.evaluate((previous) => {
      for (const [key, value] of previous) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, previous);
    await page.goto(previousUrl);
  }
}
