// SPDX-License-Identifier: GPL-3.0-or-later
// Discover Hidden list: hide and unhide from the card menu and the preview,
// Undo, "Show hidden", hidden tags in the filter pane, and the Hidden list
// window, by pointer, keyboard and controller, in both themes and at 150 %.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/discover_hidden_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const HIDDEN = 'wlib-mock-discover-hidden';
  const keys = ['wlib-mock-games', 'wlib-interface-scale', 'discover.view', HIDDEN, `${HIDDEN}-fail`, 'wlib-theme'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const menu = page.getByRole('menu', { name: /^Actions for / });
  const itemsOf = () => menu.getByRole('menuitem').allInnerTexts().then(items => items.map(item => item.trim()));
  const pick = name => menu.getByRole('menuitem', { name }).click();
  const countText = () => page.locator('.discover-count').innerText();
  const waitCount = text => page.waitForFunction(text => document.querySelector('.discover-count')?.textContent.trim() === text, text)
    .catch(async () => { throw Error(`Count is "${await countText()}", expected "${text}"`); });
  const stored = () => page.evaluate(key => JSON.parse(localStorage.getItem(key) || 'null') ?? { games: [], developers: [], tags: [] }, HIDDEN);
  const undo = () => page.getByRole('button', { name: 'Undo', exact: true }).last().click();
  const keysShown = () => page.evaluate(() => [...document.querySelectorAll('[data-discover-key]')].map(el => el.dataset.discoverKey));
  const card = key => page.locator(`[data-discover-key="${key}"]`);
  const focusedKey = () => page.evaluate(() => document.activeElement?.closest('[data-discover-key]')?.dataset.discoverKey ?? '');
  const waitFocus = key => page.waitForFunction(key => document.activeElement?.closest('[data-discover-key]')?.dataset.discoverKey === key, key)
    .catch(async () => { throw Error(`Focus is on "${await focusedKey()}", expected ${key}`); });
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => { window.__backCalled = true; });
  }, action);
  const dismissToasts = async () => {
    await page.evaluate(async () => {
      const url = '/src/utils/toast.ts';
      const { toasts, dismissToast } = await import(url);
      for (const toast of [...toasts]) dismissToast(toast.id);
    });
  };
  const openMenu = async key => {
    await card(key).evaluate(el => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(150);
    await card(key).click({ button: 'right' });
    await menu.waitFor();
  };
  const open = async (hidden = null) => {
    await page.evaluate(([key, hidden]) => {
      if (hidden) localStorage.setItem(key, JSON.stringify(hidden)); else localStorage.removeItem(key);
      localStorage.removeItem('discover.view');
    }, [HIDDEN, hidden]);
    await page.goto(new URL('/#/discover', url).toString()); await page.reload();
    await page.locator('.discover-count').filter({ hasText: /games?/ }).waitFor();
    await page.waitForTimeout(150);
  };
  const preview = page.getByRole('dialog').filter({ has: page.locator('#discover-game-title') });
  const list = page.getByRole('dialog', { name: 'Hidden list' });
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.evaluate(() => { localStorage.setItem('wlib-mock-games', '[]'); localStorage.removeItem('wlib-interface-scale'); });
    await open();
    await waitCount('240 games');
    check(await page.getByRole('button', { name: 'Show hidden' }).count() === 0, 'Show hidden shows without a hidden match');

    // Pointer: hide a game, focus the card in its place, then Undo.
    const start = await keysShown();
    await openMenu(start[1]);
    const items = await itemsOf();
    check(items.at(-2) === 'Hide this game' && /^Hide developer “Studio .”$/.test(items.at(-1)), `Hide items are last: ${items}`);
    check(await menu.locator('[role="separator"] + [data-menu-item="hide-game"]').count() === 1, 'A separator is above Hide this game');
    await pick('Hide this game');
    await waitCount('239 games · 1 hidden');
    await page.getByText(/ is hidden in Discover\.$/).waitFor();
    check(!(await keysShown()).includes(start[1]), 'The hidden card leaves');
    await waitFocus(start[2]);
    // It stays hidden after a restart, and Clear filters does not bring it back.
    await page.reload();
    await waitCount('239 games · 1 hidden');
    await page.getByRole('button', { name: 'Hide library games' }).click();
    await page.getByRole('button', { name: 'Clear all' }).last().click();
    await waitCount('239 games · 1 hidden');
    await openMenu(start[0]);
    await pick('Hide this game');
    await waitCount('238 games · 2 hidden');
    await undo();
    await waitCount('239 games · 1 hidden');
    check((await stored()).games.length === 1, 'Undo removes only its own entry');

    // A developer: the message has the number of games; Undo keeps the game entry.
    await open();
    await openMenu(start[1]);
    await pick('Hide this game');
    await waitCount('239 games · 1 hidden');
    await page.getByRole('button', { name: 'Show hidden' }).click();
    await waitCount('240 games · 1 hidden');
    check(await page.getByRole('button', { name: 'Show hidden' }).getAttribute('aria-pressed') === 'true', 'Show hidden is on');
    check(/Hidden: this game/.test(await card(start[1]).getAttribute('aria-label')), 'The shown hidden card names its reason');
    await card(start[1]).getByText('Hidden: this game').waitFor();
    await openMenu(start[1]);
    check((await itemsOf()).at(-2) === 'Unhide this game', `Items of a hidden game: ${await itemsOf()}`);
    await pick(/^Hide developer/);
    await page.getByText(/^Developer “Studio .” is hidden in Discover \(\d+ games\)\.$/).waitFor();
    await openMenu(start[1]);
    const two = (await itemsOf()).slice(-2);
    check(two[0] === 'Unhide this game' && /^Unhide developer “Studio .”$/.test(two[1]), `Two reasons: ${two}`);
    await pick(/^Unhide developer/);
    await waitCount('240 games · 1 hidden');
    await dismissToasts();
    // Off again after a restart.
    await page.reload();
    await waitCount('239 games · 1 hidden');

    // Every match is hidden: say so and offer Show hidden.
    const alone = await page.evaluate(async () => {
      const url = '/src/services/api.ts';
      const { api } = await import(url);
      const game = (await api.searchDiscover({ search: '151' })).games[0];
      await api.hideInDiscover('game', game.key);
      return game.title;
    });
    await page.getByLabel('Search the catalog').fill(alone);
    await page.getByText('1 hidden game matches.').waitFor();
    await page.locator('.discover-state-actions').getByRole('button', { name: 'Show hidden' }).click();
    await waitCount('1 game · 1 hidden');
    check(await page.evaluate(() => document.activeElement?.textContent.trim()) === 'Show hidden', 'Focus goes to the Show hidden toggle');
    await page.getByRole('button', { name: 'Show hidden' }).click();
    await page.getByLabel('Search the catalog').fill('');

    // Controller: Menu, down to the end, A hides, and the next card has focus.
    await open();
    const modality = value => page.evaluate(async value => {
      const url = '/src/utils/inputModality.ts';
      (await import(url)).setInputModality(value);
    }, value);
    await modality('controller');
    await card(start[3]).focus();
    await dispatch({ type: 'menu' });
    await menu.waitFor();
    await dispatch({ type: 'move', direction: 'up' });
    await dispatch({ type: 'move', direction: 'down' });
    for (let i = 0; i < 12 && await page.evaluate(() => document.activeElement?.dataset.menuItem) !== 'hide-game'; i += 1) await dispatch({ type: 'move', direction: 'down' });
    check(await page.evaluate(() => document.activeElement?.dataset.menuItem) === 'hide-game', 'The controller reaches Hide this game');
    await dispatch({ type: 'activate' });
    await waitCount('239 games · 1 hidden');
    await waitFocus(start[4]);
    await page.waitForTimeout(300);
    check(await focusedKey() === start[4], 'The Undo message takes the focus of the next card');
    await modality('pointer');

    // A write that fails keeps the results.
    await page.evaluate(key => localStorage.setItem(key, '1'), `${HIDDEN}-fail`);
    await openMenu(start[4]);
    await pick('Hide this game');
    await page.getByRole('alert').filter({ hasText: 'database is locked' }).waitFor();
    check(await countText() === '239 games · 1 hidden', 'A failed hide changes the results');
    await page.evaluate(key => localStorage.removeItem(key), `${HIDDEN}-fail`);
    await dismissToasts();

    // The preview's Hide… menu shows above the dialog; Esc and B close only it.
    await open();
    await card(start[0]).click();
    await preview.waitFor();
    const hideButton = preview.getByRole('button', { name: 'Hide…' });
    await hideButton.focus(); await page.keyboard.press('Enter');
    await menu.waitFor();
    const above = () => menu.evaluate(el => { const r = el.getBoundingClientRect(); return el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)); });
    check(await above(), 'The menu shows above the preview');
    check((await itemsOf())[0] === 'Hide this game' && /^Hide developer/.test((await itemsOf())[1]), `Preview hide items: ${await itemsOf()}`);
    await page.keyboard.press('Escape');
    check(await menu.count() === 0 && await preview.count() === 1, 'Esc closes only the menu');
    check(await hideButton.evaluate(el => document.activeElement === el), 'Esc returns focus to Hide…');
    await dispatch({ type: 'activate' });
    await menu.waitFor();
    await dispatch({ type: 'move', direction: 'down' });
    check(await page.evaluate(() => document.activeElement?.dataset.menuItem) === 'hide-developer', 'The controller moves inside the menu above the preview');
    await dispatch({ type: 'back' });
    check(await menu.count() === 0 && await preview.count() === 1, 'B closes only the menu');
    await dispatch({ type: 'activate' });
    await menu.waitFor();
    await page.keyboard.press('Enter');
    await preview.waitFor({ state: 'detached' });
    await waitCount('239 games · 1 hidden');
    await waitFocus(start[1]);
    await dismissToasts();

    // A thread tag: one Tab stop, arrow keys, and Hide tag removes its filter.
    await open();
    const tag = await page.evaluate(async () => {
      const url = '/src/services/api.ts';
      const { api } = await import(url);
      const tags = (await api.getDiscoverFilters()).tags;
      const first = (await api.getDiscoverGame(document.querySelector('[data-discover-key]').dataset.discoverKey)).game;
      return { name: first.tags[1], count: tags.find(item => item.name === first.tags[1]).count };
    });
    const tagFilter = page.getByRole('searchbox', { name: 'Search all tags' });
    await tagFilter.fill(tag.name);
    await page.locator('#discover-filter-tag-list .filter-pill-main').first().click();
    await tagFilter.fill('');
    await page.getByRole('button', { name: `Remove filter: tag ${tag.name}` }).waitFor();
    const tagged = (await keysShown())[0];
    await card(tagged).click();
    await preview.waitFor();
    const tags = preview.locator('[data-discover-tag]');
    check(await preview.locator('[data-discover-tag][tabindex="0"]').count() === 1, 'The tag list is one Tab stop');
    await tags.first().focus();
    for (let i = 0; i < 40 && (await page.evaluate(() => document.activeElement.textContent.trim())) !== tag.name; i += 1) await page.keyboard.press('ArrowRight');
    await page.keyboard.press('Shift+F10');
    await menu.waitFor();
    check(await above() && (await itemsOf()).join() === 'Not in your library,Search in Discover,Set color…,Hide tag', `Tag menu: ${await itemsOf()}`);
    await page.keyboard.press('End');
    await page.keyboard.press('Enter');
    await preview.waitFor({ state: 'detached' });
    await page.getByText(`Tag “${tag.name}” is hidden in Discover (${tag.count} games).`).waitFor();
    await waitCount(`${240 - tag.count} games · ${tag.count} hidden`);
    check(await page.getByRole('button', { name: /^Remove filter:/ }).count() === 0, 'The filter of a hidden tag is removed');
    await dismissToasts();

    // The filter pane marks the tag; choosing it opens the Hidden list.
    check(!(await page.locator('#discover-filter-tag-list .filter-pill-label').allInnerTexts()).includes(tag.name), 'A hidden tag is not in the short list');
    await tagFilter.fill(tag.name);
    const pill = page.locator('#discover-filter-tag-list .filter-pill--hidden');
    check(await pill.count() === 1 && /, hidden/.test(await pill.locator('button').first().textContent()), 'The pill says hidden');
    check(await pill.locator('[data-filter-exclude]').count() === 0, 'A hidden tag has no exclude button');
    await pill.locator('button').first().click({ modifiers: ['Alt'] });
    await list.waitFor();
    check(await list.getByRole('tab', { selected: true }).innerText().then(text => /^Tags\s*1$/.test(text.trim())), 'The Tags tab is open with its count');
    check(await page.getByRole('button', { name: /^Remove filter:/ }).count() === 0, 'A hidden tag adds no filter');
    await list.getByRole('button', { name: `Remove ${tag.name} from the Hidden list` }).click();
    await list.getByText(/^No hidden tags\./).waitFor();
    await page.keyboard.press('Escape');
    await list.waitFor({ state: 'detached' });
    await waitCount('240 games');
    await undo();
    await waitCount(`${240 - tag.count} games · ${tag.count} hidden`);
    await dismissToasts();

    // The window by keyboard: empty text, tabs, search, hide a result, remove it.
    await open();
    await page.getByRole('button', { name: 'Hidden list' }).focus();
    await page.keyboard.press('Enter');
    await list.waitFor();
    await list.getByText(/^No hidden games\. To hide a game/).waitFor();
    await page.keyboard.press('ArrowRight');
    check(await page.evaluate(() => document.activeElement.id) === 'hidden-tab-developer', 'ArrowRight selects Developers');
    await page.keyboard.press('Tab');
    await page.keyboard.type('studio b');
    const hideB = list.getByRole('button', { name: 'Hide Studio B', exact: true });
    await hideB.waitFor();
    await hideB.focus(); await page.keyboard.press('Enter');
    await list.getByRole('button', { name: 'Studio B is hidden' }).waitFor();
    check(await page.evaluate(() => document.activeElement.getAttribute('aria-label')) === 'Studio B is hidden', 'The result keeps focus and is marked');
    await page.keyboard.press('Enter');
    check((await stored()).developers.length === 1, 'A hidden result is not added again');
    await list.getByRole('searchbox').fill('');
    await list.getByRole('button', { name: 'Remove Studio B from the Hidden list' }).focus();
    await page.keyboard.press('Enter');
    await list.getByText(/^No hidden developers\./).waitFor();
    check((await stored()).developers.length === 0, 'Remove takes the developer off the list');
    check(await list.evaluate(el => el.contains(document.activeElement)), 'Focus stays in the window');
    // Controller X takes back the removal: the message is outside the window.
    await dispatch({ type: 'play' });
    await list.getByRole('button', { name: 'Remove Studio B from the Hidden list' }).waitFor();
    // A double-click hides one developer: no other row moves under the pointer.
    await list.getByRole('searchbox').fill('studio');
    const hideFirst = list.getByRole('button', { name: /^Hide Studio/ }).first();
    await hideFirst.waitFor();
    await hideFirst.dblclick();
    await page.waitForTimeout(300);
    check((await stored()).developers.length === 2, 'A double-click hides one developer');
    // A double-click removes one entry.
    await list.getByRole('searchbox').fill('');
    await list.getByRole('button', { name: /^Remove Studio/ }).first().dblclick();
    await page.waitForTimeout(300);
    check((await stored()).developers.length === 1, 'A double-click removes one entry');
    // Controller: LB and RB change the tab, B closes the window.
    await dispatch({ type: 'nextTab' });
    await page.waitForFunction(() => document.activeElement?.id === 'hidden-tab-tag');
    await dispatch({ type: 'back' });
    await list.waitFor({ state: 'detached' });
    check(await page.evaluate(() => document.activeElement?.textContent.trim()) === 'Hidden list', 'Focus returns to the Hidden list button');
    check(!(await page.evaluate(() => window.__backCalled)), 'B did not go back a page');
    await dismissToasts();

    // Failing answers. `fail(name, times)` makes the next calls of one method fail.
    const fail = (name, times, match = {}) => page.evaluate(async ([name, times, match]) => {
      const url = '/src/services/api.ts';
      const { api } = await import(url);
      const real = api[name].bind(api);
      api[name] = async (...args) => {
        if (times > 0 && Object.entries(match).every(([key, value]) => args[0]?.[key] === value)) {
          times -= 1;
          await new Promise(resolve => setTimeout(resolve, 300));
          return { success: false, error: 'database is locked' };
        }
        return real(...args);
      };
    }, [name, times, match]);
    // The first read of the list fails: a hide still updates the page.
    await open();
    await page.goto(new URL('/#/downloads', url).toString()); await page.reload();
    await page.locator('main h2').filter({ hasText: 'Downloads' }).waitFor();
    await fail('getDiscoverHidden', 1);
    await page.getByRole('link', { name: 'Discover' }).click();
    await page.locator('.discover-count').waitFor();
    await waitCount('240 games');
    await page.waitForTimeout(500);
    await openMenu((await keysShown())[1]);
    await pick('Hide this game');
    await waitCount('239 games · 1 hidden');
    await dismissToasts();
    // The next page fails while a game gets hidden: the card still leaves.
    await open();
    await fail('searchDiscover', 1, { offset: 120 });
    const early = (await keysShown())[1];
    await page.evaluate(async key => {
      const composable = '/src/composables/useDiscoverHidden.ts';
      const { useDiscoverHidden } = await import(composable);
      const scroller = document.querySelector('.discover-cards').closest('.overflow-y-auto');
      scroller.scrollTop = scroller.scrollHeight;
      await new Promise(resolve => setTimeout(resolve, 100));
      await useDiscoverHidden().hide('game', key);
    }, early);
    await waitCount('239 games · 1 hidden');
    await dismissToasts();
    // The reload after a hide fails once: the page loads from the start.
    await open();
    const gone = (await keysShown())[1];
    await fail('searchDiscover', 1);
    await openMenu(gone);
    await pick('Hide this game');
    await waitCount('239 games · 1 hidden');
    check(!(await keysShown()).includes(gone), 'The hidden card leaves after a failed reload');
    await dismissToasts();
    // A failed developer search says so.
    await fail('searchDiscoverDevelopers', 1);
    await page.getByRole('button', { name: 'Hidden list' }).click();
    await list.getByRole('tab', { name: /Developers/ }).click();
    await list.getByRole('searchbox').fill('studio');
    await list.getByText(/^Could not search the catalog/).waitFor();
    await list.getByRole('searchbox').fill('studio b');
    await hideB.waitFor();
    await page.keyboard.press('Escape');
    await list.waitFor({ state: 'detached' });

    // 5,000 games: only nearby rows are in the page, and frames stay short.
    const many = { games: Array.from({ length: 5000 }, (_, i) => ({ title: `Hidden game ${i + 1}`, ids: [`f95:${900000 + i}`] })), developers: [], tags: [] };
    await open(many);
    await page.getByRole('button', { name: 'Hidden list' }).click();
    await list.getByText('Hidden game 5000', { exact: true }).waitFor();
    const scroll = await list.getByTestId('hidden-rows').evaluate(async el => {
      let most = 0, slowest = 0, last = performance.now(), blank = 0;
      for (let step = 1; step <= 120; step += 1) {
        el.scrollTop = (el.scrollHeight - el.clientHeight) * step / 120;
        await new Promise(requestAnimationFrame);
        const now = performance.now();
        slowest = Math.max(slowest, now - last); last = now;
        most = Math.max(most, el.querySelectorAll('[data-hidden-row]').length);
        const box = el.getBoundingClientRect();
        if (!document.elementFromPoint(box.left + 60, box.top + box.height / 2)?.closest('[data-hidden-row]')) blank += 1;
      }
      return { most, slowest: Math.round(slowest), blank, end: el.querySelector('[data-hidden-row="entry:f95:900000"]') !== null };
    });
    check(scroll.most < 60 && scroll.end, `Rows in the page: ${JSON.stringify(scroll)}`);
    check(scroll.slowest < 100, `Scrolling is not smooth: ${JSON.stringify(scroll)}`);
    await list.getByRole('searchbox').fill('game 4999');
    await page.waitForFunction(() => document.querySelectorAll('[data-hidden-row]').length === 1);
    await page.keyboard.press('Escape');

    // Both themes and 150 %: the count row, the card label and the window fit.
    for (const [theme, scale] of [['dark', '150'], ['light', '150'], ['light', '100']]) {
      await page.evaluate(([theme, scale]) => { localStorage.setItem('wlib-theme', theme); localStorage.setItem('wlib-interface-scale', scale); }, [theme, scale]);
      await open({ games: [], developers: ['Studio A', 'Studio B'], tags: ['netorare'] });
      await page.getByRole('button', { name: 'Show hidden' }).click();
      await page.locator('.discover-hidden-label').first().waitFor();
      const fits = await page.evaluate(() => {
        const inside = el => { const r = el.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth + 1; };
        const label = document.querySelector('.discover-hidden-label'), cover = label.closest('.discover-card-cover');
        const l = label.getBoundingClientRect(), c = cover.getBoundingClientRect();
        return [...document.querySelectorAll('.discover-count-btn')].every(inside) && l.left >= c.left && l.right <= c.right && l.bottom <= c.bottom;
      });
      check(fits, `The count row or the hidden label does not fit (${theme}, ${scale}%)`);
      const text = await page.locator('.discover-card--hidden .discover-card-text p').first().evaluate(el => {
        let opacity = 1;
        for (let node = el; node; node = node.parentElement) opacity *= Number(getComputedStyle(node).opacity);
        return opacity;
      });
      check(text === 1, `A hidden card fades its text (${theme})`);
      await page.getByRole('button', { name: 'Hidden list' }).click();
      await list.waitFor();
      await list.getByRole('tab', { name: /Developers/ }).click();
      check(await list.evaluate(el => { const r = el.getBoundingClientRect(); return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight; }), `The window fits (${theme}, ${scale}%)`);
      check(await list.locator('[data-hidden-row]').count() === 2, `Rows at ${scale}%`);
      await page.keyboard.press('Escape');
      await list.waitFor({ state: 'detached' });
    }
    check(!errors.length, `Page errors: ${errors.join(' | ')}`);
    return `PASS: Discover Hidden list (5,000 entries: ${JSON.stringify(scroll)})`;
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
    await page.reload();
  }
}
