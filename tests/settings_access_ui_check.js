// SPDX-License-Identifier: GPL-3.0-or-later
// Run on the Vite dev server: playwright-cli run-code --filename tests/settings_access_ui_check.js
// Settings for screen readers, large text and small windows: help linked to its control, one name per button,
// targets of 36px and more, a clear chosen option, readable lines, and no name cut off or outside its card.
async (mainPage) => {
  let page = mainPage;
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const none = (list, message) => check(!list.length, `${message}: ${list.slice(0, 6).join(" | ")}`);
  const url = page.url(), viewport = page.viewportSize();
  const keys = ["wlib-mock-platform", "wlib-mock-settings", "wlib-mock-companions", "wlib-mock-source-health", "wlib-mock-pixeldrain", "wlib-theme", "wlib-accent",
    "wlib-ui-motion", "wlib-tv-mode", "wlib-interface-scale", "wlib-text-size"];
  const old = await page.evaluate((keys) => keys.map((key) => localStorage.getItem(key)), keys);
  const longPath = "/home/me/Big disk/Games/Library with a long name/visual novels/installed/by developer/2026";
  const full = {
    collections: ["Backlog", "A collection name with forty characters", "Averyveryverylongcollectionnamenospaces"],
    library_filter_presets: [{ name: "Binge", filterEngines: ["Unity"] }, { name: "Finished visual novels with good ratings", filterEngines: ["Unity"] }],
    custom_play_statuses: ["Backlog", "Waitingforthenextbigchapterofthisgame"],
    library_folders: ["/games", longPath], library_folder: "/games", torrent_watch_folder: "/home/me/watch",
    sources_override_enabled: true, lc_enabled: true, launch_commands_review: true, pre_launch_command: "notify-send hi",
  };
  const tools = [
    { id: 1, name: "Save editor", kind: "wine", path: `${longPath}/save-editor.exe`, arguments: "", show_on_all_games: true },
    { id: 2, name: "Averyverylongtoolnamewithoutanyspacesinit", kind: "command", path: "", arguments: "python3 ~/tool.py --game %game_dir%", show_on_all_games: false },
  ];
  const open = async (opts = {}) => {
    await page.setViewportSize({ width: opts.width || 1280, height: opts.height || 800 });
    await page.evaluate(([keys, store]) => {
      delete window.pywebview;
      for (const key of keys) localStorage.removeItem(key);
      for (const [key, value] of Object.entries(store)) localStorage.setItem(key, value);
    }, [keys, {
      "wlib-mock-platform": opts.platform || "linux", "wlib-mock-settings": JSON.stringify(opts.settings || full), "wlib-mock-companions": JSON.stringify({ tools, overrides: {} }),
      "wlib-mock-source-health": "lc-signin", "wlib-theme": opts.theme || "dark", "wlib-ui-motion": "off", ...(opts.store || {}),
    }]);
    await page.goto(new URL("/#/settings", url).toString());
    await page.reload();
    await page.waitForFunction(() => document.querySelector("#settings-folder-pattern")?.matches(":enabled")
      && document.querySelector("#settings-site-f95") && document.querySelector("#catalog-summary"));
    await page.waitForFunction(() => {
      const closed = [...document.querySelectorAll('.settings-group-toggle[aria-expanded="false"]')];
      closed.forEach((button) => button.click());
      return !closed.length;
    });
    await page.waitForFunction(() => document.querySelector('[data-testid="field-order-title-toggle"]')?.matches(":enabled") && document.querySelector('[data-testid="download-order-toggle"]')?.matches(":enabled"));
  };
  const openPanels = async () => {
    await page.evaluate(() => {
      document.querySelectorAll(".settings-page details").forEach((details) => { details.open = true; });
      for (const id of ["download-order-toggle", "field-order-title-toggle"]) document.querySelector(`[data-testid="${id}"]`).click();
    });
    await page.locator("#field-order-title-panel").waitFor();
  };

  /** Controls without a link to the help of their row, links to ids that do not exist, and descriptions that are too long. */
  const helpLinks = () => page.evaluate(() => {
    const page = document.querySelector(".settings-page"), problems = [];
    let linked = 0;
    const shown = (element) => element.checkVisibility();
    const ids = (element, name) => (element.getAttribute(name) || "").split(/\s+/).filter(Boolean);
    for (const element of page.querySelectorAll("[aria-describedby], [aria-labelledby], [aria-controls]")) {
      if (!shown(element)) continue;
      for (const name of ["aria-describedby", "aria-labelledby", "aria-controls"]) {
        for (const id of ids(element, name)) if (document.querySelectorAll(`[id="${id}"]`).length !== 1) problems.push(`${name} of ${element.id || element.tagName} points to ${id}`);
      }
    }
    for (const row of page.querySelectorAll(".setting-row")) {
      const help = row.querySelector(":scope > .setting-row-head .setting-row-help");
      if (!shown(row) || !help) continue;
      const own = (element) => ids(element, "aria-describedby").some((id) => { const target = document.getElementById(id); return target && (help === target || help.contains(target)); });
      const name = row.dataset.settingsRow || row.querySelector(".setting-row-label").textContent;
      // The control of the row's own label, else each control of the row, by itself or through its group.
      const label = row.querySelector("label.setting-row-label");
      const controls = label ? [document.getElementById(label.htmlFor)]
        : [...row.querySelectorAll(":is(.setting-row-control, .setting-row-body) :is(input, select, textarea)")].filter((field) => field.classList.contains("sr-only") || shown(field));
      for (const control of controls) {
        let element = control;
        while (element && element !== row && !own(element)) element = element.parentElement?.closest('[role="group"], .setting-row');
        if (!element || element === row) problems.push(`no help on ${name} (${control?.id || control?.getAttribute("aria-label")})`);
        else linked++;
      }
      if (!label && help) {
        const group = row.querySelector(':scope [role="group"][aria-describedby]');
        if (group && !group.getAttribute("aria-labelledby")) problems.push(`the group of ${name} has no name`);
      }
      const spoken = document.getElementById(help.id || help.querySelector("[id]")?.id || "")?.textContent.trim() || "";
      if (spoken.length > 200) problems.push(`${name} speaks ${spoken.length} characters`);
    }
    return { problems, linked };
  });

  /** Buttons with the same accessible name, or a name that does not start with the visible label (WCAG 2.5.3). */
  const buttonNames = () => page.evaluate(() => {
    const seen = new Map(), problems = [];
    const clean = (text) => text.replace(/\s+/g, " ").trim();
    for (const button of document.querySelectorAll(".settings-page :is(button, a.ui-card-btn)")) {
      if (!button.checkVisibility() || button.matches("[data-section-id], [role=radio]")) continue;
      const text = clean(button.textContent), label = button.getAttribute("aria-label");
      const labelled = (button.getAttribute("aria-labelledby") || "").split(" ").map((id) => document.getElementById(id)?.textContent || "").join(" ");
      const name = clean(label ?? (clean(labelled) || text));
      if (!name) problems.push(`no name: ${button.outerHTML.slice(0, 80)}`);
      if (label !== null && text && !name.toLowerCase().startsWith(text.toLowerCase())) problems.push(`"${name}" does not start with "${text}"`);
      // Two order lists can be open: each is a named list, so the same site may stand in both.
      const key = `${name} ${button.closest("ol")?.getAttribute("aria-labelledby") || ""}`;
      if (seen.has(key)) problems.push(`"${name}" twice`);
      seen.set(key, true);
    }
    return problems;
  });

  /** Controls with a clickable box under the minimum. Links inside a sentence are exempt (WCAG 2.5.8). */
  const smallTargets = (minimum) => page.evaluate((minimum) => {
    const zoom = Number(document.documentElement.style.getPropertyValue("--ui-scale")) || 1, small = [];
    for (const control of document.querySelectorAll(".settings-page :is(button, a.ui-card-btn, input, select, summary)")) {
      if (control.matches(".ui-card-btn--link, .accent-color-input") || !(control.closest("label") || control).checkVisibility()) continue;
      let box = control.getBoundingClientRect(), width = box.width, height = box.height;
      if (control.matches(".sr-only")) {
        const label = control.closest("label"), cover = getComputedStyle(label, "::before");
        width = label.getBoundingClientRect().width;
        height = parseFloat(cover.height) * zoom;
        // The point at the edge of that area must reach the switch.
        const toggle = label.querySelector(".ui-toggle").getBoundingClientRect(), middle = label.getBoundingClientRect();
        control.scrollIntoView({ block: "center" });
        const now = label.getBoundingClientRect(), x = toggle.left + toggle.width / 2;
        for (const y of [now.top + middle.height / 2 - (minimum / 2 - 2) * zoom, now.top + middle.height / 2 + (minimum / 2 - 2) * zoom]) {
          if (!label.contains(document.elementFromPoint(x, y))) small.push(`${control.id || control.getAttribute("aria-label")} is not reached at its edge`);
        }
      }
      if (width / zoom < minimum - 0.5 || height / zoom < minimum - 0.5) small.push(`${Math.round(width / zoom)}x${Math.round(height / zoom)} ${control.id || control.getAttribute("aria-label") || control.textContent.trim()}`);
    }
    document.querySelector("main").scrollTo(0, 0);
    return small;
  }, minimum);

  /** Text that is cut off, runs out of its card, or stands in a column that is too thin to read. */
  const badText = () => page.evaluate(() => {
    const root = document.querySelector(".settings-page"), main = document.querySelector("main"), problems = [];
    const zoom = Number(document.documentElement.style.getPropertyValue("--ui-scale")) || 1;
    if (main.scrollWidth > main.clientWidth) problems.push(`the page scrolls sideways by ${main.scrollWidth - main.clientWidth}px`);
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const text = walker.currentNode, parent = text.parentElement;
      if (!text.data.trim() || parent.closest(".sr-only, option, svg") || !parent.checkVisibility()) continue;
      const range = document.createRange(); range.selectNodeContents(text);
      const boxes = [...range.getClientRects()], right = Math.max(...boxes.map((box) => box.right)), words = text.data.trim();
      for (let element = parent; element !== root; element = element.parentElement) {
        const card = element.matches("section, .settings-list-item, .source-order-item");
        if ((card || getComputedStyle(element).overflowX !== "visible") && right > element.getBoundingClientRect().right + 1) { problems.push(`cut: ${words.slice(0, 40)}`); break; }
      }
      if (boxes.length > 4 && words.length / boxes.length < 12) problems.push(`thin: ${words.slice(0, 40)}`);
    }
    for (const name of root.querySelectorAll(".settings-list-name")) {
      if (!name.checkVisibility()) continue;
      const box = name.getBoundingClientRect();
      if (box.width < 100 * zoom) problems.push(`${Math.round(box.width)}px for ${name.textContent.trim()}`);
      for (const button of name.parentElement.querySelectorAll("button")) {
        const other = button.getBoundingClientRect();
        if (other.left < box.right - 1 && other.right > box.left + 1 && other.top < box.bottom - 1 && other.bottom > box.top + 1) problems.push(`${button.textContent.trim()} lies on ${name.textContent.trim()}`);
      }
    }
    return problems;
  });

  /** Help and notes with more than 80 characters on one line. */
  const longLines = () => page.evaluate(() => {
    const problems = [];
    for (const note of document.querySelectorAll(".settings-page :is(p, .settings-disclosure-body > p, .settings-note, .readiness-item > span)")) {
      if (!note.checkVisibility() || note.matches(".font-mono, .ui-callout, .save-status-error, .sr-only")) continue;
      const lines = new Map(), walker = document.createTreeWalker(note, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) for (let i = 0; i < walker.currentNode.length; i++) {
        const range = document.createRange(); range.setStart(walker.currentNode, i); range.setEnd(walker.currentNode, i + 1);
        const box = range.getClientRects()[0];
        if (box?.width) lines.set(Math.round(box.bottom / 6), (lines.get(Math.round(box.bottom / 6)) || 0) + 1);
      }
      const most = Math.max(0, ...lines.values());
      if (most > 80) problems.push(`${most}: ${note.textContent.trim().slice(0, 40)}`);
    }
    return problems;
  });

  /** The chosen option of each segmented control: the contrast of its edge with the track and with its own fill. */
  const chosen = () => page.evaluate(() => {
    const context = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d", { willReadFrequently: true });
    const paint = (...layers) => { context.clearRect(0, 0, 1, 1); for (const layer of layers) { context.fillStyle = layer; context.fillRect(0, 0, 1, 1); } return [...context.getImageData(0, 0, 1, 1).data]; };
    const light = (pixel) => { const [r, g, b] = pixel.map((value) => { const part = value / 255; return part <= 0.03928 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
    const contrast = (a, b) => { const [high, low] = [light(a), light(b)].sort((x, y) => y - x); return (high + 0.05) / (low + 0.05); };
    return [...document.querySelectorAll("#appearance .motion-toggle")].map((track) => {
      const on = track.querySelectorAll('[aria-pressed="true"]'), style = getComputedStyle(on[0]), back = getComputedStyle(track).backgroundColor;
      const fill = paint(back, style.backgroundColor), edge = paint(back, style.backgroundColor, style.borderTopColor);
      // New style: the edge has the color of the fill, so the choice is one solid shape on the track.
      const solid = contrast(edge, fill) < 1.01;
      return { one: on.length === 1, check: on[0].querySelectorAll("svg").length === 1 && track.querySelectorAll("svg").length === 1, dashed: style.borderTopStyle === "dashed",
        edge: Math.min(contrast(edge, paint(back)), solid ? Infinity : contrast(edge, fill)), text: contrast(paint(style.color), fill) };
    });
  });

  let step = "start";
  try {
    step = "every control has the help of its row";
    await open();
    const links = await helpLinks();
    none(links.problems, "help links");
    check(links.linked > 50, `only ${links.linked} controls with help`);
    check(await page.locator("#settings-html-player").getAttribute("aria-describedby") === "settings-html-player-help", "the switch is not linked by the row");
    check((await page.locator("#torrent-watch-folder").getAttribute("aria-describedby")) === "torrent-watch-folder-help torrent-watch-folder-warning", "help and the row's own warning do not work together");
    check(await page.getByRole("group", { name: "Text size" }).getAttribute("aria-describedby") !== null, "the Text size group has no help");
    check(await page.locator("[aria-controls]").evaluateAll((all) => all.every((element) => document.getElementById(element.getAttribute("aria-controls")))), "aria-controls points to a closed panel");

    step = "an error joins the help and leaves again";
    const described = () => page.locator("#settings-html-player").getAttribute("aria-describedby");
    await page.evaluate(() => { window.pywebview = { api: { save_settings: async () => ({ success: false, error: "Disk is full" }) } }; });
    await page.locator("#settings-html-player").focus();
    await page.locator("#settings-html-player").press("Space");
    await page.getByRole("button", { name: "Try again: Play HTML games in the built-in player" }).waitFor();
    check(await described() === "settings-html-player-help settings-html-player-save-error", `with an error: ${await described()}`);
    check((await page.locator("#settings-html-player-save-error").textContent()).includes("Not saved."), "the error id is not on the error line");
    await page.evaluate(() => { delete window.pywebview; });
    await page.locator("[data-save-retry]").click();
    await page.locator("#settings-html-player-save-error").waitFor({ state: "detached" });
    check(await described() === "settings-html-player-help", `after the retry: ${await described()}`);
    const pattern = page.locator("#settings-folder-pattern");
    await pattern.fill("{bad}/{title}"); await pattern.blur();
    await page.locator('[data-settings-row="library-downloads-static-2"] [role=alert]').waitFor();
    check((await pattern.getAttribute("aria-describedby")).startsWith("settings-folder-pattern-help"), "a field error replaces the help");

    for (const platform of ["linux", "windows"]) {
      step = `button names on ${platform}`;
      await open({ platform });
      await openPanels();
      none(await buttonNames(), "button names");
      none((await helpLinks()).problems, "help links with open panels");
      check(await page.locator('[data-testid="field-order-title-toggle"]').getAttribute("aria-controls") === "field-order-title-panel", "an open panel is not linked");
      step = `targets and lines on ${platform}`;
      none(await smallTargets(36), "small targets");
      none(await longLines(), "long lines");
    }
    step = "targets with small text";
    await open({ store: { "wlib-text-size": "small" } });
    none(await smallTargets(36), "small targets");

    step = "44px targets on a touch screen";
    const touch = await mainPage.context().browser().newContext({ hasTouch: true, isMobile: true, viewport: { width: 1280, height: 800 } });
    try {
      page = await touch.newPage();
      await page.goto(url);
      await open();
      check(await page.evaluate(() => matchMedia("(any-pointer: coarse)").matches), "no coarse pointer in this browser");
      none(await smallTargets(44), "small targets");
    } finally {
      page = mainPage;
      await touch.close();
    }

    step = "alignment";
    await open({ width: 800, height: 600 });
    const faults = await page.evaluate(() => {
      const middle = (element) => { const box = element.getBoundingClientRect(); return (box.top + box.bottom) / 2; }, found = [];
      for (const head of document.querySelectorAll("[data-settings-subheading]")) {
        const title = head.querySelector("[data-group-title]"), help = head.querySelector(".settings-help-link");
        if (help && Math.abs(middle(title) - middle(help)) > 1) found.push(`Help of ${title.textContent}`);
      }
      for (const status of document.querySelectorAll(".settings-list-status")) if (Math.abs(middle(status) - middle(status.nextElementSibling)) > 1) found.push("Found");
      const banner = getComputedStyle(document.querySelector('[data-testid="settings-launch-commands-review"]'));
      if (banner.borderTopWidth !== banner.borderLeftWidth || banner.borderTopColor !== banner.borderLeftColor || parseFloat(banner.paddingTop) < 8) found.push("the review banner");
      return found;
    });
    none(faults, "alignment");

    step = "large text and small windows";
    for (const [name, opts] of [
      ["150% and Extra large", { store: { "wlib-interface-scale": "150", "wlib-text-size": "xlarge" } }],
      ["150% and Extra large on Windows", { platform: "windows", store: { "wlib-interface-scale": "150", "wlib-text-size": "xlarge" } }],
      ["800x600", { width: 800, height: 600 }], ["700 wide", { width: 700, height: 600 }], ["TV mode", { store: { "wlib-tv-mode": "on" } }],
    ]) {
      step = name;
      await open(opts);
      await openPanels();
      none(await badText(), name);
      const slots = await page.evaluate(() => [...document.querySelectorAll(".save-status-slot:empty")].filter((slot) => {
        const box = slot.getBoundingClientRect(), others = [...slot.parentElement.children].filter((element) => element !== slot);
        return box.height && others.length && others.every((element) => element.getBoundingClientRect().top >= box.bottom);
      }).length);
      check(slots === 0, `${slots} empty save slots take a line of their own`);
    }
    step = "the folder path gets the full width when space is small";
    await open({ width: 700, height: 600 });
    const folder = await page.locator("#library .settings-list-item").nth(1).evaluate((item) => {
      const name = item.querySelector(".settings-list-name").getBoundingClientRect(), actions = item.querySelector(".settings-list-actions").getBoundingClientRect();
      return { share: name.width / item.clientWidth, under: actions.top >= name.bottom };
    });
    check(folder.under && folder.share > 0.9, `path ${JSON.stringify(folder)}`);

    step = "the chosen option";
    for (const theme of ["dark", "light"]) {
      await open({ theme, settings: {} });
      for (const style of ["classic", "ink"]) for (const accent of ["pink", "magenta", "violet", "blue", "cyan", "rose", "orange", "#000000", "#ffffff", "#24242e", "#ffff00", "#00ff00", "#0000ff"]) {
        await page.evaluate(async ([style, accent]) => {
          const [look, color] = ["/src/utils/stylePreference.ts", "/src/utils/accentPreference.ts"];
          (await import(look)).setStylePreference(style);
          (await import(color)).previewAccentPreference(accent);
        }, [style, accent]);
        for (const option of await chosen()) check(option.one && option.check && option.edge >= 3 && option.text >= 4.5, `${style} ${theme} ${accent}: ${JSON.stringify(option)}`);
      }
      // Motion is off, so Animate covers is disabled: a dashed edge, and the check stays.
      check((await chosen()).map((option) => option.dashed).join() === "false,false,false,true", `${theme}: the disabled choice`);
      const ring = await page.locator("#appearance .motion-option[aria-pressed=true]").first().evaluate((button) => { button.focus({ focusVisible: true }); const style = getComputedStyle(button); return `${style.outlineStyle} ${style.outlineWidth} ${style.outlineOffset}`; });
      check(ring === "solid 2px 2px", `${theme}: the focus ring is ${ring}`);
    }
    return "PASS: help links, button names, targets, line length, alignment, large text, small windows and the chosen option";
  } catch (error) {
    throw new Error(`${step}: ${error.message}`);
  } finally {
    await page.evaluate(([keys, old]) => { delete window.pywebview; keys.forEach((key, i) => (old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i]))); }, [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url); await page.reload();
  }
}
