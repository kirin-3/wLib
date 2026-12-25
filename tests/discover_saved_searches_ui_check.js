// SPDX-License-Identifier: GPL-3.0-or-later
// Saved searches of Discover: save, load, go back, turn off, update, rename,
// delete, Undo and the default, by pointer, keyboard and controller, with the
// focus after each action; a hidden tag, failed answers, many pills, both
// themes, 150 % and TV mode; and the default at the first visit after a start.
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/discover_saved_searches_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const SAVED = 'wlib-mock-discover-searches', FAIL = `${SAVED}-fail`, HIDDEN = 'wlib-mock-discover-hidden';
  const keys = ['wlib-mock-games', 'wlib-mock-onboarding', 'wlib-interface-scale', 'wlib-tv-mode', 'discover.view', 'wlib-theme', SAVED, FAIL, HIDDEN];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);

  const set = (key, value) => page.evaluate(([key, value]) => {
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
  }, [key, value]);
  const stored = () => page.evaluate(key => JSON.parse(localStorage.getItem(key) || 'null') ?? { searches: [], default: '' }, SAVED);
  const entry = (name, filters = {}, search = '') => ({ name, search, filters: { sort: 'updated', ...filters } });
  const until = async (what, read, wanted) => {
    let now;
    for (let i = 0; i < 60; i += 1) {
      now = JSON.stringify(await read());
      if (now === JSON.stringify(wanted)) return;
      await page.waitForTimeout(50);
    }
    throw Error(`${what}: ${now}, expected ${JSON.stringify(wanted)}`);
  };
  /** Each pill as "name", with * for active, ~ for changed and ^ for the default. */
  const pills = () => page.locator('[data-saved-search]').evaluateAll(all => all.map(el => {
    const text = el.textContent;
    return el.dataset.savedSearch + (el.ariaPressed === 'true' ? '*' : '') + (text.includes(', changed') ? '~' : '') + (text.includes(', default') ? '^' : '');
  }));
  const isPills = (what, ...wanted) => until(what, pills, wanted);
  const chips = () => page.locator('[data-filter-chip]').allInnerTexts().then(all => all.map(text => text.trim()));
  const isChips = (what, ...wanted) => until(what, chips, wanted);
  const focus = () => page.evaluate(() => {
    const el = document.activeElement;
    return el?.dataset.savedSearch ?? el?.getAttribute('aria-label') ?? el?.textContent.trim() ?? '';
  });
  const isFocus = (what, wanted) => until(`Focus ${what}`, focus, wanted);
  const pill = name => page.locator(`[data-saved-search="${name}"]`);
  const button = name => page.getByRole('button', { name, exact: true });
  const search = page.getByRole('textbox', { name: 'Search the catalog' });
  const nameField = page.getByRole('textbox', { name: 'Name of the saved search' });
  const newName = page.getByRole('textbox', { name: 'New name' });
  const menu = page.getByRole('menu', { name: /^Actions for / });
  const item = name => menu.getByRole('menuitem', { name, exact: true });
  const filter = name => page.locator('.discover-filters .filter-pill-main').filter({ hasText: name }).first();
  const ready = () => page.locator('.discover-count').filter({ hasText: /games?/ }).waitFor();
  const settle = async () => {
    await page.waitForFunction(() => document.querySelector('.discover-cards--refreshing') === null && /games?/.test(document.querySelector('.discover-count')?.textContent ?? ''));
    await page.waitForTimeout(350);
  };
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => { window.__backCalled = true; });
  }, action);
  const modality = value => page.evaluate(async value => {
    const url = '/src/utils/inputModality.ts';
    (await import(url)).setInputModality(value);
  }, value);
  const dismissToasts = () => page.evaluate(async () => {
    const url = '/src/utils/toast.ts';
    const { toasts, dismissToast } = await import(url);
    for (const toast of [...toasts]) dismissToast(toast.id);
  });
  const goto = async path => { await page.goto(new URL(path, url).toString()); await page.reload(); };
  const open = async (searches = [], preset = '', view = null) => {
    await set(SAVED, searches.length ? { searches, default: preset } : null);
    await set('discover.view', view && { version: 1, ...view });
    await goto('/#/discover');
    await ready();
  };
  let step = 'setup';
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await set('wlib-mock-onboarding', { status: 'done' });
    await set('wlib-mock-games', '[]');
    for (const key of ['wlib-interface-scale', 'wlib-tv-mode', FAIL, HIDDEN]) await set(key, null);

    step = 'save';
    await open();
    check(await page.locator('.saved-searches').count() === 0, 'The row shows without a saved search');
    check(await button('Save search').count() === 0, 'Save search shows with nothing to save');
    await search.fill('academy');
    await button('Save search').waitFor();
    check(await button('Clear all').count() === 1, 'Clear all of the chip row shows without a filter');
    await filter('VNDB').click();
    await page.getByRole('combobox', { name: 'Sort by' }).selectOption('rating');
    // Escape saves nothing and gives the focus back.
    await button('Save search').click();
    await isFocus('in the name field', 'Name of the saved search');
    await page.keyboard.type('Nothing');
    await page.keyboard.press('Escape');
    await isFocus('after Escape', 'Save search');
    check((await stored()).searches.length === 0, 'Escape saved a search');
    // No name, and a write that fails: the typed name and the filters stay.
    await page.keyboard.press('Enter');
    await nameField.waitFor();
    await page.keyboard.press('Enter');
    await page.getByRole('alert').filter({ hasText: 'A name needs 1 to 40 characters' }).waitFor();
    await isFocus('after an error', 'Name of the saved search');
    await set(FAIL, 'write');
    await page.keyboard.type(' My VNs ');
    await page.keyboard.press('Enter');
    await page.getByRole('alert').filter({ hasText: 'database is locked' }).waitFor();
    check(await nameField.inputValue() === ' My VNs ' && await search.inputValue() === 'academy', 'A failed save loses input');
    await isChips('Filters after a failed save', 'VNDB');
    await set(FAIL, null);
    await page.keyboard.press('Enter');
    await isPills('After the save', 'My VNs*');
    await isFocus('after a save', 'My VNs');
    check(await button('Save search').count() === 0 && await nameField.count() === 0, 'Save search stays after a save');
    const first = (await stored()).searches[0];
    check(JSON.stringify(first) === JSON.stringify({ name: 'My VNs', search: 'academy', filters: { includeSites: ['vndb'], sort: 'rating' } }), `Stored: ${JSON.stringify(first)}`);

    step = 'changes, go back, turn off, load';
    await filter("Ren'Py").click();
    await isPills('After a change', 'My VNs*~');
    await button('Save search').waitFor();
    await pill('My VNs').click();
    await isPills('Back to the saved search', 'My VNs*');
    await isChips('Back to the saved filters', 'VNDB');
    await pill('My VNs').click();
    await isPills('Turned off', 'My VNs');
    await isChips('Turned off');
    check(await search.inputValue() === '' && await page.getByRole('combobox', { name: 'Sort by' }).inputValue() === 'rating', 'Turning off keeps the sort and clears the search');
    await filter('F95Zone').click();
    await pill('My VNs').click();
    await isChips('Loading replaces the filters', 'VNDB');
    check(await search.inputValue() === 'academy', 'Loading brings the search text');
    // Clear all with a search text left keeps the pill; without one, none is active.
    await search.fill('');
    await isPills('Another search text', 'My VNs*~');
    await page.locator('.discover-chips').getByRole('button', { name: 'Clear all' }).click();
    await isPills('Clear all', 'My VNs');

    step = 'update, rename, default';
    await pill('My VNs').click();
    await filter("Ren'Py").click();
    await isPills('Before Update', 'My VNs*~');
    await button('Actions for My VNs').click();
    await menu.waitFor();
    await item('Update').click();
    await isPills('Updated', 'My VNs*');
    check(JSON.stringify((await stored()).searches[0].filters.includeEngines) === '["Ren\'Py"]', 'Update did not store the engine');
    await isFocus('after Update', 'Actions for My VNs');
    await dismissToasts();
    // The keyboard: Shift+F10, then Rename.
    await filter('F95Zone').click();
    await button('Save search').click();
    await nameField.fill('Sandbox');
    await page.keyboard.press('Enter');
    await isPills('Two', 'My VNs', 'Sandbox*');
    await pill('My VNs').focus();
    await page.keyboard.press('Shift+F10');
    await menu.waitFor();
    check(await item('Update').isDisabled(), 'Update is offered for a pill that is not active');
    await item('Set as default').click();
    await isPills('Default', 'My VNs^', 'Sandbox*');
    await isFocus('after Set as default', 'My VNs');
    await dismissToasts();
    await page.keyboard.press('ContextMenu');
    await item('Rename').click();
    await isFocus('in the rename field', 'New name');
    check(await newName.inputValue() === 'My VNs', 'Rename starts with the old name');
    await page.keyboard.type('sandbox');
    await page.keyboard.press('Enter');
    await page.getByRole('alert').filter({ hasText: 'The name “Sandbox” is in use' }).waitFor();
    await page.keyboard.press('Escape');
    await isFocus('after a cancelled rename', 'My VNs');
    await page.keyboard.press('Shift+F10');
    await item('Rename').click();
    await page.keyboard.type('VNs');
    await page.keyboard.press('Enter');
    await isPills('Renamed', 'VNs^', 'Sandbox*');
    await isFocus('after a rename', 'VNs');
    // The active one with changes stays active under its new name.
    await filter('Unity').click();
    await isPills('Changed before its rename', 'VNs^', 'Sandbox*~');
    await pill('Sandbox').click({ button: 'right' });
    await item('Rename').click();
    await page.keyboard.type('Box');
    await button('Save').click();
    await isPills('Renamed with changes', 'VNs^', 'Box*~');

    step = 'used name';
    await button('Save search').click();
    await nameField.fill('vns');
    await page.keyboard.press('Enter');
    const question = page.getByRole('dialog', { name: 'Replace this saved search?' });
    await question.getByRole('button', { name: 'Cancel' }).click();
    await question.waitFor({ state: 'detached' });
    check((await stored()).searches[0].name === 'VNs' && await nameField.inputValue() === 'vns', 'Cancel changed something');
    await isFocus('after Cancel', 'Name of the saved search');
    await page.keyboard.press('Enter');
    await question.getByRole('button', { name: 'Replace', exact: true }).click();
    await isPills('Replaced', 'vns*^', 'Box');
    await isFocus('after Replace', 'vns');

    step = 'delete and Undo';
    const cards = await page.locator('[data-discover-key]').count();
    await pill('vns').click({ button: 'right' });
    await item('Delete').click();
    await isPills('Deleted', 'Box');
    await isFocus('on the next pill', 'Box');
    check((await stored()).default === '' && (await chips()).length > 0 && await page.locator('[data-discover-key]').count() === cards, 'Delete changed the results');
    await button('Undo').click();
    await isPills('Undo', 'vns*^', 'Box');
    await dismissToasts();
    await button('Actions for vns').click();
    await item('Remove as default').click();
    await isPills('No default', 'vns*', 'Box');
    for (const name of ['vns', 'Box']) {
      await pill(name).focus();
      await page.keyboard.press('Shift+F10');
      await item('Delete').press('Enter');
      await pill(name).waitFor({ state: 'detached' });
    }
    await page.locator('.saved-searches').waitFor({ state: 'detached' });
    await isFocus('without a pill', 'Search the catalog');
    await button('Undo').last().click();
    await isPills('Undo of the last one', 'Box');
    await dismissToasts();

    step = 'gone on another device';
    await open([entry('A', { includeSites: ['vndb'] }), entry('B', { includeSites: ['f95'] })]);
    await pill('A').click();
    await filter('Unity').click();
    await set(SAVED, { searches: [entry('B', { includeSites: ['f95'] })], default: '' });
    await button('Actions for A').click();
    await item('Update').click();
    await page.getByRole('alert').filter({ hasText: 'This saved search no longer exists' }).waitFor();
    await isPills('After an update of a lost one', 'B');
    await dismissToasts();
    // The limit.
    await set(SAVED, { searches: Array.from({ length: 50 }, (_, i) => entry(`S${i}`)), default: '' });
    await button('Save search').click();
    await nameField.fill('One more');
    await page.keyboard.press('Enter');
    await page.getByRole('alert').filter({ hasText: 'at most 50' }).waitFor();
    await page.keyboard.press('Escape');

    step = 'hidden tag';
    await set(HIDDEN, { games: [], developers: [], tags: ['big tits'] });
    await open([entry('Tags', { includeTags: ['big tits', 'animated'] })]);
    await pill('Tags').click();
    await isChips('Without the hidden tag', 'animated');
    await isPills('A hidden tag is no change', 'Tags*');
    await filter('Unity').click();
    await button('Actions for Tags').click();
    await item('Update').click();
    await isPills('Updated with a hidden tag', 'Tags*');
    check(JSON.stringify((await stored()).searches[0].filters.includeTags) === '["animated","big tits"]', 'Update dropped the hidden tag');
    await set(HIDDEN, null);
    await page.reload(); await ready();
    await pill('Tags').click();
    await isChips('With the tag again', 'Unity', 'animated', 'big tits');
    await dismissToasts();

    step = 'controller';
    await open([entry('A', { includeSites: ['vndb'] }), entry('B', { includeSites: ['f95'] })]);
    await modality('controller');
    await search.focus();
    const move = async (direction, name) => {
      await dispatch({ type: 'move', direction });
      await isFocus(`after ${direction}`, name);
    };
    await move('down', 'New games');
    await move('down', 'B');
    await move('left', 'A');
    await dispatch({ type: 'move', direction: 'down' });
    check(await page.evaluate(() => document.activeElement.hasAttribute('data-discover-key')), 'Down from a pill does not reach the cards');
    // Up lands on the pill that is nearest to the card.
    await move('up', 'B');
    await move('left', 'A');
    await dispatch({ type: 'activate' });
    await isPills('A loads', 'A*', 'B');
    await dispatch({ type: 'move', direction: 'right' });
    await isFocus('on the menu button', 'Actions for A');
    await dispatch({ type: 'move', direction: 'right' });
    await isFocus('on the next pill', 'B');
    await dispatch({ type: 'menu' });
    await menu.waitFor();
    await dispatch({ type: 'back' });
    await menu.waitFor({ state: 'detached' });
    await isFocus('after B in the menu', 'B');
    await dispatch({ type: 'menu' });
    await item('Rename').focus();
    await dispatch({ type: 'activate' });
    await newName.waitFor();
    await dispatch({ type: 'back' });
    await newName.waitFor({ state: 'detached' });
    await isFocus('after B in the rename field', 'B');
    await filter('Unity').click();
    await button('Save search').focus();
    await dispatch({ type: 'activate' });
    await nameField.waitFor();
    await dispatch({ type: 'back' });
    await isFocus('after B in the name field', 'Save search');
    check(!(await page.evaluate(() => window.__backCalled)), 'B went back a page');
    await modality('pointer');

    step = 'many pills, themes, scale, TV mode';
    const many = Array.from({ length: 50 }, (_, i) => entry(`Saved search ${i}`, { includeSites: ['vndb'], includeTags: [`t${i}`] }));
    const looks = [['dark', '100', false], ['light', '100', false], ['dark', '150', true], ['light', '150', false]];
    for (const [theme, scale, tv] of looks) {
      const look = `${theme}, ${scale} %${tv ? ', TV mode' : ''}`;
      await set('wlib-theme', theme);
      await set('wlib-interface-scale', scale);
      await set('wlib-tv-mode', tv ? 'on' : null);
      await open(many);
      check(await page.locator('.discover-scroller.is-tv-mode').count() === Number(tv), `TV mode at ${look}`);
      const row = await page.locator('.saved-searches').evaluate(el => {
        const tops = new Set([...el.querySelectorAll('[data-saved-search]')].map(pill => Math.round(pill.getBoundingClientRect().top)));
        const box = el.getBoundingClientRect();
        return { lines: tops.size, scrolls: el.scrollWidth > el.clientWidth, inside: box.right <= innerWidth + 1, page: document.documentElement.scrollWidth <= innerWidth };
      });
      check(row.lines === 1 && row.scrolls && row.inside && row.page, `The row at ${look}: ${JSON.stringify(row)}`);
      await pill('Saved search 48').focus();
      await page.keyboard.press('Tab');
      await page.waitForTimeout(100);
      const seen = await page.evaluate(() => {
        const pill = document.activeElement.getBoundingClientRect(), box = document.querySelector('.saved-searches').getBoundingClientRect();
        return { name: document.activeElement.dataset.savedSearch, in: pill.left >= box.left - 1 && pill.right <= box.right + 1 };
      });
      check(seen.name === 'Saved search 49' && seen.in, `The focused pill at ${look}: ${JSON.stringify(seen)}`);
      if (tv) {
        const card = await page.locator('[data-discover-key]').first().boundingBox();
        check(card && card.y < 800, `No card is on the first screen at ${look}: ${card?.y}`);
      }
      const contrast = await pill('Saved search 0').evaluate(el => {
        const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
        const rgb = color => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = color; canvas.fillRect(0, 0, 1, 1); return [...canvas.getImageData(0, 0, 1, 1).data].slice(0, 3); };
        const light = color => { const [r, g, b] = rgb(color).map(v => (v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
        const [a, b] = [light(getComputedStyle(el).color), light(getComputedStyle(el.parentElement).backgroundColor)].sort((x, y) => y - x);
        return (a + 0.05) / (b + 0.05);
      });
      check(contrast >= 4.5, `Pill text contrast at ${look}: ${contrast.toFixed(2)}`);
    }
    await set('wlib-interface-scale', null);
    await set('wlib-tv-mode', null);

    step = 'the default at the first visit';
    /** Another page first, then Discover, with every result request recorded. */
    const firstVisit = async (searches, preset, view, before) => {
      await set(SAVED, { searches, default: preset });
      await set('discover.view', view && { version: 1, ...view });
      await goto('/#/downloads');
      await page.locator('main h2').filter({ hasText: 'Downloads' }).waitFor();
      await page.evaluate(async () => {
        const url = '/src/services/api.ts';
        const { api } = await import(url);
        const real = api.searchDiscover.bind(api);
        window.__queries = [];
        api.searchDiscover = query => { window.__queries.push(query); return real(query); };
      });
      if (before) await before();
      await page.getByRole('link', { name: 'Discover' }).click();
      await ready();
      await settle();
    };
    const queries = () => page.evaluate(() => window.__queries.map(query => ({ search: query.search, sites: query.include_sites, tags: query.include_tags, sort: query.sort, offset: query.offset })));
    const mine = entry('My VNs', { includeSites: ['vndb'], sort: 'rating' }, 'school');
    const remembered = { includeTags: ['animated'], sort: 'title' };
    await firstVisit([entry('Other'), mine], 'My VNs', remembered);
    let sent = await queries();
    check(sent.length === 1 && JSON.stringify(sent[0]) === JSON.stringify({ search: 'school', sites: ['vndb'], tags: [], sort: 'rating', offset: 0 }), `First visit: ${JSON.stringify(sent)}`);
    await isPills('First visit', 'Other', 'My VNs*^');

    // A second visit keeps the changes and the place, and loads no default.
    await search.fill('');
    await filter('F95Zone').click();
    await filter('VNDB').click();
    await settle();
    await page.locator('.discover-scroller').evaluate(el => { el.scrollTop = 700; });
    await page.waitForTimeout(200);
    await page.getByRole('link', { name: 'Downloads' }).click();
    await page.locator('main h2').filter({ hasText: 'Downloads' }).waitFor();
    await page.getByRole('link', { name: 'Discover' }).click();
    await ready();
    await isChips('Second visit', 'F95Zone');
    await isPills('Second visit', 'Other', 'My VNs*~^');
    await until('Scroll position', () => page.locator('.discover-scroller').evaluate(el => Math.abs(el.scrollTop - 700) <= 2), true);

    // The Library hands over a search text: it wins over the default's.
    await firstVisit([mine], 'My VNs', null, () => page.evaluate(async () => {
      const url = '/src/utils/discoverView.ts';
      (await import(url)).discoverSession.search = 'academy';
    }));
    sent = await queries();
    check(sent.length === 1 && sent[0].search === 'academy' && sent[0].sites.join() === 'vndb' && sent[0].sort === 'rating', `From the Library: ${JSON.stringify(sent)}`);

    // The saved searches cannot be read, or there is no default.
    await firstVisit([mine], 'My VNs', remembered, () => set(FAIL, 'read'));
    await isChips('A failed read', 'animated');
    await set(FAIL, null);
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-refresh-library')));
    await isPills('Read later', 'My VNs^');
    await isChips('No late default', 'animated');
    await firstVisit([mine, entry('Remembered', { includeTags: ['animated'], sort: 'title' })], '', remembered);
    sent = await queries();
    check(sent.length === 1 && sent[0].tags.join() === 'animated' && sent[0].sort === 'title' && sent[0].search === '', `No default: ${JSON.stringify(sent)}`);
    await isPills('Remembered filters equal to a saved search', 'My VNs', 'Remembered*');
    check(!errors.length, `Page errors: ${errors.join(' | ')}`);
    return 'PASS: saved searches of Discover';
  } catch (error) {
    throw Error(`${step}: ${error.message}`);
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
    await page.reload();
  }
}
