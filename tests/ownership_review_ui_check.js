// SPDX-License-Identifier: GPL-3.0-or-later
// Run in a Vite mock session with playwright-cli run-code --filename tests/ownership_review_ui_check.js.
async page => {
  const keys = ['wlib-mock-games', 'wlib-library-view-state', 'wlib-mock-ownership-review', 'wlib-mock-ownership-review-dismissed'];
  const before = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const url = page.url();
  const check = (ok, message) => { if (!ok) throw Error(message); };
  try {
    await page.goto(new URL('/#/', url).href);
    await page.evaluate(() => {
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        { id: 1, title: 'Past game', exe_path: '', playtime_seconds: 600 },
        { id: 2, title: 'Other game', exe_path: '', session_count: 2 },
        { id: 3, title: 'Installed wish', exe_path: '/example/game', ownership: 'wishlist' },
      ]));
      localStorage.setItem('wlib-mock-ownership-review', '[1,2,3]');
      localStorage.removeItem('wlib-mock-ownership-review-dismissed');
      localStorage.setItem('wlib-library-view-state', JSON.stringify({layoutMode: 'grid', filterInstallState: 'wishlist'}));
    });
    await page.reload();
    await page.getByTestId('ownership-review-open').click({timeout: 6000});
    const rows = page.locator('[data-review-game-id]');
    check(await rows.count() === 2, 'Only uninstalled legacy candidates should appear');
    check(await page.locator('[data-review-game-id]:checked').count() === 0, 'Review must start unchecked');
    await page.locator('[data-review-game-id="1"]').check();
    await page.getByTestId('ownership-review-apply').click();
    await page.getByTestId('ownership-review-banner').waitFor({state: 'hidden', timeout: 5000});
    await page.reload();
    const visible = title => page.getByText(title, {exact: true});
    await visible('Installed wish').waitFor({timeout: 5000});
    check(await visible('Other game').isVisible(), 'Unchecked wish disappeared');
    check(!await visible('Past game').count(), 'Accepted game still matches Wishlist');
    check(!await page.getByTestId('ownership-review-banner').count(), 'Review reappeared');
    await page.getByRole('button', {name: 'Remove filter Ownership: Wishlist'}).click({timeout: 5000});
    await visible('Past game').waitFor({timeout: 5000});
    const games = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
    check(games[0].ownership === 'owned' && !games[0].exe_path && !games[1].ownership, 'Incorrect ownership or path after review');
    return 'PASS. Legacy Wishlist filter, selective ownership review, persistence and installed wishes.';
  } finally {
    await page.evaluate(items => {
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, before);
    await page.goto(url);
    await page.reload();
  }
}
