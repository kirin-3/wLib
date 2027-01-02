// SPDX-License-Identifier: GPL-3.0-or-later
// A page that wLib unloaded in the tray loads again as it was: view, search,
// sort and scroll position, and no notice of the start. And the page says no
// while something would be lost (ui/src/utils/pageResume.ts).
// Run against the Vite mock app with
// playwright-cli run-code --filename tests/page_resume_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const REPORT = 'wlib-mock-page-report', RESUME = 'wlib-mock-page-resume';
  const keys = ['wlib-mock-games', 'wlib-mock-platform', 'wlib-mock-settings', 'wlib-mock-app-version', 'wlib-mock-onboarding', 'library.viewState', 'discover.view', 'wlib-mock-discover-searches', REPORT, RESUME];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const errors = [];
  // They hold the page by their own rule (usePageResume, usePageHold).
  const FREE_FIELDS = [];
  const onError = error => errors.push(String(error));
  page.on('pageerror', onError);
  const at = path => new URL(path, url).toString();
  const open = async path => { await page.goto(at(path)); await page.reload(); };
  // The start waits for its first list and a few reads before it reports.
  const started = () => page.waitForTimeout(1500);
  /** Hides the page as the tray does, and gives its answer. */
  const hide = async () => {
    await page.evaluate(key => {
      localStorage.removeItem(key);
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
    }, REPORT);
    await page.waitForFunction(key => {
      const report = JSON.parse(localStorage.getItem(key) || 'null');
      return report && report.reason !== 'a request has no answer yet';
    }, REPORT, { timeout: 8000 });
    return page.evaluate(key => JSON.parse(localStorage.getItem(key)), REPORT);
  };
  const show = () => page.evaluate(() => {
    delete document.visibilityState;
    document.dispatchEvent(new Event('visibilitychange'));
  });
  const mayGo = async what => {
    let report = await hide();
    if (!report.allowed) {
      // A field that just saves: the page answers again after three seconds.
      await page.waitForFunction(key => JSON.parse(localStorage.getItem(key))?.allowed, REPORT, { timeout: 4000 }).catch(() => {});
      report = await page.evaluate(key => JSON.parse(localStorage.getItem(key)), REPORT);
    }
    check(report.allowed === true, `${what}: the page must be unloadable, it says "${report.reason}"`);
    return report.state;
  };
  const staysFor = async (what, reason) => {
    const report = await hide();
    check(report.allowed === false, `${what}: the page must stay loaded`);
    check(reason.test(report.reason), `${what}: the reason is "${report.reason}"`);
    await show();
  };
  /** Unload and load again, as wLib does it. */
  const reload = async what => {
    const state = await mayGo(what);
    await page.evaluate(([key, state]) => localStorage.setItem(key, JSON.stringify(state)), [RESUME, state]);
    await page.reload();
    return state;
  };
  const plainStart = () => page.evaluate(key => localStorage.removeItem(key), RESUME);
  const waitScroll = async (selector, top, what) => {
    await page.waitForFunction(([selector, top]) => Math.abs((document.querySelector(selector)?.scrollTop ?? -1) - top) <= 2, [selector, top], { timeout: 8000 })
      .catch(async () => { throw Error(`${what}: scrolled to ${await page.evaluate(s => document.querySelector(s)?.scrollTop, selector)}, expected ${top}`); });
    await page.waitForTimeout(900);
    const now = await page.evaluate(s => document.querySelector(s).scrollTop, selector);
    check(Math.abs(now - top) <= 2, `${what}: did not stay at ${top}, is at ${now}`);
  };
  const visibleTitles = () => page.evaluate(() => {
    return [...document.querySelectorAll('[data-game-id]')].filter(card => {
      const box = card.getBoundingClientRect();
      return box.top >= 0 && box.bottom <= window.innerHeight;
    }).map(card => card.dataset.gameId);
  });
  let step = 'setup';
  try {
    // No wLib page may run here: one that still starts shows the notice and saves its version as seen.
    await page.goto(at('/icon.svg'));
    await page.evaluate(() => {
      localStorage.removeItem('library.viewState');
      localStorage.removeItem('discover.view');
      localStorage.removeItem('wlib-mock-discover-searches');
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-app-version', '1.0.0');
      localStorage.setItem('wlib-mock-onboarding', JSON.stringify({ status: 'done' }));
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, whats_new_seen_version: '0.4.9' }));
      localStorage.setItem('wlib-mock-games', JSON.stringify(Array.from({ length: 400 }, (_, index) => ({
        id: index + 1, title: `${index % 2 ? 'Witch' : 'Robot'} ${String(index).padStart(3, '0')}`, exe_path: `/games/${index}/game.sh`, tags: 'Fantasy',
        version: '1.0', latest_version: index < 60 ? '1.1' : '1.0', f95_url: `https://f95zone.to/threads/${index + 1}/`, status: '', play_status: 'Not Started',
      }))));
      localStorage.removeItem('wlib-mock-page-resume');
    });
    await page.goto(at('/#/'));
    await page.locator('[data-game-id]').first().waitFor();
    // The notice of the start, which a page that comes back must not repeat.
    await page.getByText(/wLib updated to v/).waitFor({ timeout: 8000 });
    await page.evaluate(() => {
      const kept = JSON.parse(localStorage.getItem('wlib-mock-settings'));
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ ...kept, whats_new_seen_version: '0.4.9' }));
    });
    await started();

    step = 'a notice with a button';
