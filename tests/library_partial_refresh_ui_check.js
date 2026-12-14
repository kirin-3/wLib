// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/library_partial_refresh_ui_check.js.
// Over a mock library of 1000 games: editing one title loads only that game
// (one get_games_by_ids call, no get_games call); a full change, as after a
// backup import, loads the whole list once.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-games', 'wlib-mock-platform', 'wlib-library-view-state'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const calls = () => page.evaluate(() => window.__wlibCalls.slice());
  const reset = () => page.evaluate(() => { window.__wlibCalls.length = 0; });
  const settle = () => page.waitForTimeout(600);
  try {
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.removeItem('wlib-library-view-state');
      localStorage.setItem('wlib-mock-games', JSON.stringify(Array.from({ length: 1000 }, (_, index) => ({
        id: index + 1,
        title: `Game ${String(index + 1).padStart(4, '0')}`,
        exe_path: `/games/${index + 1}/game`,
        play_status: 'Playing',
      }))));
    });
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.locator('.game-card').first().waitFor({ timeout: 15000 });
    // Count bridge calls from here on (the same api module instance the app uses).
    await page.evaluate(async () => {
      // Vite may load the module with a ?t= query after an edit; import the
      // URL the app loaded, or this gets a second module instance.
      const loaded = performance.getEntriesByType('resource').map(entry => entry.name).find(name => new URL(name).pathname === '/src/services/api.ts');
      const { api } = await import(loaded || '/src/services/api.ts');
      window.__wlibCalls = [];
      const invoke = api.invoke.bind(api);
      api.invoke = (method, ...args) => { window.__wlibCalls.push(method); return invoke(method, ...args); };
    });
    await settle();

    // Edit one title in the game detail.
    await page.locator('[data-game-id="1"]').click();
    const detail = page.getByRole('dialog').filter({ has: page.getByRole('tablist', { name: 'Game details' }) });
    await detail.getByRole('tab', { name: 'Info', exact: true }).click();
    await reset();
    await detail.locator('#detail-title').fill('Game 0001 renamed');
    await detail.locator('#detail-title').press('Tab');
    await page.waitForFunction(() => window.__wlibCalls.includes('get_games_by_ids'), null, { timeout: 5000 });
    await settle();
    const afterEdit = await calls();
    const count = (list, name) => list.filter(item => item === name).length;
    check(count(afterEdit, 'update_game') === 1, `update_game calls: ${JSON.stringify(afterEdit)}`);
    check(count(afterEdit, 'get_games') === 0, `get_games after an edit: ${JSON.stringify(afterEdit)}`);
    check(count(afterEdit, 'get_games_by_ids') === 1, `get_games_by_ids after an edit: ${JSON.stringify(afterEdit)}`);
    check(count(afterEdit, 'get_settings') === 0, `get_settings after an edit: ${JSON.stringify(afterEdit)}`);
    await detail.getByRole('button', { name: 'Close', exact: true }).click();
    await page.locator('[data-game-id="1"]').filter({ hasText: 'Game 0001 renamed' }).waitFor({ timeout: 5000 });

    // A full change (LibraryBackupView sends this after an import).
    await reset();
    await page.evaluate(() => window.dispatchEvent(new Event('wlib-refresh-library')));
    await page.waitForFunction(() => window.__wlibCalls.includes('get_games'), null, { timeout: 5000 });
    await settle();
    const afterImport = await calls();
    check(count(afterImport, 'get_games') === 1, `get_games after a full change: ${JSON.stringify(afterImport)}`);
    check(count(afterImport, 'get_games_by_ids') === 0, `get_games_by_ids after a full change: ${JSON.stringify(afterImport)}`);
    return `PASS: one title edit -> ${JSON.stringify(afterEdit)}; full change -> one get_games`;
  } finally {
    await page.evaluate(items => { delete window.pywebview; for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, old);
    await page.goto(url);
  }
}
