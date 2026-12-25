// SPDX-License-Identifier: GPL-3.0-or-later
// Discover new games: the "New games" filter alone and with others, "Mark all
// as seen" with Undo and a failed save, the sort "Recently added", a saved
// search, a newer catalog, a catalog without dates, and all of it by pointer,
// keyboard and controller, in both themes, at 150 %, narrow and in TV mode.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/discover_new_games_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const SEEN = 'wlib-mock-discover-seen', CATALOG = 'wlib-mock-discover-catalog', SEARCHES = 'wlib-mock-discover-searches';
  const HIDDEN = 'wlib-mock-discover-hidden', VIEW = 'discover.view';
  const keys = ['wlib-mock-games', 'wlib-interface-scale', 'wlib-tv-mode', 'wlib-theme', VIEW, SEEN, `${SEEN}-fail`, CATALOG, SEARCHES, HIDDEN];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const SINCE = / · added since \w+ \d+, 2026/;
  const set = (key, value) => page.evaluate(([key, value]) => value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value), [key, value]);
  const get = key => page.evaluate(key => localStorage.getItem(key), key);
  const count = page.locator('.discover-count');
  const countText = async () => (await count.innerText()).trim();
  /** The count row without the date, which depends on the locale. */
  const waitCount = async (text, since = false) => {
    for (let i = 0; i < 60; i += 1) {
      const now = await countText();
      if (now.replace(SINCE, '') === text && SINCE.test(now) === since) return;
      await page.waitForTimeout(50);
    }
    throw Error(`Count is "${await countText()}", expected "${text}"${since ? ' with the seen date' : ''}`);
  };
  const focused = () => page.evaluate(() => { const el = document.activeElement; return el?.getAttribute('aria-label') || el?.textContent?.trim() || el?.tagName || ''; });
  const waitFocused = async name => {
    for (let i = 0; i < 40; i += 1) { if (await focused() === name) return; await page.waitForTimeout(50); }
    throw Error(`Focus is on "${await focused()}", expected "${name}"`);
  };
  const toolbar = page.locator('.discover-toolbar');
  const newGames = toolbar.getByRole('button', { name: 'New games', exact: true });
  const mark = page.getByRole('button', { name: 'Mark all as seen' });
  const sort = page.getByLabel('Sort by');
  const chips = page.locator('[data-filter-chip]');
  const clearAll = page.locator('.discover-chips').getByRole('button', { name: 'Clear all' });
  // The last one: a closed message fades out.
  const undo = page.getByRole('button', { name: 'Undo', exact: true }).last();
  const state = page.locator('.discover-state');
  const shown = () => page.evaluate(() => [...document.querySelectorAll('[data-discover-key]')].map(el => el.dataset.discoverKey));
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => {});
  }, action);
  const modality = value => page.evaluate(async value => { const url = '/src/utils/inputModality.ts'; (await import(url)).setInputModality(value); }, value);
  const dismissToasts = () => page.evaluate(async () => {
    const url = '/src/utils/toast.ts';
    const { toasts, dismissToast } = await import(url);
    for (const toast of [...toasts]) dismissToast(toast.id);
  });
  const ready = async () => { await count.filter({ hasText: /game/ }).waitFor(); await page.waitForTimeout(150); };
  const reload = async () => { await page.reload(); await ready(); };
  const open = async (view = null, others = {}) => {
    for (const key of [SEEN, `${SEEN}-fail`, CATALOG, SEARCHES, HIDDEN]) await set(key, others[key] ?? null);
    await set(VIEW, view ? JSON.stringify({ version: 1, ...view }) : null);
    await page.goto(new URL('/#/discover', url).toString());
    await reload();
  };
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const key of ['wlib-interface-scale', 'wlib-tv-mode', 'wlib-theme']) await set(key, null);
    await set('wlib-mock-games', '[]');

    // Off at first; on shows only the new games, with a chip and the seen date.
    await open();
    await waitCount('240 games');
    check(await newGames.getAttribute('aria-pressed') === 'false' && await mark.count() === 0, 'New games is on at the start');
    await newGames.click();
    await waitCount('13 games', true);
    check(await newGames.getAttribute('aria-pressed') === 'true' && await focused() === 'New games', 'The button is not pressed or loses focus');
    check((await chips.allInnerTexts()).join().trim() === 'New games', `Chips: ${await chips.allInnerTexts()}`);
    check(await page.getByRole('button', { name: 'Filters, 1 active' }).count() === 1, 'New games does not count as a filter');
    check((await shown()).length === 13, 'Not every new game shows');
    check(await page.locator('.discover-age .tabler-icon-calendar-plus').count() === 0, 'The latest update shows the added date');
    await newGames.click();
    await waitCount('240 games');

    // With a second filter; the chip and Clear all.
    await newGames.click();
    await page.getByRole('button', { name: /^Ongoing/ }).first().click();
    const both = Number((await (async () => { await page.waitForTimeout(300); return countText(); })()).split(' ')[0]);
    check(both > 0 && both < 13, `Two filters show ${both} games`);
    await page.getByRole('button', { name: 'Remove filter: New games' }).click();
    await waitCount('60 games');
    await waitFocused('Remove filter: status Ongoing');
    await newGames.click();
    await waitCount(`${both} ${both === 1 ? 'game' : 'games'}`, true);
    await clearAll.click();
    await waitCount('240 games');
    await waitFocused('Filters');
    check(await newGames.getAttribute('aria-pressed') === 'false', 'Clear all keeps New games');

    // Recently added: the order, the date on the card, its title and its name.
    await sort.selectOption({ label: 'Recently added' });
    await page.locator('.discover-age .tabler-icon-calendar-plus').first().waitFor();
    const order = await page.evaluate(async () => {
      const url = '/src/services/api.ts';
      return (await (await import(url)).api.searchDiscover({ sort: 'added' })).games.map(game => game.added_at);
    });
    check(order.every((date, index) => index === 0 || date <= order[index - 1]) && order[0] > order.at(-1), 'Recently added is not in order');
    const first = page.locator('[data-discover-key]').first();
    check(/^Added to the catalog 2026-10-26$/.test(await first.locator('.discover-age').getAttribute('title')), `Title: ${await first.locator('.discover-age').getAttribute('title')}`);
    check(/\. Added (today|\d+ \w+ ago)\. /.test(await first.getAttribute('aria-label')), `Name: ${await first.getAttribute('aria-label')}`);
    await sort.selectOption('updated');
    await page.waitForFunction(() => !document.querySelector('.discover-age .tabler-icon-calendar-plus'));

    // Mark all with a second filter: all 13 are seen, and Undo brings them back.
    await newGames.click();
    await page.getByRole('button', { name: /^Ongoing/ }).first().click();
    await waitCount(`${both} ${both === 1 ? 'game' : 'games'}`, true);
    check(await mark.getAttribute('aria-disabled') === 'false', 'Mark all as seen is off with new games');
    await mark.click();
    await page.getByText('All new games are marked as seen (13 games).').waitFor();
    await waitCount('0 games', true);
    await waitFocused('Mark all as seen');
    check(await get(SEEN) === '2026-10-26T06:00:22Z', `Stored: ${await get(SEEN)}`);
    check(/No games match your filters/.test(await state.innerText()) && /Ongoing, New games/.test(await state.innerText()), `Two filters: ${await state.innerText()}`);
    await page.getByRole('button', { name: 'Remove filter: status Ongoing' }).click();
    await page.getByText('No new games', { exact: true }).waitFor();
    check(/New ones appear here after a catalog update\./.test(await state.innerText()), `Nothing new: ${await state.innerText()}`);
    // Nothing new: the action does nothing, and says why.
    check(await mark.getAttribute('aria-disabled') === 'true' && await mark.getAttribute('title') === 'The catalog has no new games', 'Mark all as seen is on without new games');
    const stored = await get(SEEN);
    await mark.click({ force: true });
    await page.waitForTimeout(150);
    check(await get(SEEN) === stored, 'An unavailable action does something');
    await undo.click();
    await waitCount('13 games', true);
    check(await get(SEEN) === '', `Undo stores ${await get(SEEN)}`);
    await waitFocused('Mark all as seen');

    // Undo after leaving the page and coming back.
    await mark.click();
    await waitCount('0 games', true);
    await page.getByRole('link', { name: 'Downloads' }).click();
    await page.locator('main h2').filter({ hasText: 'Downloads' }).waitFor();
    await page.getByRole('link', { name: 'Discover' }).click();
    await waitCount('0 games', true);
    await undo.click();
    await waitCount('13 games', true);

    // A failed save, and a failed Undo.
    await dismissToasts();
    await set(`${SEEN}-fail`, '1');
    await mark.click();
    await page.getByText('Could not mark the games as seen.').waitFor();
    check(await page.getByText('database is locked').count() === 0, 'A database message shows');
    await waitCount('13 games', true);
    check(await mark.getAttribute('aria-disabled') === 'false' && await focused() === 'Mark all as seen', 'After a failed save the button is off or loses focus');
    await set(`${SEEN}-fail`, null);
    await dismissToasts();
    await mark.click();
    await waitCount('0 games', true);
    await set(`${SEEN}-fail`, '1');
    await undo.click();
    await page.getByText('Could not bring back the new games.').waitFor();
    await waitCount('0 games', true);
    await set(`${SEEN}-fail`, null);
    await dismissToasts();

    // Looking does not mark: leave and come back, and restart.
    await open({ newOnly: true });
    await waitCount('13 games', true);
    await page.getByRole('link', { name: 'Downloads' }).click();
    await page.locator('main h2').filter({ hasText: 'Downloads' }).waitFor();
    await page.getByRole('link', { name: 'Discover' }).click();
    await waitCount('13 games', true);
    await reload();
    await waitCount('13 games', true);
    check(await get(SEEN) === null, 'A visit marks the games');

    // A newer catalog installs while the page shows the older one: its games stay new.
    await set(CATALOG, 'newer');
    await mark.click();
    await waitCount('3 games', true);
    check(await get(SEEN) === '2026-10-26T06:00:22Z' && await mark.getAttribute('aria-disabled') === 'false', 'The games of the newer catalog are marked');
    await dismissToasts();

    // The Hidden list: hidden new games do not show, and do not count in the message.
    const hide = await page.evaluate(async () => {
      const url = '/src/services/api.ts';
      const { api } = await import(url);
      const game = (await api.searchDiscover({ new_only: true })).games[0];
      await api.hideInDiscover('game', game.key);
      return game.key;
    });
    await reload();
    await waitCount('2 games · 1 hidden', true);
    check(!(await shown()).includes(hide), 'A hidden new game shows');
    await mark.click();
    await page.getByText('All new games are marked as seen (2 games).').waitFor();
    await dismissToasts();

    // A saved search keeps the filter, and uses the seen date of the moment.
    await open();
    await newGames.click();
    await page.getByRole('button', { name: 'VNDB', exact: true }).first().click();
    await page.getByRole('button', { name: 'Save search' }).click();
    await page.keyboard.type('New VNs');
    await page.keyboard.press('Enter');
    const pill = page.locator('.discover-saved-searches').getByRole('button', { name: /New VNs/ }).first();
    await pill.waitFor();
    check(JSON.parse(await get(SEARCHES)).searches[0].filters.newOnly === true, `Saved: ${await get(SEARCHES)}`);
    await mark.click();
    await waitCount('0 games', true);
    await clearAll.click();
    await waitCount('240 games');
    await set(CATALOG, 'newer');
    await pill.click();
    await page.waitForFunction(() => /^[1-3] games? /.test(document.querySelector('.discover-count').textContent.trim()))
      .catch(async () => { throw Error(`The saved search after an update: ${await countText()}`); });
    check(await newGames.getAttribute('aria-pressed') === 'true', 'The saved search loses New games');
    await dismissToasts();

    // A catalog without dates: no control, all games, and the stored values stay.
    await open({ newOnly: true, sort: 'added' }, { [CATALOG]: 'no-dates' });
    await waitCount('240 games');
    check(await newGames.count() === 0 && await mark.count() === 0 && await chips.count() === 0, 'A control shows without dates');
    check(await sort.inputValue() === 'updated' && !(await sort.locator('option').allInnerTexts()).includes('Recently added'), 'The sort shows without dates');
    check(await page.getByRole('button', { name: 'Filters', exact: true }).count() === 1 && await page.getByRole('button', { name: 'Save search' }).count() === 0, 'The unusable filter counts');
    const kept = JSON.parse(await get(VIEW));
    check(kept.newOnly === true && kept.sort === 'added', `The stored view changed: ${await get(VIEW)}`);
    await set(CATALOG, null);
    await reload();
    await waitCount('13 games', true);
    check(await sort.inputValue() === 'added', 'The stored sort does not come back');

    // Keyboard only.
    await open();
    await newGames.focus();
    await page.keyboard.press('Enter');
    await waitCount('13 games', true);
    await mark.focus();
    await page.keyboard.press('Enter');
    await waitCount('0 games', true);
    await waitFocused('Mark all as seen');
    check(await count.getAttribute('aria-live') === 'polite', 'The change is not announced');
    await undo.focus();
    await page.keyboard.press('Enter');
    await waitCount('13 games', true);
    await waitFocused('Mark all as seen');

    // Controller: along the toolbar, down to the button, A marks, and A on Undo.
    await open();
    await modality('controller');
    await sort.focus();
    await dispatch({ type: 'move', direction: 'right' });
    await waitFocused('New games');
    await dispatch({ type: 'activate' });
    await waitCount('13 games', true);
    await dispatch({ type: 'move', direction: 'right' });
    await dispatch({ type: 'move', direction: 'down' });
    await waitFocused('Mark all as seen');
    await dispatch({ type: 'activate' });
    await waitCount('0 games', true);
    await waitFocused('Mark all as seen');
    await undo.focus();
    await dispatch({ type: 'activate' });
    await waitCount('13 games', true);
    await waitFocused('Mark all as seen');
    await modality('pointer');
    await dismissToasts();

    // Both themes, 150 %, a narrow window and TV mode: all of it fits and reads well.
    const fits = locator => locator.evaluateAll(all => all.length > 0 && all.every(el => { const r = el.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth + 1 && (el.querySelector('.discover-filter-count') || el.scrollWidth <= el.clientWidth + 1); }));
    for (const [theme, scale, width, tv] of [['dark', '100', 1280, false], ['light', '100', 1280, false], ['dark', '150', 1280, false], ['light', '150', 1280, false], ['light', '100', 420, false], ['dark', '100', 1280, true]]) {
      const name = `${theme}, ${scale}%, ${width} px${tv ? ', TV' : ''}`;
      await page.setViewportSize({ width, height: 800 });
      for (const [key, value] of [['wlib-theme', theme], ['wlib-interface-scale', scale], ['wlib-tv-mode', tv ? 'on' : 'off']]) await set(key, value);
      await open({ newOnly: true, sort: 'added' }, { [HIDDEN]: JSON.stringify({ games: [], developers: ['Studio F'], tags: [] }) });
      check(await fits(page.locator('.discover-toolbar-btn, .discover-count-btn, .discover-count')), `The rows do not fit (${name})`);
      await mark.click();
      await page.getByText(/^All new games are marked as seen/).waitFor();
      await waitFocused('Mark all as seen');
      check(await mark.evaluate(el => getComputedStyle(el).borderStyle) === 'dashed', `The unavailable button shows by color alone (${name})`);
      await undo.click();
      await page.locator('.discover-age .tabler-icon-calendar-plus').first().waitFor();
      check(await fits(page.locator('.discover-age')), `The added date is cut (${name})`);
    }
    check(!errors.length, `Page errors: ${errors.join(' | ')}`);
    return 'PASS: Discover new games';
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
    await page.reload();
  }
}
