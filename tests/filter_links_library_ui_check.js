// SPDX-License-Identifier: GPL-3.0-or-later
// Links in a library game's dialog: developer, engine badge and tags show the
// games that share them, with Undo; their menu; collections, filter groups, a
// rule edit and a field that cannot be saved; keyboard, controller, both
// themes and 150 %. Run against the Vite mock app with
// playwright-cli run-code --filename tests/filter_links_library_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const VIEW = 'wlib-library-view-state';
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-mock-discover-hidden', 'wlib-mock-discover-searches', 'wlib-interface-scale', 'wlib-theme', 'discover.view', VIEW];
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
  const dialog = page.getByRole('dialog').filter({ has: page.locator('#game-detail-title') });
  const menu = page.getByRole('menu', { name: /^Actions for / });
  const items = () => menu.getByRole('menuitem').evaluateAll(all => all.map(el => el.textContent.trim() + (el.disabled ? ' (off)' : '')));
  const item = name => menu.getByRole('menuitem', { name, exact: true });
  const chips = () => page.locator('button[aria-label^="Remove filter "]:visible').evaluateAll(all => all.map(el => el.ariaLabel.replace('Remove filter ', '')));
  const search = page.getByRole('textbox', { name: 'Search games' }).or(page.locator('input[placeholder^="Search titles"], input[placeholder="Search games…"]')).first();
  const shown = () => page.locator('[data-game-id]').evaluateAll(all => all.map(el => Number(el.dataset.gameId)).sort((a, b) => a - b));
  const tab = () => page.evaluate(() => document.querySelector('[data-collection-tab][aria-selected="true"]')?.dataset.collection ?? '');
  const focusedGame = () => page.evaluate(() => Number(document.activeElement?.closest('[data-game-id]')?.dataset.gameId ?? 0));
  const focusedLink = () => page.evaluate(() => document.activeElement?.dataset.filterLink ? document.activeElement.textContent.trim() : '');
  const scrollTop = () => page.evaluate(() => Math.round(document.querySelector('.library-scroller').scrollTop));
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
  const load = async (state = {}, extra = {}) => {
    await set(VIEW, { layoutMode: 'grid', sortBy: 'title', sortDir: 'asc', isFiltersCollapsed: false, ...state });
    for (const [key, value] of Object.entries(extra)) await set(key, value);
    await page.goto(new URL('/#/', url).toString()); await page.reload();
    await page.locator('[data-game-id]').first().waitFor();
    await page.waitForTimeout(200);
  };
  const open = async id => {
    // Only the cards near the visible area are in the page.
    for (let i = 0; i < 40 && await page.locator(`[data-game-id="${id}"]`).count() === 0; i += 1) {
      await page.locator('.library-scroller').evaluate(el => { el.scrollTop += 400; });
      await page.waitForTimeout(50);
    }
    await page.locator(`[data-game-id="${id}"]`).evaluate(el => { el.scrollIntoView({ block: 'center' }); });
    await page.waitForTimeout(150);
    await page.locator(`[data-game-id="${id}"]`).click({ position: { x: 20, y: 20 } });
    await dialog.waitFor();
  };
  const closed = () => dialog.waitFor({ state: 'detached' });
  const link = (kind, text) => dialog.locator(`[data-filter-link="${kind}"]`).filter({ hasText: text }).first();
  const chipCount = (what, ...wanted) => until(what, chips, wanted);

  // 60 games, so the list scrolls. Studio A of Discover's mock catalog is a similar, longer name of none.
  const games = Array.from({ length: 60 }, (_item, i) => ({
    id: i + 1, title: `Game ${String(i + 1).padStart(2, '0')}`, exe_path: `/g/${i}.sh`, version: '1.0', engine: 'Unity', tags: 'filler', developer: `Other ${i}`,
  }));
  Object.assign(games[0], { developer: 'Studio A', publisher: 'Big House', engine: "Ren'Py", tags: 'sandbox, my own tag, fantasy', collections: ['Favorites'] });
  Object.assign(games[1], { developer: 'Studio A', engine: 'Video', tags: 'sandbox' });
  Object.assign(games[2], { title: 'About Studio A', developer: 'Studio A Team', engine: 'Video', tags: 'sandbox-ish' });
  Object.assign(games[3], { engine: '', developer: '', tags: '' });
  Object.assign(games[49], { developer: 'Studio A', tags: 'sandbox, fantasy', collections: ['Favorites'] });

  try {
    page.setDefaultTimeout(5000);
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await set('wlib-mock-games', games);
    await set('wlib-mock-settings', { catalog_enabled: true, collections: ['Favorites'], library_filter_presets: [
      { name: 'Sand', filterTags: ['sandbox'], sortBy: 'title', sortDir: 'desc' },
    ] });
    for (const key of ['wlib-mock-discover-hidden', 'wlib-mock-discover-searches', 'wlib-interface-scale', 'wlib-theme', 'discover.view']) await set(key, null);

    // A tag replaces the search and the filters; focus goes to the first game.
    await load({ filterStatuses: [], filterEngines: ["Ren'Py", 'Unity'] });
    await search.fill('Game');
    await page.waitForTimeout(250);
    await open(1);
    await link('tag', 'sandbox').click();
    await closed();
    await chipCount('Tag link', 'Tag: sandbox');
    await until('Games with the tag', shown, [1, 2, 50]);
    check(await search.inputValue() === '', 'A link clears the search');
    await until('Focus after a link', focusedGame, 1);
    await toast('Showing games with the tag “sandbox”.').waitFor();
    await undo();
    await chipCount('Undo of the tag', "Engine: Ren'Py", 'Engine: Unity');
    check(await search.inputValue() === 'Game', 'Undo brings the search back');
    check(await dialog.count() === 0, 'Undo does not open the dialog');
    await until('Undo puts focus on a game', async () => await focusedGame() > 0, true);

    // The developer: exact, one line, and the publisher is text.
    await load();
    await open(1);
    check((await dialog.locator('.game-developer').textContent()).replace(/\s+/g, ' ').trim() === 'by Studio A · Published by Big House', 'The credit line');
    check(await dialog.locator('.game-developer button').count() === 1, 'Only the developer is a link');
    check(await dialog.locator('.game-developer').evaluate(el => el.getBoundingClientRect().height < 30), 'The credit line is one line');
    await link('developer', 'Studio A').click();
    await closed();
    await chipCount('Developer link', 'Tag: Developer: Studio A');
    await until('Games by the developer', shown, [1, 2, 50]);
    await toast('Showing games by “Studio A”.').waitFor();

    // The stored engine; a game without one has no link.
    await load();
    await open(2);
    check((await link('engine', 'Others').textContent()).trim() === 'Others', 'The badge shows Others');
    await link('engine', 'Others').click();
    await closed();
    await chipCount('Engine link', 'Engine: Video');
    await until('Games with the engine', shown, [2, 3]);
    await load();
    await open(4);
    check(await dialog.locator('[data-filter-link]').count() === 0, 'A game without values has no links');
    await page.keyboard.press('Escape');
    await closed();

    // A normal collection, several filter groups, and the scroll position.
    const group = values => ({ filterCollection: 'All', filterTags: [], ...values });
    await load({ activeCollection: 'Favorites', activeCollectionKind: 'manual' });
    await until('Favorites', shown, [1, 50]);
    await open(50);
    await link('developer', 'Studio A').click();
    await closed();
    await until('A link leaves the collection', tab, '');
    await until('Games outside the collection', shown, [1, 2, 50]);
    await undo();
    await until('Undo selects the collection', tab, 'Favorites');
    await until('Games of the collection', shown, [1, 50]);
    await load({ filterGroups: [group({ filterEngines: ['Unity'] }), group({ filterTags: ['sandbox'] })], filterSelectedGroup: 1 });
    const before = await chips();
    check(before.length === 2, `Two filter groups: ${before}`);
    await open(50);
    const place = await scrollTop();
    check(place > 300, `The list is scrolled: ${place}`);
    await link('tag', 'fantasy').click();
    await closed();
    await chipCount('One group is left', 'Tag: fantasy');
    await until('The top of the list', scrollTop, 0);
    await undo();
    await chipCount('Both groups are back', ...before);
    await until('The place in the list', scrollTop, place);

    // A dynamic collection with its own sort and an extra filter.
    await load({ activeCollection: 'Sand', activeCollectionKind: 'smart', filterEngines: ['Unity', "Ren'Py"] });
    const order = () => page.locator('[data-game-id]').evaluateAll(all => all.map(el => Number(el.dataset.gameId)));
    await until('Dynamic collection', order, [50, 1]);
    const smartChips = await chips();
    await open(1);
    await link('tag', 'fantasy').click();
    await closed();
    await until('All games', tab, '');
    await until('The own sort of the collection does not apply', order, [1, 50]);
    await undo();
    await until('Undo selects the dynamic collection', tab, 'Sand');
    await until('Its sort and the extra filter', order, [50, 1]);
    await chipCount('The extra filter', ...smartChips);

    // Unsaved rules: Stay, Discard and Save.
    const editRules = async () => {
      await load({ activeCollection: 'Sand', activeCollectionKind: 'smart' });
      await page.locator('[data-collection-tab][data-collection="Sand"]').click({ button: 'right' });
      await page.getByRole('menuitem', { name: 'Edit rules', exact: true }).click();
      await page.locator('[data-tag="fantasy"]').first().click();
      await until('Draft rules', shown, [1, 50]);
      await open(1);
    };
    const presets = () => page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-smart-collections') ?? localStorage.getItem('wlib-mock-settings')));
    const answer = name => page.getByRole('button', { name, exact: true }).last().click();
    const editing = () => page.getByRole('region', { name: /^Editing / }).count();
    await editRules();
    const draft = await chips();
    await link('developer', 'Studio A').click();
    await answer('Stay');
    await page.waitForTimeout(200);
    check(await dialog.isVisible() && await editing() === 1 && await tab() === 'Sand', 'Stay keeps the dialog and the rule edit');
    check(JSON.stringify(await chips()) === JSON.stringify(draft), 'Stay keeps the draft rules');
    await until('Stay gives focus back to the link', focusedLink, 'Studio A');
    const rules = JSON.stringify(await presets());
    await link('developer', 'Studio A').click();
    await answer('Discard');
    await closed();
    await chipCount('After Discard', 'Tag: Developer: Studio A');
    check(await editing() === 0 && JSON.stringify(await presets()) === rules, 'Discard keeps the stored rules');
    await editRules();
    await link('developer', 'Studio A').click();
    await answer('Save');
    await closed();
    await chipCount('After Save', 'Tag: Developer: Studio A');
    check(JSON.stringify(await presets()) !== rules, 'Save stores the rules');

    // A field that cannot be saved keeps the dialog open, before any other question.
    await load();
    await open(1);
    await dialog.getByRole('tab', { name: 'Info', exact: true }).click();
    const title = dialog.locator('#detail-title');
    await title.evaluate(el => { for (let up = el; up; up = up.parentElement) if (up.tagName === 'DETAILS') up.open = true; });
    if (!await title.isVisible()) for (const toggle of await dialog.locator('.detail-panels [aria-expanded="false"]:not([aria-haspopup])').all()) if (await toggle.isVisible()) await toggle.click();
    await title.fill('');
    await dialog.locator('.modal-scroll-body').evaluate(el => { el.scrollTop = 0; });
    await link('developer', 'Studio A').click();
    await page.getByText('Close without saving?').waitFor();
    await answer('Keep editing');
    check(await dialog.isVisible() && (await chips()).length === 0, 'An unsaved field keeps the dialog and the filters');
    await title.fill('Game 01');
    await page.keyboard.press('Escape');
    await closed();

    // The menu: pointer, keyboard and controller; entries that are off.
    await open(1);
    await link('tag', 'sandbox').click({ button: 'right' });
    await until('Tag menu', items, ['Show in Library', 'Search in Discover', 'Set color…']);
    await page.keyboard.press('Escape');
    await until('Escape goes back to the tag', focusedLink, 'sandbox');
    check(await dialog.isVisible(), 'Escape closes only the menu');
    await link('tag', 'my own tag').click({ button: 'right' });
    await until('A tag that no catalog game has', items, ['Show in Library', 'Not in Discover (off)', 'Set color…']);
    await page.keyboard.press('Escape');
    await link('developer', 'Studio A').focus();
    await page.keyboard.press('Shift+F10');
    await until('Developer menu', items, ['Show in Library', 'Search in Discover']);
    await page.keyboard.press('Escape');
    await link('engine', "Ren'Py").focus();
    await page.keyboard.press('ContextMenu');
    await until('Engine menu', items, ['Show in Library', 'Search in Discover']);
    check(await menu.count() === 1, 'The context-menu key opens one menu');
    await page.keyboard.press('Enter');
    await closed();
    await chipCount('Show in Library', "Engine: Ren'Py");
    await set('wlib-mock-discover-hidden', { games: [], developers: ['STUDIO-A'], tags: ['Sandbox'] });
    await load();
    await open(1);
    for (const [kind, text] of [['tag', 'sandbox'], ['developer', 'Studio A']]) {
      await link(kind, text).click({ button: 'right' });
      await until(`Hidden ${kind}`, () => items().then(all => all[1]), 'Hidden in Discover (off)');
      await page.keyboard.press('Escape');
    }
    await set('wlib-mock-discover-hidden', null);
    const settings = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings')));
    await load({}, { 'wlib-mock-settings': { ...settings, catalog_enabled: false } });
    await open(1);
    await link('tag', 'sandbox').click({ button: 'right' });
    await until('Catalog off', () => items().then(all => all[1]), 'Discover is not available (off)');
    await page.keyboard.press('Escape');
    await page.keyboard.press('Escape');
    await closed();
    await set('wlib-mock-settings', settings);

    // Tags being edited: the name does nothing, the menu and Remove work.
    await load();
    await open(1);
    await dialog.getByTestId('tags-edit-toggle').click();
    // Playwright does not click an aria-disabled control on its own.
    await link('tag', 'sandbox').click({ force: true });
    await page.waitForTimeout(200);
    check(await dialog.isVisible() && (await chips()).length === 0, 'A name does nothing while tags are edited');
    check(await link('tag', 'sandbox').getAttribute('aria-disabled') === 'true', 'The name says that it is off');
    await link('tag', 'sandbox').click({ button: 'right', force: true });
    await until('Menu during an edit', items, ['Show in Library', 'Search in Discover', 'Set color…']);
    await page.keyboard.press('Escape');
    await dialog.getByRole('button', { name: 'Remove tag my own tag' }).click();
    await until('Remove works', () => dialog.locator('[data-filter-link="tag"]').count(), 2);
    await page.keyboard.press('Escape');
    await closed();
    await set('wlib-mock-games', games);

    // Keyboard and controller.
    await load();
    await open(1);
    await link('tag', 'sandbox').focus();
    await page.keyboard.press('Enter');
    await closed();
    await chipCount('Enter', 'Tag: sandbox');
    await until('Focus after Enter', focusedGame, 1);
    await load();
    await open(1);
    await link('tag', 'fantasy').focus();
    check((await hints()).includes('Menu: Options'), `Hints on a link: ${await hints()}`);
    await dispatch({ type: 'menu' });
    await until('Controller menu', items, ['Show in Library', 'Search in Discover', 'Set color…']);
    await dispatch({ type: 'back' });
    await menu.waitFor({ state: 'detached' });
    check(await dialog.isVisible() && await focusedLink() === 'fantasy', 'B closes the menu only');
    await dialog.getByRole('tab', { name: 'Overview', exact: true }).focus();
    check(!(await hints()).includes('Menu: Options'), 'No menu hint away from a link');
    await link('tag', 'fantasy').focus();
    await dispatch({ type: 'activate' });
    await closed();
    await chipCount('Controller A', 'Tag: fantasy');
    await until('Focus after A', focusedGame, 1);

    // The message goes with the page.
    await toast('Showing games with the tag “fantasy”.').waitFor();
    await page.evaluate(() => { location.hash = '#/settings'; });
    await toast('Showing games with the tag “fantasy”.').waitFor({ state: 'detached', timeout: 3000 });

    // The list layout, both themes and 150 %: the menu stays in the window.
    await load({ layoutMode: 'list' });
    await page.locator('[data-game-id="1"]').getByRole('button', { name: 'Game 01', exact: true }).click();
    await dialog.waitFor();
    await link('tag', 'sandbox').click();
    await closed();
    await until('List layout', shown, [1, 2, 50]);
    await until('Focus in the list', focusedGame, 1);
    for (const theme of ['dark', 'light']) {
      await load({}, { 'wlib-theme': theme, 'wlib-interface-scale': '150' });
      await open(1);
      await link('developer', 'Studio A').focus();
      const look = await link('developer', 'Studio A').evaluate(el => {
        const box = el.getBoundingClientRect(), line = el.parentElement.getBoundingClientRect(), style = getComputedStyle(el);
        return { height: box.height, line: line.height, outline: style.outlineStyle, inside: box.left >= 0 && box.right <= innerWidth };
      });
      check(look.height >= 24 && look.line < 50 && look.inside, `${theme} 150 %: ${JSON.stringify(look)}`);
      for (const [kind, text] of [['developer', 'Studio A'], ['engine', "Ren'Py"], ['tag', 'fantasy']]) {
        const target = link(kind, text);
        await target.scrollIntoViewIfNeeded();
        await target.click({ button: 'right' });
        await menu.waitFor();
        await page.waitForTimeout(50);
        check(await menu.evaluate(el => { const box = el.getBoundingClientRect(); return box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight; }), `${theme} 150 %: the ${kind} menu stays in the window`);
        await page.keyboard.press('Escape');
      }
      await link('tag', 'fantasy').click();
      await closed();
      await until(`${theme} 150 %`, focusedGame, 1);
    }
    check(errors.length === 0, `Page errors: ${errors}`);
    return 'PASS: library filter links';
  } finally {
    page.off('pageerror', onError);
    page.setDefaultTimeout(30000);
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => { if (old[i] === null) localStorage.removeItem(key); else localStorage.setItem(key, old[i]); }), [keys, old]);
    await page.emulateMedia({ reducedMotion: null });
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url); await page.reload();
  }
}
