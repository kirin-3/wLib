// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/manual_game_entries_ui_check.js.
// Verifies a fully manual game (title-only add -> full edit with local cover and
// screenshot reference -> simulated restart) in light and dark themes with all sites disabled.
async page => {
  const prevGames = await page.evaluate(() => localStorage.getItem('wlib-mock-games'));
  const prevSettings = await page.evaluate(() => localStorage.getItem('wlib-mock-settings'));
  const prevTheme = await page.evaluate(() => localStorage.getItem('wlib-theme'));
  const prevChooseCover = await page.evaluate(() => localStorage.getItem('wlib-mock-choose-cover'));
  const url = page.url();
  const fail = message => { throw Error(message); };
  const check = (cond, message) => { if (!cond) fail(message); };

  const prevView = await page.evaluate(() => localStorage.getItem('wlib-library-view-state'));
  const screenshots = 'https://cdn.example.com/solo-1.png\nhttps://attachments.f95zone.to/demo/blocked.png';
  const requests = [];
  const fixture = /^https:\/\/(?:cdn\.example\.com|(?:attachments|preview)\.f95zone\.to)\//;
  const respond = async route => {
    requests.push(route.request().url());
    await route.fulfill({
      contentType: 'image/svg+xml',
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><rect width="40" height="40"/></svg>',
    });
  };
  await page.route(fixture, respond);
  try {
    await page.evaluate(() => {
      const settings = JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}');
      settings.sources_off = ['f95', 'lc', 'dlsite', 'vndb', 'ryuugames', 'steam', 'itch', 'animesharing'];
      settings.catalog_enabled = false;
      localStorage.setItem('wlib-mock-settings', JSON.stringify(settings));
      localStorage.setItem('wlib-mock-games', JSON.stringify([]));
      const cover = "data:image/svg+xml," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#234"/></svg>');
      localStorage.setItem('wlib-mock-choose-cover', cover);
    });
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.getByRole('heading', { name: 'Your library' }).waitFor();

    // 1. Add a title-only game with no executable and no links.
    await page.keyboard.press('Control+n');
    const addDialog = page.getByRole('dialog', { name: 'Add game' });
    await addDialog.waitFor();
    await addDialog.locator('#add-game-title').fill('Solo Chronicle');
    await addDialog.locator('#add-game-ownership').selectOption('owned');
    await addDialog.getByRole('button', { name: 'Save to library' }).click();
    await addDialog.waitFor({ state: 'detached' });

    const openGame = async (title) => {
      const card = page.locator('[data-game-id]').filter({ hasText: title }).first();
      await card.waitFor();
      await card.getByText(title, { exact: true }).first().click();
    };

    // 2. Open Game Detail and fill all manual fields.
    await openGame('Solo Chronicle');
    const detail = page.getByRole('dialog');
    await detail.waitFor();

    // Add a tag and personal rating on Overview.
    await detail.getByRole('button', { name: 'Add tags', exact: true }).click();
    await detail.getByPlaceholder('Add a tag…').fill('Sci-Fi');
    await detail.getByRole('button', { name: 'Add tag', exact: true }).click();
    await detail.getByRole('radio', { name: 'Rate Story 5 of 5' }).click();
    await detail.getByTestId('personal-rating-average').waitFor();

    // Switch to Info tab and edit every manual detail.
    await detail.getByRole('tab', { name: 'Info' }).click();
    await detail.locator('#detail-developer').fill('Solo Dev');
    await detail.locator('#detail-developer').blur();
    await detail.locator('#detail-publisher').fill('Indie Press');
    await detail.locator('#detail-publisher').blur();
    await detail.getByTestId('info-other-titles').locator('summary').click();
    await detail.locator('#detail-original-title').fill('ソロ年代記');
    await detail.locator('#detail-original-title').blur();

    // Real calendar date validation blocks impossible dates before save.
    await detail.locator('#detail-release-date').fill('2023-02-29');
    await detail.locator('#detail-release-date').blur();
    await detail.getByText('Enter a real calendar date as YYYY-MM-DD.').waitFor();
    await detail.locator('#detail-release-date').fill('2024-02-29');
    await detail.locator('#detail-release-date').blur();

    await detail.locator('#detail-translation-status').selectOption('fan');
    await detail.locator('#detail-development-status').selectOption('ongoing');
    await detail.locator('#detail-language').fill('Japanese, English');
    await detail.locator('#detail-language').blur();
    await detail.locator('#detail-overview').fill('A fully offline manual game description.');
    await detail.locator('#detail-overview').blur();
    await detail.locator('#detail-version').fill('v1.2');
    await detail.locator('#detail-version').blur();

    // Invalid screenshot reference rejected; valid web reference accepted.
    await detail.locator('#detail-user-screenshots').fill('file:///tmp/bad.png');
    await detail.locator('#detail-user-screenshots').blur();
    await detail.getByText('Screenshot links must be http:// or https:// web URLs.').waitFor();
    await detail.locator('#detail-user-screenshots').fill(screenshots);
    await detail.locator('#detail-user-screenshots').blur();

    // Local cover workflow works offline with all sites disabled.
    await detail.getByRole('button', { name: 'Choose image file…' }).click();
    await detail.getByRole('button', { name: 'Remove local cover' }).waitFor();

    // Wait briefly for autosaves to flush, then close.
    await page.waitForTimeout(200);
    await detail.getByRole('button', { name: 'Close' }).click();
    await detail.waitFor({ state: 'detached' });

    // 3. Simulated restart (full reload) with all sites still disabled; check dark and light themes.
    for (const theme of ['dark', 'light']) {
      await page.evaluate(t => {
        localStorage.setItem('wlib-theme', t);
        const layoutMode = t === 'dark' ? 'grid' : 'list';
        localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode }));
        const games = JSON.parse(localStorage.getItem('wlib-mock-games'));
        games[0].thread_completed = 1;
        localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      }, theme);
      await page.reload();
      await page.getByRole('heading', { name: 'Your library' }).waitFor();
      const status = page.locator('[data-game-id] [title="Your status"]').first();
      check((await status.textContent()).trim() === 'Ongoing', theme + ' personal status missing');
      // Give an unfiltered thumbnail time to issue a request before the bridge responds.
      await page.evaluate(async () => {
        const { api } = await import('/src/services/api.ts');
        const get = api.getGameScreenshots.bind(api);
        api.getGameScreenshots = async (...args) => {
          await new Promise(resolve => setTimeout(resolve, 200));
          return get(...args);
        };
      });
      await openGame('Solo Chronicle');
      await detail.waitFor();

      const facts = await detail.getByTestId('detail-facts').innerText();
      // The publisher shows once, in the header line.
      check(!facts.includes('Indie Press') && (await detail.locator('.game-developer').innerText()).includes('Indie Press'), `${theme}: Publisher must show only in the header: ${facts}`);
      check(facts.includes('Feb 29, 2024'), `${theme}: Release date missing on Overview: ${facts}`);
      check(facts.includes('Japanese, English'), `${theme}: Language missing on Overview: ${facts}`);
      check(facts.includes('Fan translation'), `${theme}: Translation status missing on Overview: ${facts}`);
      check(facts.includes('Ongoing'), `${theme}: Development status missing on Overview: ${facts}`);
      check(facts.includes('Your status'), `${theme}: Personal status attribution missing: ${facts}`);
      const synopsis = await detail.getByTestId('detail-synopsis').innerText();
      check(synopsis.includes('A fully offline manual game description.'), `${theme}: Description missing`);
      const personalAvg = await detail.getByTestId('personal-rating-average').innerText();
      check(personalAvg.includes('5.0/5'), `${theme}: Personal rating missing: ${personalAvg}`);
      const thumbnails = detail.locator('.screenshot-strip button');
      await thumbnails.first().scrollIntoViewIfNeeded();
      await detail.locator('.screenshot-strip img').first().evaluate(img => img.decode());
      check(await thumbnails.count() === 1, `${theme}: User screenshot not displayed`);

      // Verify editable values survive reload in Info tab.
      await detail.getByRole('tab', { name: 'Info' }).click();
      check((await detail.locator('#detail-publisher').inputValue()) === 'Indie Press', `${theme}: Publisher not persisted in Info`);
      check((await detail.locator('#detail-release-date').inputValue()) === '2024-02-29', `${theme}: Release date not persisted`);
      check((await detail.locator('#detail-translation-status').inputValue()) === 'fan', `${theme}: Translation status not persisted`);
      check((await detail.locator('#detail-development-status').inputValue()) === 'ongoing', `${theme}: Development status not persisted`);
      check((await detail.locator('#detail-language').inputValue()) === 'Japanese, English', `${theme}: Language not persisted`);
      check((await detail.locator('#detail-overview').inputValue()) === 'A fully offline manual game description.', `${theme}: Description not persisted`);
      check((await detail.locator('#detail-user-screenshots').inputValue()) === screenshots, `${theme}: User screenshots not persisted`);
      check(await detail.getByRole('button', { name: 'Remove local cover' }).isVisible(), `${theme}: Local cover did not survive restart`);

      await detail.getByRole('button', { name: 'Close' }).click();
      await detail.waitFor({ state: 'detached' });
    }

    check(requests.includes('https://cdn.example.com/solo-1.png'), 'Allowed screenshot never loaded');
    check(!requests.some(url => url.includes('f95zone.to')), 'Disabled screenshot was requested');

    // 4. Both actions on the same-title warning must preserve the original record.
    for (const action of ['Open existing', 'Continue']) {
      await page.keyboard.press('Control+n');
      await addDialog.locator('#add-game-title').fill('Solo Chronicle');
      await addDialog.locator('[data-title-warning]').getByRole('button', { name: action }).click();
      if (action === 'Open existing') {
        await detail.getByTestId('detail-facts').waitFor();
        await detail.getByRole('button', { name: 'Close' }).click();
      } else {
        await addDialog.getByRole('button', { name: 'Save to library' }).click();
      }
      await detail.waitFor({ state: 'detached' });
    }
    const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')));
    check(saved.length === 2 && saved[0].id !== saved[1].id, 'Same-title games merged');
    check(saved.filter(game => game.publisher === 'Indie Press').length === 1, 'Manual details lost or copied');
    return 'PASS: fully manual game survived restart in dark and light themes with all sites disabled';
  } finally {
    await page.unroute(fixture, respond);
    await page.evaluate(([g, s, t, c, v]) => {
      v === null ? localStorage.removeItem('wlib-library-view-state') : localStorage.setItem('wlib-library-view-state', v);
      g === null ? localStorage.removeItem('wlib-mock-games') : localStorage.setItem('wlib-mock-games', g);
      s === null ? localStorage.removeItem('wlib-mock-settings') : localStorage.setItem('wlib-mock-settings', s);
      t === null ? localStorage.removeItem('wlib-theme') : localStorage.setItem('wlib-theme', t);
      c === null ? localStorage.removeItem('wlib-mock-choose-cover') : localStorage.setItem('wlib-mock-choose-cover', c);
    }, [prevGames, prevSettings, prevTheme, prevChooseCover, prevView]);
    await page.goto(url);
  }
}
