// SPDX-License-Identifier: GPL-3.0-or-later
// Run against the Vite mock app with playwright-cli run-code --filename tests/add_game_store_fill_ui_check.js
async page => {
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-theme', 'wlib-tv-mode', 'wlib-mock-add-game'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  const results = [];
  try {
    for (const profile of ['dark', 'light', 'TV']) {
      await page.evaluate(profile => {
        localStorage.setItem('wlib-theme', profile === 'light' ? 'light' : 'dark');
        localStorage.setItem('wlib-tv-mode', profile === 'TV' ? 'on' : 'off');
        localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, lc_enabled: true }));
        localStorage.setItem('wlib-mock-games', '[]');
        localStorage.removeItem('wlib-mock-add-game');
      }, profile);
      await page.reload();
      await page.getByRole('heading', { name: 'Your library' }).waitFor();
      await page.keyboard.press('Control+n');
      const lookup = page.locator('#add-game-lookup');
      for (const mouse of [true, false]) {
        await lookup.fill('RJ01077714');
        const option = page.locator('[data-lookup-option="identity"]').first();
        await option.waitFor({ timeout: 4000 });
        if (mouse) await option.click();
        else {
          await lookup.press('ArrowDown');
          await lookup.press('Enter');
        }
        await page.waitForFunction(() => document.querySelector('#add-game-tags')?.value === 'adventure, fantasy'
          && document.querySelector('#add-game-cover')?.value.includes('wlib-store'), null, { timeout: 4000 });
        if (mouse) await page.locator('[data-remove-item^="page:"]').first().click();
      }
      const chip = page.locator('[data-identity="f95:210099"]');
      await chip.click({ timeout: 4000 });
      await page.waitForFunction(() => document.querySelector('#add-game-tags')?.value.includes('2d game'), null, { timeout: 4000 });
      await chip.click();
      await page.waitForFunction(() => document.querySelector('#add-game-tags')?.value === 'adventure, fantasy', null, { timeout: 4000 });
      await page.locator('#add-game-tags').fill('adventure');
      await page.getByRole('button', { name: 'Save to library' }).click();
      await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games'))[0]?.tags === 'adventure', null, { timeout: 4000 });
      results.push(profile);
    }
    return 'PASS: ' + results.join(', ');
  } finally {
    await page.evaluate(({ keys, old }) => keys.forEach((key, i) => {
      if (old[i] === null) localStorage.removeItem(key); else localStorage.setItem(key, old[i]);
    }), { keys, old });
  }
}
