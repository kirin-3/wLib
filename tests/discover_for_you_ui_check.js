// SPDX-License-Identifier: GPL-3.0-or-later
// The "For you" sort of Discover: reasons, paging, the order that holds while
// the user browses, the user's games left out, too little data, and the "Your
// taste" window, by pointer, keyboard and controller, in both themes, at 150 %
// and in TV mode. Run against the Vite mock app with
// playwright-cli run-code --filename tests/discover_for_you_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const TASTE = 'wlib-mock-discover-taste', HIDDEN = 'wlib-mock-discover-hidden';
  const keys = ['wlib-mock-games', 'wlib-interface-scale', 'discover.view', TASTE, `${TASTE}-fail`, `${TASTE}-few`, HIDDEN, 'wlib-mock-discover-searches', 'wlib-theme', 'wlib-tv-mode'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const countText = () => page.locator('.discover-count').innerText();
  const waitCount = text => page.waitForFunction(text => document.querySelector('.discover-count')?.textContent.trim() === text, text)
    .catch(async () => { throw Error(`Count is "${await countText()}", expected "${text}"`); });
  const stored = () => page.evaluate(key => JSON.parse(localStorage.getItem(key) || 'null') ?? { boost: [], ignore: [] }, TASTE);
  const card = key => page.locator(`[data-discover-key="${key}"]`);
  const sort = page.getByLabel('Sort by');
  const hideLibrary = page.getByRole('button', { name: 'Hide library games', exact: true });
  const taste = page.getByRole('dialog', { name: 'Your taste' });
  const tasteButton = page.locator('.discover-count-actions').getByRole('button', { name: 'Your taste' });
  const tile = tag => taste.locator(`[data-taste-tag="${tag.replace(/[^a-z0-9]/g, '')}"]`);
  const tileNames = () => taste.locator('.taste-tile-name').allInnerTexts();
  const boost = tag => taste.getByRole('button', { name: `Boost ${tag}`, exact: true });
  const ignore = tag => taste.getByRole('button', { name: `Ignore ${tag}`, exact: true });
  const reasons = () => page.locator('.discover-card-reason').allInnerTexts();
  const focused = () => page.evaluate(() => (document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent || '').trim());
  const waitFocused = name => page.waitForFunction(name => (document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent || '').trim() === name, name)
    .catch(async () => { throw Error(`Focus is on "${await focused()}", expected "${name}"`); });
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => { window.__backCalled = true; });
  }, action);
  const dismissToasts = () => page.evaluate(async () => {
    const url = '/src/utils/toast.ts';
    const { toasts, dismissToast } = await import(url);
    for (const toast of [...toasts]) dismissToast(toast.id);
  });
  // Every search the page sends, so the check sees the tokens and the loaded cards.
  const watchSearches = () => page.evaluate(async () => {
    const url = '/src/services/api.ts';
    const { api } = await import(url);
    if (window.__searches) { window.__searches.length = 0; return; }
    const log = window.__searches = [];
    const real = api.searchDiscover.bind(api);
    api.searchDiscover = async query => {
      const result = await real(query);
      log.push({ sort: query.sort, offset: query.offset, sent: query.ranking, got: result.ranking, keys: (result.games ?? []).map(game => game.key) });
      return result;
    };
  });
  const searches = () => page.evaluate(() => window.__searches);
  // The loaded cards, also those outside the window of the grid.
  const loaded = () => page.evaluate(async () => {
    const url = '/src/utils/discoverView.ts';
    return (await import(url)).discoverSession.games.map(game => game.key);
  });
  const scrollTo = async (part) => {
    await page.evaluate(part => { const el = document.querySelector('.discover-scroller'); el.scrollTop = el.scrollHeight * part; }, part);
    await page.waitForTimeout(250);
  };
  const waitLoaded = async count => {
    for (let i = 0; i < 40; i += 1) { if ((await loaded()).length === count) return; await page.waitForTimeout(100); }
    throw Error(`${(await loaded()).length} cards are loaded, expected ${count}`);
  };
  const open = async (view = { sort: 'for_you' }, choices = null, few = false) => {
    await page.evaluate(([key, view, choices, few]) => {
      if (choices) localStorage.setItem(key, JSON.stringify(choices)); else localStorage.removeItem(key);
      if (few) localStorage.setItem(`${key}-few`, '1'); else localStorage.removeItem(`${key}-few`);
      localStorage.removeItem(`${key}-fail`);
      localStorage.removeItem('wlib-mock-discover-hidden');
      localStorage.removeItem('wlib-mock-discover-searches');
      localStorage.setItem('discover.view', JSON.stringify({ version: 1, ...view }));
    }, [TASTE, view, choices, few]);
    await page.goto(new URL('/#/discover', url).toString()); await page.reload();
    await page.locator('.discover-count').filter({ hasText: /games?/ }).waitFor();
    await page.waitForTimeout(150);
  };
  const openTaste = async () => { await tasteButton.click(); await taste.locator('[data-taste-tag]').first().waitFor(); };
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    // Two catalog games are in the library.
    await page.evaluate(async () => {
      localStorage.removeItem('wlib-interface-scale');
      const url = '/src/services/api.ts';
      const { api } = await import(url);
      const threads = (await api.searchDiscover({ sort: 'rating' })).games.filter(game => game.f95_id !== null).slice(0, 2);
      localStorage.setItem('wlib-mock-games', JSON.stringify(threads.map((game, index) => ({
        id: index + 1, title: game.title, f95_url: `https://f95zone.to/threads/${game.f95_id}/`, exe_path: `/games/${index}/game.sh`, status: 'Playing',
      }))));
    });

    // Another sort: no reason, no button, and "Hide library games" works.
    await open({ sort: 'updated' });
    await waitCount('240 games');
    check(await page.locator('.discover-card-reason').count() === 0 && await tasteButton.count() === 0, 'For you parts show under another sort');
    const plainHeight = await page.locator('.discover-card').first().evaluate(el => el.offsetHeight);

    // Pick the sort: the user's two games leave, each kind of reason shows.
    await watchSearches();
    await sort.selectOption({ label: 'For you' });
    await waitCount('238 games · without your games');
    const shown = await reasons();
    check(shown.some(text => /^Because you liked /.test(text)) && shown.some(text => /^Because you played /.test(text)), `Reasons: ${shown}`);
    check(shown.some(text => / · /.test(text)), `No tag reason: ${shown}`);
    const reasonCard = page.locator('.discover-card').filter({ hasText: /Because you liked / }).first();
    check(/Because you liked Summertime Saga/.test(await reasonCard.getAttribute('aria-label')), 'The reason is not in the accessible name');
    const long = await page.locator('.discover-card-reason').filter({ hasText: /Because you played / }).first()
      .evaluate(el => ({ title: el.title, text: el.textContent, lines: el.offsetHeight }));
    check(long.title === long.text && long.lines < 24, `A long reason is one line with its title: ${JSON.stringify(long)}`);
    const heights = await page.locator('.discover-card').evaluateAll(cards => [...new Set(cards.map(el => el.offsetHeight))]);
    check(heights.length === 1 && heights[0] > plainHeight, `Card heights: ${heights}, plain ${plainHeight}`);

    // "Hide library games" is on, cannot be changed and keeps its value.
    check(await hideLibrary.getAttribute('aria-pressed') === 'true' && await hideLibrary.getAttribute('aria-disabled') === 'true', 'Hide library games is not shown as on');
    check(/never shows games from your library/.test(await hideLibrary.getAttribute('title')), 'The button does not say why');
    await hideLibrary.click({ force: true });
    check(await page.evaluate(() => JSON.parse(localStorage.getItem('discover.view')).hideLibrary) === false, 'A click changes the choice for the other sorts');

    // A search that finds nothing says that library games are left out.
    const searchField = page.getByRole('textbox', { name: 'Search the catalog' });
    await searchField.fill('no such game at all');
    await page.locator('.discover-state-detail').filter({ hasText: 'leaves out games from your library' }).waitFor();
    await searchField.fill('');
    await waitCount('238 games · without your games');
    await watchSearches();
    await sort.selectOption('title');
    await waitCount('240 games');
    await sort.selectOption('for_you');
    await waitCount('238 games · without your games');
    await page.evaluate(() => window.__searches.splice(0, window.__searches.length - 1));

    // The next page has the same order, and the end has the unmatched games.
    const first = await loaded();
    await scrollTo(1);
    await waitLoaded(238);
    const calls = await searches();
    check(calls[0].sent === undefined && calls.slice(1).every(call => call.sent === calls[0].got && call.got === calls[0].got), `Tokens: ${JSON.stringify(calls.map(({ keys, ...call }) => call))}`);
    const all = await loaded();
    check(new Set(all).size === 238 && first.every((key, index) => all[index] === key), 'Paging changes the order');
    await scrollTo(1);
    check((await reasons()).at(-1) === '', 'An unmatched game has a reason');

    // Wishlist in the middle: that card leaves, the rest keeps its order.
    await scrollTo(0.5);
    const middle = await page.evaluate(() => {
      const box = document.querySelector('.discover-scroller').getBoundingClientRect();
      return [...document.querySelectorAll('[data-discover-key]')].find(el => el.getBoundingClientRect().top > box.top + 150).dataset.discoverKey;
    });
    const before = await loaded();
    await card(middle).focus();
    const top = await page.evaluate(() => document.querySelector('.discover-scroller').scrollTop);
    await card(middle).click({ button: 'right' });
    await page.getByRole('menuitem', { name: /wishlist/i }).click();
    await waitCount('237 games · without your games');
    const after = await loaded();
    check(!after.includes(middle), 'A wishlisted game stays');
    check(after.join() === before.filter(key => key !== middle).join(), 'The wishlist changes the order');
    const next = before[before.indexOf(middle) + 1];
    await page.waitForFunction(key => document.activeElement?.closest('[data-discover-key]')?.dataset.discoverKey === key, next)
      .catch(async () => { throw Error(`Focus after the wishlist: ${await focused()}`); });
    check(Math.abs(await page.evaluate(() => document.querySelector('.discover-scroller').scrollTop) - top) < 60, 'The wishlist moves the page');
    await dismissToasts();

    // Hide in the middle: the same.
    const beforeHide = await loaded();
    await card(next).click({ button: 'right' });
    await page.getByRole('menuitem', { name: 'Hide this game' }).click();
    await waitCount('236 games · without your games · 1 hidden');
    check((await loaded()).join() === beforeHide.filter(key => key !== next).join(), 'A hide changes the order');
    await dismissToasts();

    // Leave and come back: the same order and place.
    const beforeLeave = await loaded();
    const place = await page.evaluate(() => document.querySelector('.discover-scroller').scrollTop);
    await page.getByRole('link', { name: 'Downloads' }).click();
    await page.locator('main h2').filter({ hasText: 'Downloads' }).waitFor();
    await page.getByRole('link', { name: 'Discover' }).click();
    await page.locator('[data-discover-key]').first().waitFor();
    await page.waitForTimeout(400);
    check((await loaded()).join() === beforeLeave.join(), 'Coming back changes the order');
    check(Math.abs(await page.evaluate(() => document.querySelector('.discover-scroller').scrollTop) - place) < 5, 'Coming back loses the place');

    // The order is lost (wLib keeps two): the page loads one whole new order.
    await open();
    await watchSearches();
    await page.evaluate(async () => {
      const url = '/src/services/api.ts';
      const { api } = await import(url);
      await api.searchDiscover({ sort: 'for_you' }); await api.searchDiscover({ sort: 'for_you' });
      window.__searches.length = 0;
    });
    await scrollTo(1);
    const total = Number((await countText()).split(' ')[0]);
    await waitLoaded(total);
    const again = await searches();
    check(again[0].offset === 120 && again[1].offset === 0 && again[2].offset === 120 && again.slice(1).every(call => call.sent === again[0].got && call.got === again[0].got), `A lost order: ${JSON.stringify(again.map(({ keys, ...call }) => call))}`);
    check(new Set(await loaded()).size === total, 'A lost order leaves a gap or shows a game twice');

    // Back to another sort: library games show again, reasons go.
    await scrollTo(0);
    await sort.selectOption('updated');
    await waitCount('240 games');
    check(await hideLibrary.getAttribute('aria-pressed') === 'false' && await hideLibrary.getAttribute('aria-disabled') === null, 'Hide library games changed its value');
    check(await page.locator('.discover-card-reason').count() === 0, 'Reasons show under another sort');

    // A saved search keeps the sort.
    await sort.selectOption('for_you');
    await page.locator('.discover-card-reason').first().waitFor();
    await page.getByRole('button', { name: /^Completed/ }).first().click();
    await page.getByRole('button', { name: 'Save search' }).click();
    await page.keyboard.type('My taste');
    await page.keyboard.press('Enter');
    const pill = page.locator('.discover-saved-searches').getByRole('button', { name: /My taste/ }).first();
    await pill.waitFor();
    await sort.selectOption('title');
    await page.waitForFunction(() => !document.querySelector('.discover-card-reason'));
    await pill.click();
    await page.locator('.discover-card-reason').first().waitFor();
    check(await sort.inputValue() === 'for_you', 'The saved search loses its sort');
    const statuses = await page.locator('.discover-status').allInnerTexts();
    check(statuses.length > 0 && statuses.every(text => text === 'Completed'), `Statuses: ${statuses}`);

    // The window: the strongest first, with a measure and a name.
    await open();
    await openTaste();
    await waitFocused('Search all tags');
    const names = await tileNames();
    check(names[0] === 'turn based combat' && names.length === 10, `Tags: ${names}`);
    const widths = await taste.locator('.taste-bar span').evaluateAll(bars => bars.map(bar => bar.offsetWidth));
    check(widths.every((width, index) => index === 0 || width <= widths[index - 1]) && widths[0] > widths.at(-1), `Bars: ${widths}`);
    check(await tile('sandbox').getAttribute('aria-label') === 'sandbox, strength 20%', `Name of a tile: ${await tile('sandbox').getAttribute('aria-label')}`);
    check(await taste.getByRole('button', { name: 'Reset' }).getAttribute('aria-disabled') === 'true', 'Reset is on without a change');

    // Ignore a tag: the tile stays at its place, says so in words, and no card names it.
    await ignore('turn based combat').click();
    await tile('turn based combat').getByText('Ignored', { exact: true }).waitFor();
    check((await tileNames()).join() === names.join(), 'A change moves the tiles');
    check(await ignore('turn based combat').getAttribute('aria-pressed') === 'true' && await focused() === 'Ignore turn based combat', 'The button keeps focus and is pressed');
    // Search a tag that is not in the taste, and boost it.
    await taste.getByRole('searchbox').fill('horr');
    await boost('horror').click();
    await tile('horror').getByText('Boosted', { exact: true }).waitFor();
    check((await stored()).boost.join() === 'horror' && (await stored()).ignore.join() === 'turn based combat', `Stored: ${JSON.stringify(await stored())}`);
    await taste.getByRole('searchbox').fill('zzzz');
    await taste.getByText(/^No tag matches your search/).waitFor();
    await taste.getByRole('searchbox').fill('');
    check((await tileNames()).at(-1) === 'horror', 'A boosted tag is not in the window');
    check(await page.locator('.discover-card-reason').filter({ hasText: /Turn based combat/i }).count() > 0, 'The page loads before the window closes');
    await page.keyboard.press('Escape');
    await taste.waitFor({ state: 'detached' });
    await waitFocused('Your taste');
    await page.waitForFunction(() => { const all = [...document.querySelectorAll('.discover-card-reason')].map(el => el.textContent); return all.some(text => /Horror/.test(text)) && !all.some(text => /Turn based combat/.test(text)); })
      .catch(async () => { throw Error(`Reasons after the change: ${await reasons()}`); });

    // No change: closing loads nothing.
    await watchSearches();
    await openTaste();
    await taste.getByRole('button', { name: 'Close' }).click();
    await taste.waitFor({ state: 'detached' });
    await page.waitForTimeout(300);
    check((await searches()).length === 0, 'Closing without a change loads the page');

    // Reset with Undo, in the window and after it.
    await openTaste();
    const reset = taste.getByRole('button', { name: 'Reset' });
    await reset.click();
    await page.getByText('All tags are back to normal.').waitFor();
    check((await stored()).boost.length === 0 && (await stored()).ignore.length === 0, 'Reset keeps a choice');
    check(await focused() === 'Reset', `Focus after Reset: ${await focused()}`);
    await dispatch({ type: 'play' });
    await tile('horror').getByText('Boosted', { exact: true }).waitFor();
    check((await stored()).ignore.join() === 'turn based combat', 'Undo does not bring back the ignored tag');
    await dismissToasts();
    await reset.click();
    await page.getByText('All tags are back to normal.').waitFor();
    await page.keyboard.press('Escape');
    await taste.waitFor({ state: 'detached' });
    await page.waitForFunction(() => [...document.querySelectorAll('.discover-card-reason')].some(el => /Turn based combat/.test(el.textContent)));
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => ![...document.querySelectorAll('.discover-card-reason')].some(el => /Turn based combat/.test(el.textContent)))
      .catch(() => { throw Error('Undo after the window closed does not load the order'); });
    await dismissToasts();

    // A change that fails: the window says so and shows the stored choice.
    await openTaste();
    await page.evaluate(key => localStorage.setItem(key, 'write'), `${TASTE}-fail`);
    await boost('rpg').click();
    await taste.getByRole('alert').filter({ hasText: 'was not saved: database is locked' }).waitFor();
    check(await boost('rpg').getAttribute('aria-pressed') === 'false' && !(await stored()).boost.includes('rpg'), 'A failed change looks saved');
    await page.evaluate(key => localStorage.removeItem(key), `${TASTE}-fail`);
    await boost('rpg').click();
    await tile('rpg').getByText('Boosted', { exact: true }).waitFor();
    check(await taste.getByRole('alert').count() === 0, 'The error stays after a good change');
    await boost('rpg').click();
    await page.waitForFunction(() => !document.querySelector('[data-taste-tag="rpg"] .taste-tile-state'));
    await page.keyboard.press('Escape');
    // Reading fails: Try again.
    await page.evaluate(key => localStorage.setItem(key, 'read'), `${TASTE}-fail`);
    await tasteButton.click();
    await taste.getByRole('alert').filter({ hasText: 'database is locked' }).waitFor();
    await page.evaluate(key => localStorage.removeItem(key), `${TASTE}-fail`);
    await taste.getByRole('button', { name: 'Try again' }).click();
    await taste.locator('[data-taste-tag]').first().waitFor();
    check(await focused() === 'Search all tags', `Focus after Try again: ${await focused()}`);
    await page.keyboard.press('Escape');
    await taste.waitFor({ state: 'detached' });

    // A hidden tag is not in the window, also not in its search.
    await page.evaluate(key => localStorage.setItem(key, JSON.stringify({ games: [], developers: [], tags: ['sandbox'] })), HIDDEN);
    await page.reload();
    await page.locator('.discover-card-reason').first().waitFor();
    await openTaste();
    check(!(await tileNames()).includes('sandbox'), 'A hidden tag is in the window');
    await taste.getByRole('searchbox').fill('sandbox');
    await taste.getByText(/^No tag matches your search/).waitFor();
    await page.keyboard.press('Escape');

    // Too little data: the message, the window from it, and a boosted tag ends it.
    await open({ sort: 'for_you' }, null, true);
    const unknown = page.getByTestId('taste-unknown');
    await unknown.getByText('wLib does not know your taste yet').waitFor();
    check((await reasons()).every(text => text === ''), 'Cards have a reason without a taste');
    const ratings = (await page.locator('.discover-rating').allInnerTexts()).map(Number);
    check(ratings.length > 3 && ratings.every((value, index) => index === 0 || value <= ratings[index - 1]), `Ratings: ${ratings}`);
    await unknown.getByRole('button', { name: 'Your taste' }).click();
    await taste.getByText(/^No tags yet\./).waitFor();
    await taste.getByRole('searchbox').fill('horror');
    await boost('horror').click();
    await tile('horror').getByText('Boosted', { exact: true }).waitFor();
    await page.keyboard.press('Escape');
    await unknown.waitFor({ state: 'detached' });
    await waitFocused('Your taste');
    check((await reasons())[0] === 'Horror', `Reasons with one tag: ${await reasons()}`);

    // Keyboard only.
    await open();
    await tasteButton.focus();
    await page.keyboard.press('Enter');
    await taste.locator('[data-taste-tag]').first().waitFor();
    await waitFocused('Search all tags');
    await page.keyboard.press('Tab');
    await waitFocused('Boost turn based combat');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Space');
    await tile('turn based combat').getByText('Ignored', { exact: true }).waitFor();
    await page.keyboard.press('Space');
    await page.waitForFunction(() => !document.querySelector('.taste-tile-state'));
    for (let i = 0; i < 4; i += 1) { await page.keyboard.press('Shift+Tab'); }
    check(await taste.evaluate(el => el.contains(document.activeElement)), 'Tab leaves the window');
    await page.keyboard.press('Escape');
    await waitFocused('Your taste');

    // Controller: open, move to a tile, boost, B.
    await page.evaluate(async () => { const url = '/src/utils/inputModality.ts'; (await import(url)).setInputModality('controller'); });
    await dispatch({ type: 'activate' });
    await taste.locator('[data-taste-tag]').first().waitFor();
    await waitFocused('Search all tags');
    await dispatch({ type: 'move', direction: 'down' });
    check(/^(Boost|Ignore) /.test(await focused()), `The controller is on ${await focused()}`);
    for (let i = 0; i < 4 && !/^Boost/.test(await focused()); i += 1) await dispatch({ type: 'move', direction: 'left' });
    const picked = (await focused()).replace('Boost ', '');
    await dispatch({ type: 'activate' });
    await tile(picked).getByText('Boosted', { exact: true }).waitFor();
    await dispatch({ type: 'search' });
    await waitFocused('Search all tags');
    await watchSearches();
    await dispatch({ type: 'back' });
    await taste.waitFor({ state: 'detached' });
    await waitFocused('Your taste');
    await page.waitForTimeout(300);
    check((await searches()).length === 1 && !(await page.evaluate(() => window.__backCalled)), 'B does not load the new order once');
    await page.evaluate(async () => { const url = '/src/utils/inputModality.ts'; (await import(url)).setInputModality('pointer'); });

    // Both themes, 150 %, a narrow window and TV mode: all of it fits.
    const fits = locator => locator.evaluateAll(all => all.length > 0 && all.every(el => { const r = el.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth + 1; }));
    for (const [theme, scale, width, tv] of [['dark', '150', 1280, false], ['light', '150', 1280, false], ['light', '100', 420, false], ['dark', '100', 1280, true]]) {
      const name = `${theme}, ${scale}%, ${width} px${tv ? ', TV' : ''}`;
      await page.setViewportSize({ width, height: 800 });
      await page.evaluate(([theme, scale, tv]) => { localStorage.setItem('wlib-theme', theme); localStorage.setItem('wlib-interface-scale', scale); localStorage.setItem('wlib-tv-mode', tv ? 'on' : 'off'); }, [theme, scale, tv]);
      await open({ sort: 'for_you' }, { boost: ['turn based combat'], ignore: ['sandbox'] });
      check(await fits(page.locator('.discover-count-btn, .discover-count, .discover-toolbar-btn')), `The count row does not fit (${name})`);
      const rows = await page.locator('.discover-card').evaluateAll(cards => [...new Set(cards.map(el => el.offsetHeight))].length);
      check(rows === 1, `Cards differ in height (${name})`);
      await openTaste();
      check(await taste.evaluate(el => { const r = el.getBoundingClientRect(); return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight; }), `The window does not fit (${name})`);
      check(await taste.locator('.taste-body').evaluate(el => el.scrollWidth <= el.clientWidth), `The tiles are too wide (${name})`);
      check(await tile('sandbox').evaluate(el => getComputedStyle(el).borderStyle === 'dashed') && await tile('sandbox').getByText('Ignored').count() === 1, `The state shows by color alone (${name})`);
      await page.keyboard.press('Escape');
      await taste.waitFor({ state: 'detached' });
    }
    check(!errors.length, `Page errors: ${errors.join(' | ')}`);
    return 'PASS: Discover For you';
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
    await page.reload();
  }
}
