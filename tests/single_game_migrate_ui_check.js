// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite mock session with playwright-cli run-code.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-mock-discover', 'wlib-library-view-state'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
      localStorage.removeItem('wlib-mock-discover');
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: false }));
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        {
          id: 10,
          title: 'Eternum',
          exe_path: '/games/Eternum/Game.exe',
          version: '1.02',
          f95_url: 'https://f95zone.to/threads/550010/',
        },
      ]));
      localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode: 'list', isFiltersCollapsed: true }));
    });
    await page.reload();

    // Open game details while catalog is off -> Change source… is disabled with "Needs the game catalog".
    await page.getByRole('button', { name: 'Eternum', exact: true }).click();
    const migrateBtn = page.getByTestId('migrate-source-btn');
    await page.getByTestId('sources-manage-toggle').click();
    await migrateBtn.waitFor({ state: 'visible' });
    check(await migrateBtn.isDisabled(), 'Change source disabled when catalog off');
    check((await page.getByTestId('migrate-disabled-reason').innerText()).trim() === 'Needs the game catalog', 'disabled reason catalog off');

    // Catalog preparing -> disabled with "The catalog is still being prepared".
    await page.evaluate(() => {
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: true }));
      localStorage.setItem('wlib-mock-discover', 'building');
    });
    await page.reload();
    await page.getByRole('button', { name: 'Eternum', exact: true }).click();
    await page.getByTestId('sources-manage-toggle').click();
    await migrateBtn.waitFor({ state: 'visible' });
    check(await migrateBtn.isDisabled(), 'Change source disabled when catalog preparing');
    check((await page.getByTestId('migrate-disabled-reason').innerText()).trim() === 'The catalog is still being prepared', 'disabled reason preparing');

    // Catalog ready -> Change source… enabled, opens review dialog, asks confirmation naming live thread, applies, Undo restores.
    await page.evaluate(() => {
      localStorage.removeItem('wlib-mock-discover');
    });
    await page.reload();
    await page.getByRole('button', { name: 'Eternum', exact: true }).click();
    await page.getByTestId('sources-manage-toggle').click();
    await migrateBtn.waitFor({ state: 'visible' });
    check(!(await migrateBtn.isDisabled()), 'Change source enabled when catalog ready');
    await migrateBtn.click();

    const reviewDialog = page.getByRole('dialog', { name: 'Change source' });
    await reviewDialog.waitFor({ state: 'visible' });
    const row = reviewDialog.locator('[data-review-game-id="10"]');
    check(await row.locator('input[value="g:eternum"]').isChecked(), 'sure replace candidate preselected');
    await reviewDialog.getByRole('button', { name: 'Apply', exact: true }).click();

    // Confirm dialog must name the live thread being replaced.
    const confirmDialog = page.getByRole('alertdialog').or(page.getByRole('dialog', { name: 'Replace current thread' }));
    await confirmDialog.waitFor({ state: 'visible' });
    const confirmText = await confirmDialog.innerText();
    check(confirmText.includes('https://f95zone.to/threads/550010/'), `confirm dialog must name live thread: ${confirmText}`);
    await confirmDialog.getByRole('button', { name: 'Replace', exact: true }).click();

    // Thread updated to candidate's F95 URL (94189).
    await page.waitForFunction(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      return list.find(g => g.id === 10)?.f95_url === 'https://f95zone.to/threads/94189/';
    });

    // Undo restores the original thread URL (550010).
    const undoBtn = page.getByRole('button', { name: 'Undo', exact: true });
    await undoBtn.waitFor({ state: 'visible' });
    await undoBtn.click();
    await page.waitForFunction(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      return list.find(g => g.id === 10)?.f95_url === 'https://f95zone.to/threads/550010/';
    });

    return 'Single-game Change source… UI check passed (disabled states, confirm names thread, apply, Undo).';
  } finally {
    await page.evaluate(items => {
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.reload();
  }
}
