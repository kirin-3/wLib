// SPDX-License-Identifier: GPL-3.0-or-later
// Links in a Discover preview: developer, engine and thread tags show the
// games that share them, with Undo; a hidden tag; saved searches; the menu with
// entries that are off; jumps between Discover and the Library in both
// directions, also before a default saved search; keyboard, controller, both
// themes and 150 %. Run against the Vite mock app with
// playwright-cli run-code --filename tests/filter_links_discover_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const SAVED = 'wlib-mock-discover-searches', HIDDEN = 'wlib-mock-discover-hidden', VIEW = 'wlib-library-view-state';
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-interface-scale', 'wlib-theme', 'discover.view', SAVED, HIDDEN, VIEW];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const viewport = page.viewportSize();
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);

  const set = (key, value) => page.evaluate(([key, value]) => {
    if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, typeof value === 'string' ? value : JSON.stringify(value));
  }, [key, value]);
  const until = async (what, read, wanted) => {
    let now;
    for (let i = 0; i < 80; i += 1) {
      now = JSON.stringify(await read());
      if (now === JSON.stringify(wanted)) return;
      await page.waitForTimeout(50);
    }
    throw Error(`${what}: ${now}, expected ${JSON.stringify(wanted)}`);
  };
  const preview = page.getByRole('dialog').filter({ has: page.locator('#discover-game-title') });
  const detail = page.getByRole('dialog').filter({ has: page.locator('#game-detail-title') });
  const menu = page.getByRole('menu', { name: /^Actions for / });
  const items = () => menu.getByRole('menuitem').evaluateAll(all => all.map(el => el.textContent.trim() + (el.disabled ? ' (off)' : '')));
  const item = name => menu.getByRole('menuitem', { name, exact: true });
  const chips = () => page.locator('.discover-scroller [data-filter-chip]').allInnerTexts().then(all => all.map(text => text.trim()));
  const libraryChips = () => page.locator('button[aria-label^="Remove filter "]:visible').evaluateAll(all => all.map(el => el.ariaLabel.replace('Remove filter ', '')));
  const libraryGames = () => page.locator('[data-game-id]').evaluateAll(all => all.map(el => Number(el.dataset.gameId)).sort((a, b) => a - b));
  const count = () => page.locator('.discover-count').innerText().then(text => text.trim());
  const pills = () => page.locator('[data-saved-search]').evaluateAll(all => all.map(el => el.dataset.savedSearch + (el.ariaPressed === 'true' ? '*' : '') + (el.textContent.includes(', changed') ? '~' : '')));
  const search = page.getByRole('textbox', { name: 'Search the catalog' });
  const firstKey = () => page.evaluate(() => document.querySelector('[data-discover-key]')?.dataset.discoverKey ?? '');
  const focusedKey = () => page.evaluate(() => document.activeElement?.closest('[data-discover-key]')?.dataset.discoverKey ?? '');
  const focusedLink = () => page.evaluate(() => document.activeElement?.dataset.filterLink ? document.activeElement.textContent.trim() : '');
  const scrollTop = () => page.evaluate(() => Math.round(document.querySelector('.discover-scroller').scrollTop));
  const undo = () => page.locator('[data-undo-id]').last().click();
  const toast = text => page.getByTestId('toast-stack').getByText(text, { exact: true });
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => {});
  }, action);
  const hints = () => page.evaluate(async () => {
    const url = '/src/utils/controllerActions.ts';
    return (await import(url)).currentHints().map(hint => `${hint.button}: ${hint.label}`);
  });
  const ready = async () => {
    await page.locator('.discover-count').filter({ hasText: /games?/ }).waitFor();
    await page.waitForTimeout(150);
  };
  const go = async (path, view = null) => {
    await set('discover.view', view && { version: 1, ...view });
    await page.goto(new URL(`/#${path}`, url).toString()); await page.reload();
    if (path === '/discover') await ready(); else await page.locator('[data-game-id]').first().waitFor();
  };
  // The mock catalog: game i has the key site:1000+i, "Studio A" to "Studio Z" and ten games or so each.
  const catalog = text => page.evaluate(async text => {
    const url = '/src/services/api.ts';
    const { api } = await import(url);
    const found = (await api.searchDiscover({ ...text, limit: 120 }));
    return { total: found.total, keys: found.games.map(game => game.key) };
  }, text);
  const openPreview = async key => {
    for (let i = 0; i < 80 && await page.locator(`[data-discover-key="${key}"]`).count() === 0; i += 1) {
      await page.locator('.discover-scroller').evaluate(el => { el.scrollTop += 400; });
      await page.waitForTimeout(40);
    }
    const card = page.locator(`[data-discover-key="${key}"]`);
    await card.evaluate(el => el.scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(100);
    await card.click();
    await preview.locator('[data-filter-link]').first().waitFor();
  };
  const link = (root, kind, text) => root.locator(`[data-filter-link="${kind}"]`).filter({ hasText: text }).first();
  const closed = root => root.waitFor({ state: 'detached' });
  /** Counts first-page result requests from now on. */
  const countRequests = () => page.evaluate(async () => {
    const url = '/src/services/api.ts';
    const { api } = await import(url);
    window.__real ??= api.searchDiscover.bind(api);
    window.__queries = [];
    api.searchDiscover = query => { window.__queries.push(query); return window.__real(query); };
  });
  const queries = () => page.evaluate(() => window.__queries.map(query => [query.developers, query.include_tags, query.include_sites]));

  try {
    page.setDefaultTimeout(5000);
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const key of keys) await set(key, null);
    // With an empty library, the mock marks two cards as library games.
    await set('wlib-mock-games', [{ id: 9, title: 'Unrelated', exe_path: '/g/9.sh', engine: '', tags: '', developer: 'Nobody' }]);
    await go('/discover');
    // A game with a thread: it has a developer, an engine and tags.
    const game = await page.evaluate(async () => {
      const url = '/src/services/api.ts';
      const { api } = await import(url);
      for (const card of (await api.searchDiscover({ limit: 120, offset: 0 })).games) {
        const { game } = await api.getDiscoverGame(card.key);
        if (game.engine && game.tags.length > 4 && game.dlsite_genres?.length && game.developer) return { key: game.key, developer: game.developer, engine: game.engine, tags: game.tags };
      }
      return null;
    });
    const [tag, hiddenTag] = [game.tags[0], game.tags[2]];
    const by = await catalog({ developers: [game.developer] });
    const tagged = await catalog({ include_tags: [tag] });
    const made = await catalog({ engines: [game.engine] });
    const games = total => `${total} games`;

    // Developer, engine and tag; the search and the filters go, the sort stays, Undo brings all back.
    await go('/discover', { includeSites: ['f95', 'lc', 'dlsite', 'vndb', 'ryuugames', 'steam'], hideLibrary: true, sort: 'title' });
    const before = { chips: await chips(), count: await count() };
    await openPreview(game.key);
    check(await preview.locator('[data-filter-link="developer"]').count() === 1 && await preview.locator('[data-filter-link="engine"]').count() === 1, 'Developer and engine are links');
    check(await preview.locator('.discover-tag--dlsite button').count() === 0, 'DLsite genres stay text');
    const place = await scrollTop();
    check(place > 0, 'The list is scrolled');
    await link(preview, 'developer', game.developer).click();
    await closed(preview);
    await until('Developer link', chips, [game.developer]);
    await until('Games by the developer', count, games(by.total));
    await until('The top of the results', scrollTop, 0);
    await until('Focus after a link', async () => await focusedKey() === await firstKey() && await focusedKey() !== '', true);
    check(await page.locator('.discover-scroller select').first().inputValue() === 'title', 'The sort stays');
    check((await page.locator('.discover-filters section').count()) === 5 && !/developer/i.test(await page.locator('.discover-filters h3, .discover-filters h2').allInnerTexts().then(all => all.join())), 'The pane has no developer section');
    await toast(`Showing games by “${game.developer}”.`).waitFor();
    await undo();
    await until('Undo: filters', chips, before.chips);
    await until('Undo: results', count, before.count);
    await until('Undo: place', scrollTop, place);
    check(await preview.count() === 0, 'Undo does not open the preview');
    await until('Undo: focus on a card', async () => await focusedKey() !== '', true);

    await go('/discover');
    await search.fill('a');
    await page.waitForTimeout(400);
    await openPreview(game.key);
    await link(preview, 'engine', game.engine).click();
    await closed(preview);
    await until('Engine link', chips, [game.engine]);
    await until('Games with the engine', count, games(made.total));
    check(await search.inputValue() === '', 'A link clears the search');
    await openPreview((await catalog({ engines: [game.engine], include_tags: [tag] })).keys[0]);
    await link(preview, 'tag', tag).click();
    await closed(preview);
    await until('Tag link', chips, [tag]);
    await until('Games with the tag', count, games(tagged.total));
    // Undo goes one link back.
    await undo();
    await until('Undo of the second link', chips, [game.engine]);
    // The chip and Clear all remove a developer filter, and a restart keeps it.
    await go('/discover', { includeDevelopers: [game.developer.toUpperCase().replace(' ', '-')] });
    await until('A stored developer filter', count, games(by.total));
    await page.getByRole('button', { name: /^Remove filter: developer / }).click();
    await until('The chip removes it', count, '240 games');
    await go('/discover', { includeDevelopers: [game.developer] });
    await search.fill('zzzz');
    await page.getByText(`Filter on: ${game.developer}.`).waitFor();

    // A saved search: no pill is changed after a link, and Undo activates it again.
    const entry = (name, filters) => ({ name, search: '', filters: { sort: 'updated', ...filters } });
    await set(SAVED, { searches: [entry('Mine', { includeSites: ['f95', 'lc', 'dlsite'] })], default: '' });
    await go('/discover');
    await page.locator('[data-saved-search="Mine"]').click();
    await until('Saved search', pills, ['Mine*']);
    await page.waitForTimeout(200);
    await openPreview((await catalog({ include_sites: ['f95'], developers: [] })).keys[1]);
    await preview.locator('[data-filter-link="developer"]').click();
    await closed(preview);
    await until('No pill after a link', pills, ['Mine']);
    await until('Only the developer', () => chips().then(all => all.length), 1);
    await undo();
    await until('The saved search is active again', pills, ['Mine*']);
    await set(SAVED, null);

    // A hidden tag: its click opens the menu and changes nothing.
    await set(HIDDEN, { games: [], developers: [], tags: [hiddenTag] });
    await go('/discover');
    await page.getByRole('button', { name: 'Show hidden' }).click();
    await until('Show hidden', count, '240 games · ' + (await count()).split(' · ')[1]);
    await openPreview(game.key);
    await link(preview, 'tag', hiddenTag).click();
    await until('Menu of a hidden tag', items, ['Not in your library (off)', 'Hidden in Discover (off)', 'Unhide tag']);
    check((await chips()).length === 0 && await preview.isVisible(), 'A hidden tag is no filter');
    await item('Unhide tag').click();
    await until('Unhide tag', () => preview.locator('.discover-tag--hidden').count(), 0);
    await page.keyboard.press('Escape');
    await closed(preview);

    // The menu: Library entries follow the library, in any spelling.
    const row = (id, more) => ({ id, title: `Game ${id}`, exe_path: `/g/${id}.sh`, engine: 'Unity', tags: '', developer: 'Nobody', ...more });
    const spelled = tag.replace(/ /g, '-').toUpperCase();
    await set('wlib-mock-games', [row(1, { tags: `${tag}, x` }), row(2, { tags: spelled }), row(3, { developer: game.developer.toUpperCase() }), row(4, {})]);
    await go('/discover');
    await openPreview(game.key);
    await link(preview, 'engine', game.engine).click({ button: 'right' });
    await until('Engine menu', items, [`${game.engine === 'Unity' ? 'Show in Library' : 'Not in your library (off)'}`, 'Search in Discover']);
    await page.keyboard.press('Escape');
    await until('Escape goes back to the link', focusedLink, game.engine);
    check(await preview.isVisible(), 'Escape closes only the menu');
    await link(preview, 'tag', tag).focus();
    await page.keyboard.press('ContextMenu');
    await until('Tag menu', items, ['Show in Library', 'Search in Discover', 'Set color…', 'Hide tag']);
    check(await menu.count() === 1, 'One menu opens');
    // To the Library: both spellings, and Undo there shows its earlier view.
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => location.hash.replace(/\?.*/, '') === '#/');
    await until('Library games', libraryGames, spelled === tag ? [1] : [1, 2]);
    await until('Library chips', () => libraryChips().then(all => all.length), spelled.toLowerCase() === tag ? 1 : 2);
    await toast(`Showing games with the tag “${tag}”.`).waitFor();
    await until('Focus in the Library', () => page.evaluate(() => document.activeElement?.closest('[data-game-id]')?.dataset.gameId ?? ''), '1');
    await undo();
    await until('Undo in the Library', libraryGames, [1, 2, 3, 4]);
    check((await page.evaluate(() => location.hash)).startsWith('#/') && await page.locator('[data-game-id]').count() === 4, 'Undo stays in the Library');

    // From the Library to Discover, as the first visit with a default saved search: one request.
    await set(SAVED, { searches: [entry('Default', { includeSites: ['vndb'] })], default: 'Default' });
    await set('wlib-mock-games', [row(1, { developer: game.developer.toUpperCase(), tags: tag })]);
    await go('/', { includeSites: ['lc'] });
    await page.locator('[data-game-id="1"]').click();
    await detail.waitFor();
    await link(detail, 'developer', game.developer.toUpperCase()).click({ button: 'right' });
    await until('Menu in the Library', items, ['Show in Library', 'Search in Discover']);
    await countRequests();
    await item('Search in Discover').click();
    await page.waitForFunction(() => location.hash === '#/discover');
    await ready();
    await until('Not the default search', chips, [game.developer]);
    await until('Discover games', count, games(by.total));
    const asked = await queries();
    check(asked.length === 1 && JSON.stringify(asked[0]) === JSON.stringify([[game.developer], [], []]), `One request with the link: ${JSON.stringify(asked)}`);
    await until('Focus in Discover', async () => await focusedKey() === await firstKey() && await focusedKey() !== '', true);
    await undo();
    await until('Undo shows the earlier filters of Discover', chips, ['LewdCorner']);
    check((await page.evaluate(() => location.hash)) === '#/discover', 'Undo stays in Discover');
    // A later visit, with Discover's own earlier view, and Back does not apply it again.
    await page.evaluate(() => { location.hash = '#/'; });
    await page.locator('[data-game-id="1"]').click();
    await detail.waitFor();
    await link(detail, 'tag', tag).click({ button: 'right' });
    await until('Tag menu in the Library', items, ['Show in Library', 'Search in Discover', 'Set color…']);
    await countRequests();
    await item('Search in Discover').click();
    await until('A later visit', chips, [tag]);
    await ready();
    await page.waitForTimeout(400);
    const later = await queries();
    check(later.length === 1 && JSON.stringify(later[0]) === JSON.stringify([[], [tag], []]), `One request on a later visit: ${JSON.stringify(later)}`);
    await page.getByRole('button', { name: `Remove filter: tag ${tag}` }).click();
    await until('No filter', count, '240 games');
    await page.evaluate(() => { location.hash = '#/'; });
    await page.locator('[data-game-id="1"]').waitFor();
    await page.evaluate(() => { location.hash = '#/discover'; });
    await ready();
    await until('The link applies once', chips, []);
    await set(SAVED, null);

    // Keyboard and controller.
    await go('/discover');
    await openPreview(game.key);
    await link(preview, 'developer', game.developer).focus();
    await page.keyboard.press('Space');
    await closed(preview);
    await until('Space', chips, [game.developer]);
    await go('/discover');
    await openPreview(game.key);
    await link(preview, 'tag', tag).focus();
    check((await hints()).includes('Menu: Options'), `Hints on a link: ${await hints()}`);
    await dispatch({ type: 'menu' });
    await until('Controller menu', () => items().then(all => all.slice(1)), ['Search in Discover', 'Set color…', 'Hide tag']);
    await dispatch({ type: 'back' });
    await closed(menu);
    check(await preview.isVisible() && await focusedLink() === tag, 'B closes the menu only');
    await dispatch({ type: 'activate' });
    await closed(preview);
    await until('Controller A', chips, [tag]);
    await until('Focus after A', async () => await focusedKey() === await firstKey(), true);
    // The message goes with the page.
    await toast(`Showing games with the tag “${tag}”.`).waitFor();
    await page.evaluate(() => { location.hash = '#/settings'; });
    await toast(`Showing games with the tag “${tag}”.`).waitFor({ state: 'detached', timeout: 3000 });

    // Both themes and 150 %.
    for (const theme of ['dark', 'light']) {
      await set('wlib-theme', theme); await set('wlib-interface-scale', '150');
      await go('/discover');
      await openPreview(game.key);
      for (const [kind, text] of [['developer', game.developer], ['engine', game.engine], ['tag', tag]]) {
        const target = link(preview, kind, text);
        await target.scrollIntoViewIfNeeded();
        await page.waitForTimeout(80);
        check(await target.evaluate(el => el.getBoundingClientRect().height >= 24), `${theme} 150 %: the ${kind} is high enough`);
        await target.click({ button: 'right' });
        await menu.waitFor();
        await page.waitForTimeout(50);
        check(await menu.evaluate(el => { const box = el.getBoundingClientRect(); return box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight; }), `${theme} 150 %: the ${kind} menu stays in the window`);
        await page.keyboard.press('Escape');
      }
      await link(preview, 'engine', game.engine).click();
      await closed(preview);
      await until(`${theme} 150 %`, chips, [game.engine]);
    }
    check(errors.length === 0, `Page errors: ${errors}`);
    return 'PASS: Discover filter links';
  } finally {
    page.off('pageerror', onError);
    page.setDefaultTimeout(30000);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => { if (old[i] === null) localStorage.removeItem(key); else localStorage.setItem(key, old[i]); }), [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url); await page.reload();
  }
}
