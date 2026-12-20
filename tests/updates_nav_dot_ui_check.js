// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/updates_nav_dot_ui_check.js.
// Verifies the Updates navigation red dot, expanded/collapsed sidebar,
// accessible name rules, clearing on opening Updates, and no dot while Updates is open.
async page => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const previousUrl = page.url();
  const keys = [
    'wlib-mock-games', 'wlib-ui-motion', 'wlib-mock-platform',
    'wlib-mock-source-health', 'wlib-mock-source-health-seen', 'wlib-nav-collapsed',
  ];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));

  const gamesNoUpdates = [
    {id: 11, title: 'Up To Date', exe_path: '/a', version: '1.0', latest_version: '1.0', f95_url: 'https://f95zone.to/threads/a.11/'},
  ];
  const gamesWithUpdate = [
    {id: 11, title: 'Has Update', exe_path: '/a', version: '1.0', latest_version: '2.0', f95_url: 'https://f95zone.to/threads/a.11/'},
  ];

  try {
    // 1. Pending failure while on Library page (0 updates): dot shows, accessible name has no count.
    await page.evaluate(games => {
      delete window.pywebview;
      localStorage.setItem('wlib-ui-motion', 'off');
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      localStorage.setItem('wlib-mock-source-health', 'record-only');
      localStorage.removeItem('wlib-mock-source-health-seen');
      localStorage.setItem('wlib-nav-collapsed', 'false');
    }, gamesNoUpdates);
    await page.goto(new URL('/#/', previousUrl).toString());
    await page.reload();
    const dot = page.getByTestId('updates-source-warning');
    await dot.waitFor({timeout: 8000});
    const navLink = page.locator('aside a[href="#/updates"]').first();
    const label0 = await navLink.getAttribute('aria-label');
    const title0 = await navLink.getAttribute('title');
    check(label0 === 'Updates, a source check failed', `label with 0 updates + failure: ${label0}`);
    check(title0 === label0, `title matches aria-label: ${title0}`);

    // Collapsed sidebar also keeps the red dot visible.
    await page.getByRole('button', {name: 'Collapse navigation'}).click();
    check(await dot.isVisible(), 'dot visible in collapsed sidebar');
    await page.getByRole('button', {name: 'Expand navigation'}).click();

    // 2. Opening Updates clears the dot and updates accessible name to plain "Updates" (no count).
    await navLink.click();
    await dot.waitFor({state: 'detached', timeout: 6000});
    const labelCleared = await navLink.getAttribute('aria-label');
    check(labelCleared === 'Updates', `cleared label with 0 updates: ${labelCleared}`);

    // 3. A failure event arriving while Updates is open never shows the dot.
    await page.evaluate(() => {
      window.dispatchEvent(new CustomEvent('wlib-source-health', {detail: {pending: true}}));
    });
    await page.waitForTimeout(200);
    check(await dot.count() === 0, 'no dot when failure arrives while Updates is open');

    // 4. With 1 update available and a pending failure on Library, label includes both.
    await page.evaluate(games => {
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      localStorage.removeItem('wlib-mock-source-health-seen');
    }, gamesWithUpdate);
    await page.goto(new URL('/#/', previousUrl).toString());
    await page.reload();
    await dot.waitFor({timeout: 8000});
    const labelBoth = await navLink.getAttribute('aria-label');
    check(labelBoth === 'Updates, 1 available, a source check failed', `label with update + failure: ${labelBoth}`);

    check(errors.length === 0, `page errors: ${errors.join('; ')}`);
    return 'PASS: Updates nav dot (expanded/collapsed, clear on open, silent while open, accessible names)';
  } finally {
    await page.evaluate(previous => {
      for (const [key, value] of previous) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
  }
}