if (await page.getByRole('button', { name: "See what's new" }).count()) {
      const state = await mayGo('The notice of an update');
      check(state.values['app.notices'].some(notice => notice.again === 'updated'), 'The notice of an update would be lost');
      await show();
    }
    for (const close of await page.getByRole('button', { name: 'Dismiss notification' }).all()) await close.click().catch(() => {});

    step = 'library';
    const search = page.getByRole('textbox', { name: 'Search games' });
    await search.fill('witch');
    await page.waitForFunction(() => ![...document.querySelectorAll('[data-game-id]')].some(card => /Robot/.test(card.textContent)));
    await page.evaluate(() => { document.querySelector('.library-scroller').scrollTop = 2400; });
    await page.waitForTimeout(400);
    const before = await visibleTitles();
    const libraryState = await reload('The library');
    check(libraryState.values['library.search'] === 'witch', 'The search is not in the state');
    await page.locator('[data-game-id]').first().waitFor();
    await waitScroll('.library-scroller', 2400, 'The library');
    check(await search.inputValue() === 'witch', 'The search text did not come back');
    const after = await visibleTitles();
    check(before.length > 2 && JSON.stringify(before) === JSON.stringify(after), `Other games are on screen: ${before} / ${after}`);
    await page.waitForTimeout(1500);
    check(!await page.getByText(/wLib updated to v/).count(), 'The notice of the start came again');
    check(await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings')).whats_new_seen_version) === '0.4.9', 'The second load counted as a start');

    step = 'library: what must keep the page';
    await page.evaluate(() => {
      const kept = JSON.parse(localStorage.getItem('wlib-mock-settings'));
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ ...kept, whats_new_seen_version: '1.0.0' }));
    });
    await plainStart();
    await search.fill('');
    await page.getByRole('button', { name: 'Select', exact: true }).first().click();
    await staysFor('Selection mode', /selected/);
    await page.locator('[data-game-id]').first().click();
    await staysFor('A selected game', /selected/);
    await page.keyboard.press('Escape'); await page.keyboard.press('Escape');
    await mayGo('After the selection'); await show();
    await page.locator('[data-game-id]').first().click({ button: 'right' });
    await page.locator('[role=menu], [role=dialog]:not([aria-hidden=true] *)').filter({ hasText: 'Play' }).first().waitFor({ timeout: 5000 });
    await staysFor('The menu of a game', /menu|dialog/);
    await page.keyboard.press('Escape');
    await page.locator('[data-game-id]').first().click();
    await page.locator('[aria-modal=true]').first().waitFor({ timeout: 5000 });
    await staysFor('The game details', /dialog/);
    await page.keyboard.press('Escape');
    await page.keyboard.press('Control+n');
    await page.locator('[aria-modal=true]').first().waitFor({ timeout: 5000 });
    await staysFor('Add game', /dialog/);
    await page.keyboard.press('Escape');
    await page.locator('[aria-modal=true]').first().waitFor({ state: 'hidden', timeout: 5000 });
    await mayGo('After the dialogs'); await show();

    step = 'a game removed, with Undo';
    await page.locator('[data-game-id]').first().waitFor();
    await page.evaluate(async () => {
      const url = '/src/utils/pendingRemovals.ts';
      const { scheduleRemoval } = await import(url);
      scheduleRemoval([{ id: 1, title: 'Robot 000' }], async () => ({ success: true }));
    });
    await staysFor('A removal with Undo', /notice|Undo/);
    await page.getByRole('button', { name: 'Undo', exact: true }).click();

    step = 'settings';
    await open('/#/settings');
    await page.getByRole('heading', { name: 'Settings' }).first().waitFor();
    await started();
    await page.evaluate(() => document.querySelector('main').scrollTo({ top: 900, behavior: 'instant' }));
    await page.waitForTimeout(300);
    await reload('Settings');
    await waitScroll('main', 900, 'Settings');
    await plainStart();
    await started();
    const status = page.locator('#settings-new-status');
    await status.fill('Paused');
    await staysFor('A typed status', /unsaved/);
    await status.fill('');
    await mayGo('After the typed status'); await show();
    await page.locator('#wine-proton .settings-group-toggle').first().click();
    await page.locator('#settings-prefix-path').fill('/new/prefix');
    await page.locator('#settings-prefix-path').press('Tab');
    await page.waitForTimeout(600);
    await mayGo('A saved field'); await show();
    // Typed, and the window closes with the focus still in the field.
    await page.locator('#settings-prefix-path').fill('/newer/prefix');
    await mayGo('A field that saves when the window hides'); await show();
    check(await page.evaluate(() => document.querySelector('#settings-prefix-path').value) === '/newer/prefix', 'The typed folder is gone');
    await page.evaluate(() => document.querySelectorAll('.settings-group-toggle[aria-expanded=false]').forEach(toggle => toggle.click()));
    await page.locator('#torrent-seed-ratio').fill('abc');
    await staysFor('A value that is not valid', /unsaved/);
    await page.locator('#torrent-seed-ratio').fill('2');
    await mayGo('After the value that is not valid'); await show();
    await page.locator('#settings-download-limit').fill('2048');
    await mayGo('The speed limit'); await show();
    await page.locator('#interface-scale').selectOption('110');
    await mayGo('The interface scale'); await show();
    await page.locator('#interface-scale').selectOption('100');
    const unmarked = await page.evaluate(() => [...document.querySelectorAll('main input, main select, main textarea')]
      .filter(field => !field.closest('[data-save-state], [data-saves-itself], [data-page-kept], [data-draft], [role=dialog]'))
      .map(field => field.id || field.getAttribute('aria-label') || field.outerHTML.slice(0, 120)));
    check(!unmarked.length || unmarked.every(name => FREE_FIELDS.includes(name)), `Fields without a rule: ${JSON.stringify(unmarked)}`);
    const find = page.locator('#settings-search-desktop, #settings-search-mobile').locator('visible=true').first();
    await find.fill('proton');
    await reload('The Settings search');
    await started();
    check(await find.inputValue() === 'proton', 'The Settings search did not come back');
    await plainStart();
    await find.fill('');

    step = 'discover';
    await open('/#/discover');
    await page.locator('[data-discover-key]').first().waitFor();
    await started();
    const catalog = page.getByRole('textbox', { name: 'Search the catalog' });
    await catalog.fill('a');
    await page.waitForTimeout(700);
    const discover = await page.evaluate(() => {
      const box = document.querySelector('[data-discover-key]').closest('.overflow-y-auto');
      const top = Math.min(500, box.scrollHeight - box.clientHeight);
      box.scrollTop = top;
      return { top, count: document.querySelector('.discover-count').textContent.trim() };
    });
    await page.waitForTimeout(300);
    const discoverState = await reload('Discover');
    check(discoverState.values['discover.results'].search === 'a', 'The Discover search is not in the state');
    await page.locator('[data-discover-key]').first().waitFor();
    await page.evaluate(() => { document.querySelector('[data-discover-key]').closest('.overflow-y-auto').dataset.check = 'cards'; });
    await waitScroll('[data-check=cards]', discover.top, 'Discover');
    check(await catalog.inputValue() === 'a', 'The Discover search did not come back');
    check((await page.locator('.discover-count').innerText()).trim() === discover.count, 'Discover shows other results');
    await plainStart();

    step = 'discover: a default saved search and a changed search';
    const SAVED = 'wlib-mock-discover-searches';
    await page.evaluate(key => {
      localStorage.removeItem('discover.view');
      localStorage.setItem(key, JSON.stringify({ searches: [{ name: 'My VNs', search: 'a', filters: { includeSites: ['vndb'], sort: 'rating' } }], default: 'My VNs' }));
    }, SAVED);
    const pill = page.locator('[data-saved-search="My VNs"]');
    const chips = () => page.locator('[data-filter-chip]').allInnerTexts().then(all => all.map(text => text.trim()).join());
    /** The changed search is there, and the pill still knows its saved search. */
    const changed = async what => {
      await page.locator('[data-discover-key]').first().waitFor();
      await pill.waitFor();
      await page.waitForTimeout(400);
      check(await catalog.inputValue() === 'b', `${what}: the search is "${await catalog.inputValue()}"`);
      check(await chips() === 'VNDB,F95Zone', `${what}: the filters are ${await chips()}`);
      check(await pill.getAttribute('aria-pressed') === 'true' && /, changed/.test(await pill.textContent()), `${what}: the pill lost its search`);
    };
    await open('/#/discover');
    await page.locator('[data-discover-key]').first().waitFor();
    await started();
    check(await catalog.inputValue() === 'a' && await chips() === 'VNDB', 'The default did not load at the start');
    await catalog.fill('b');
    await page.locator('.discover-filters .filter-pill-main').filter({ hasText: 'F95Zone' }).click();
    await page.waitForTimeout(600);
    await reload('Discover with a default');
    await changed('Back on Discover');
    await started();
    await page.getByRole('link', { name: 'Library', exact: true }).click();
    await page.locator('[data-game-id]').first().waitFor();
    await page.waitForTimeout(400);
    const other = await reload('The library after Discover');
    check(other.path === '/' && other.values['app.discover'].opened === true, 'The library does not carry the search of Discover');
    await page.locator('[data-game-id]').first().waitFor();
    await started();
    await page.getByRole('link', { name: 'Discover', exact: true }).click();
    await changed('Back on the library, then Discover');
    // A real start loads the default again.
    await plainStart();
    await page.reload();
    await page.locator('[data-discover-key]').first().waitFor();
    await started();
    check(await catalog.inputValue() === 'a' && await chips() === 'VNDB', 'A new start did not load the default');

    step = 'discover: an open name field or menu keeps the page';
    await page.locator('.discover-filters .filter-pill-main').filter({ hasText: 'F95Zone' }).click();
    await page.getByRole('button', { name: 'Save search' }).click();
    await staysFor('The name field of Save search', /being named/);
    await page.keyboard.press('Escape');
    await mayGo('After the name field'); await show();
    await pill.click({ button: 'right' });
    await staysFor('The menu of a saved search', /menu|dialog/);
    await page.getByRole('menuitem', { name: 'Rename' }).click();
    await staysFor('The name field of Rename', /being named/);
    await page.keyboard.press('Escape');
    await mayGo('After the rename field'); await show();
    await page.evaluate(key => { localStorage.removeItem(key); localStorage.removeItem('discover.view'); }, SAVED);

    step = 'updates';
    await open('/#/updates');
    const box = page.locator('[data-update-row] input[type=checkbox]').first();
    await box.waitFor();
    await started();
    await box.check();
    await staysFor('Selected updates', /selected/);
    await box.uncheck();
    await mayGo('After the selected updates');
    await show();

    step = 'stats: the period';
    await open('/#/stats');
    await page.getByTestId('stats-library').waitFor();
    await page.locator('[data-stats-kind="year"]').click();
    await page.locator('[data-stats-step="-1"]').click();
    const statsPeriod = await page.getByTestId('stats-period-text').innerText();
    await started();
    await reload('Stats');
    await page.getByTestId('stats-library').waitFor();
    check(await page.getByTestId('stats-period-text').innerText() === statsPeriod, 'Stats shows another period');
    await started();
    await page.getByRole('button', { name: 'Forget all' }).click();
    await staysFor('A question of Stats', /history|dialog/);
    await page.keyboard.press('Escape');
    await mayGo('After the question of Stats'); await show();
    await plainStart();

    step = 'every other page';
    for (const path of ['downloads', 'stats', 'storage', 'diagnostics', 'extension', 'sync', 'whats-new', 'import-export']) {
      await open(`/#/${path}`);
      await started();
      await mayGo(path);
      await show();
    }
    await page.getByRole('button', { name: /^Import/ }).first().click();
    await staysFor('The import page', /import/);

    step = 'another page than before';
    await page.evaluate(key => localStorage.setItem(key, JSON.stringify({ path: '/', values: { 'library.search': 'witch', 'settings.search': 'wine' }, scroll: { main: 900 } })), RESUME);
    await open('/#/settings');
    await started();
    check(await page.evaluate(() => document.querySelector('main').scrollTop) === 0, 'The scroll position of another page was used');
    check(!errors.length, `Page errors: ${errors.join('; ')}`);
    return 'PASS: library, Settings, Discover, Stats and Updates come back as they were; selections, menus, dialogs, Undo and typed text keep the page';
  } catch (error) {
    throw Error(`${step}: ${error.message}`);
  } finally {
    page.off('pageerror', onError);
    await page.evaluate(([keys, old]) => keys.forEach((key, index) => old[index] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[index])), [keys, old]);
    await page.goto(url);
  }
}
