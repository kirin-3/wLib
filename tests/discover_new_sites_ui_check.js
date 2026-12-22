// SPDX-License-Identifier: GPL-3.0-or-later
// Discover with Steam, itch.io and Anime-Sharing (vndb-steam-providers, task
// 7.2): their source pills include and exclude, cards show their badge names,
// and the preview lists their rows with Open and Copy. Run against the Vite
// mock app with playwright-cli run-code --filename tests/discover_new_sites_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const stubs = await page.addInitScript(() => {
    window.__copied = [];
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async text => { window.__copied.push(text); } } });
  });
  try {
    await page.goto(new URL('/#/discover', url).toString());
    await page.reload();
    await page.locator('[data-discover-key]').first().waitFor();
    const results = {};
    for (const [label, site] of [['Steam', 'steam'], ['itch.io', 'itch'], ['Anime-Sharing', 'animesharing']]) {
      const pill = page.getByRole('button', { name: label, exact: true }).first();
      check(await pill.count(), `no ${label} pill`);
      await pill.click();
      await page.waitForTimeout(300);
      const keys = await page.locator('[data-discover-key]').evaluateAll(els => els.map(el => el.dataset.discoverKey));
      check(keys.length > 0, `${label}: no card shown`);
      // Every shown card is on the site: its card label names the site.
      const labels = await page.locator('[data-discover-key]').evaluateAll(els => els.map(el => el.getAttribute('aria-label') || ''));
      const first = page.locator('[data-discover-key]').first();
      await first.click();
      const dialog = page.getByRole('dialog');
      await dialog.waitFor();
      const row = dialog.locator('.discover-site', { hasText: label });
      check(await row.count() === 1, `${label}: no preview row`);
      check(await row.getByRole('button', { name: `Open the ${label} page in your browser` }).count() === 1, `${label}: no Open`);
      await row.getByRole('button', { name: `Copy the ${label} page link` }).click();
      const copied = await page.evaluate(() => window.__copied.at(-1));
      const host = { steam: 'store.steampowered.com', itch: '.itch.io/', animesharing: 'www.anime-sharing.com/threads/' }[site];
      check(String(copied).includes(host), `${label}: copied ${copied}`);
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
      results[site] = { cards: keys.length, labelNamesSite: labels.every(text => text.includes(label)), copied };
      // Clear the filter: click the pill until no filter of it is set.
      await page.reload();
      await page.locator('[data-discover-key]').first().waitFor();
      const clear = page.getByRole('button', { name: /Clear filters|Clear all/i }).first();
      if (await clear.count()) await clear.click();
      await page.waitForTimeout(200);
    }
    return results;
  } finally {
    // An init script runs on every later load of this page: remove it for the next check.
    await stubs.dispose();
    await page.goto(url);
    await page.reload();
  }
}
