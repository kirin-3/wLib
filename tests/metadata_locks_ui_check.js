// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/metadata_locks_ui_check.js.
// Verifies whole-game and field lock toggles, nested lock preservation,
// accessible descriptions, reset guards, unlock vs explicit reset, inline save
// failure recovery, the lock marks beside locked fields (Overview and Info) that
// lead to the one lock list, light/dark/scaled/TV layouts, and the "Where fields
// come from" comparison (follow, undo, unavailable, copy, reset, locked field).
async page => {
  const prevGames = await page.evaluate(() => localStorage.getItem('wlib-mock-games'));
  const prevSettings = await page.evaluate(() => localStorage.getItem('wlib-mock-settings'));
  const prevFail = await page.evaluate(() => localStorage.getItem('wlib-mock-lock-save-fail'));
  const prevTheme = await page.evaluate(() => localStorage.getItem('wlib-theme'));
  const prevScale = await page.evaluate(() => localStorage.getItem('wlib-interface-scale'));
  const prevTv = await page.evaluate(() => localStorage.getItem('wlib-tv-mode'));
  const prevOrders = await page.evaluate(() => localStorage.getItem('wlib-mock-field-orders'));
  const url = page.url();
  const fail = message => { throw Error(message); };
  const check = (cond, message) => { if (!cond) fail(message); };

  const pageErrors = [];
  const onError = error => pageErrors.push(error.message);
  page.on('pageerror', onError);
  const images = /^https:\/\/example\.com\//;
  const image = route => route.fulfill({
    contentType: 'image/svg+xml',
    body: '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"/>',
  });
  await page.route(images, image);

  try {
    await page.evaluate(() => {
      localStorage.removeItem('wlib-mock-lock-save-fail');
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        {
          id: 901,
          title: 'Source Title',
          exe_path: '/games/lock-demo/game.exe',
          ownership: 'owned',
          f95_url: 'https://f95zone.to/threads/lock-demo.90100/',
          developer: 'Studio Source',
          engine: "Ren'Py",
          cover_image_path: 'https://example.com/cover.jpg',
          overview: 'Initial overview',
          language: 'English',
          rating: '4.6/5 (312 reviews)',
          rating_count: 312,
          rating_site: 'f95',
          tags: '3dcg, rpg',
          screenshots: ['https://example.com/s1.jpg'],
          metadata_locked: false,
          locked_fields: [],
        },
      ]));
    });
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.getByRole('heading', { name: 'Your library' }).waitFor();

    // Open Game Detail -> Info tab.
    const card = page.locator('[data-game-id="901"]').first();
    await card.waitFor();
    await card.getByText('Source Title', { exact: true }).first().click();
    const detail = page.getByRole('dialog');
    await detail.waitFor();
    await detail.getByRole('tab', { name: 'Info' }).click();

    // The lock list is closed at the end of Info; no field has a Lock button.
    const openLocks = async () => {
      const toggle = detail.getByTestId('metadata-locks-toggle');
      if (await toggle.getAttribute('aria-expanded') !== 'true') await toggle.click();
    };
    check(await detail.locator('[data-testid^="lock-field-"], [data-testid^="lock-mark-"]').count() === 0, 'Lock controls show without a lock');
    check((await detail.getByTestId('metadata-locks-summary').innerText()) === 'Nothing is locked', 'The closed list must say that nothing is locked');
    check(await detail.locator('#game-detail-panel-Info').evaluate(el => el.lastElementChild.querySelector('[data-testid="metadata-protection-card"]') !== null), 'Metadata protection must be last in Info');
    await openLocks();
    check(await detail.locator('[data-testid^="lock-field-"]').count() === 12, 'The list must hold every lock');

    // 1. Edit Title manually so Reset appears.
    const titleInput = detail.locator('#detail-title');
    await titleInput.fill('Manual Custom Title');
    await titleInput.press('Enter');
    const resetTitleBtn = detail.getByTestId('reset-field-title');
    await resetTitleBtn.waitFor();
    check(!(await resetTitleBtn.isDisabled()), 'Unlocked edited title should have enabled Reset');

    // 2. Lock title and cover individually; Reset on title must disable with explanation.
    const lockTitleBtn = detail.getByTestId('lock-field-title');
    const lockCoverBtn = detail.getByTestId('lock-field-cover_image_path');
    const lockDevBtn = detail.getByTestId('lock-field-developer');

    // A failed list save must roll back before another field can submit the list.
    await page.evaluate(() => {
      window.pywebview = { api: { update_game: () => new Promise(resolve => {
        window.failTitleLock = () => {
          delete window.pywebview;
          resolve({ success: false, error: 'Failed to save title lock.' });
        };
      }) } };
    });
    await lockTitleBtn.click();
    await page.waitForFunction(() => !!window.failTitleLock);
    check(await lockCoverBtn.isDisabled(), 'Another field could save a pending lock');
    await page.evaluate(() => window.failTitleLock());
    await detail.getByTestId('lock-error-title').waitFor();
    check(await lockTitleBtn.getAttribute('aria-pressed') === 'false', 'Failed lock did not roll back');
    await lockTitleBtn.click();
    check((await lockTitleBtn.getAttribute('aria-pressed')) === 'true', 'Title lock did not activate');
    check(await resetTitleBtn.isDisabled(), 'Locked title must disable Reset');
    check((await resetTitleBtn.getAttribute('data-reset-locked')) === 'true', 'Reset missing data-reset-locked');
    const titleDescId = await resetTitleBtn.getAttribute('aria-describedby');
    check(!!titleDescId, 'Disabled Reset must have aria-describedby');
    const titleDescText = await detail.locator(`#${titleDescId}`).textContent();
    check(/unlock title/i.test(titleDescText || ''), `Unexpected direct lock description: ${titleDescText}`);

    await lockCoverBtn.click();
    check((await lockCoverBtn.getAttribute('aria-pressed')) === 'true', 'Cover lock did not activate');

    // 3. Toggle Lock all metadata ON -> masks and preserves nested field locks.
    const lockAllBtn = detail.getByTestId('lock-all-metadata-toggle');
    await lockAllBtn.click();
    check((await lockAllBtn.getAttribute('aria-checked')) === 'true', 'Lock all metadata did not turn on');
    check(await lockCoverBtn.isDisabled(), 'Individual lock must disable under Lock all metadata');
    check(await lockDevBtn.isDisabled(), 'Unlocked individual field must disable under Lock all metadata');
    check((await lockDevBtn.getAttribute('data-locked')) === 'true', 'Developer must appear protected under Lock all');
    const masterDescText = await detail.locator('#detail-lock-all-desc').textContent();
    check(/2 individual field locks/i.test(masterDescText || ''), `Expected nested count in lock-all desc: ${masterDescText}`);
    const titleMasterDesc = await detail.locator(`#${titleDescId}`).textContent();
    check(/Lock all metadata/i.test(titleMasterDesc || ''), `Expected Lock all metadata in reset desc: ${titleMasterDesc}`);

    // 4. Turn Lock all metadata OFF -> title and cover stay locked, developer unlocks.
    await lockAllBtn.click();
    check((await lockAllBtn.getAttribute('aria-checked')) === 'false', 'Lock all metadata did not turn off');
    check((await lockTitleBtn.getAttribute('data-lock-direct')) === 'true', 'Title lock was not preserved');
    check((await lockCoverBtn.getAttribute('data-lock-direct')) === 'true', 'Cover lock was not preserved');
    check((await lockDevBtn.getAttribute('data-locked')) === 'false', 'Developer did not unlock after Lock all off');
    check(!(await lockDevBtn.isDisabled()), 'Developer lock button stayed disabled after Lock all off');

    // 5. Unlock title -> manual edit remains until explicit Reset.
    await lockTitleBtn.click();
    check((await lockTitleBtn.getAttribute('aria-pressed')) === 'false', 'Title did not unlock');
    check((await titleInput.inputValue()) === 'Manual Custom Title', 'Unlocking title overwrote manual edit');
    check(!(await resetTitleBtn.isDisabled()), 'Unlocking title did not re-enable Reset');

    // Explicit Reset restores source value.
    await resetTitleBtn.click();
    await page.waitForFunction(
      () => document.querySelector('#detail-title')?.value === 'Source Title',
      null,
      { timeout: 5000 },
    );

    // 6. Inline save failure restores previous state without toast.
    await page.evaluate(() => localStorage.setItem('wlib-mock-lock-save-fail', 'metadata_locked'));
    await lockAllBtn.click();
    const masterErr = detail.getByTestId('lock-error-metadata_locked');
    await masterErr.waitFor();
    check((await lockAllBtn.getAttribute('aria-checked')) === 'false', 'Failed lock-all toggle did not revert');

    await page.evaluate(() => localStorage.setItem('wlib-mock-lock-save-fail', 'locked_fields'));
    await lockDevBtn.click();
    const devErr = detail.getByTestId('lock-error-developer');
    await devErr.waitFor();
    check((await lockDevBtn.getAttribute('aria-pressed')) === 'false', 'Failed field lock toggle did not revert');
    await page.evaluate(() => localStorage.removeItem('wlib-mock-lock-save-fail'));

    // 7. A mark beside a locked field leads to its lock; Overview has no Lock buttons.
    await detail.getByRole('tab', { name: 'Overview' }).click();
    check(await detail.locator('#game-detail-panel-Overview [data-testid^="lock-"]').count() === 0, 'Overview shows locks without a lock');
    await detail.getByRole('tab', { name: 'Info' }).click();
    await openLocks();
    for (const key of ['rating', 'tags', 'screenshots']) {
      await detail.getByTestId('lock-field-' + key).click();
      await page.waitForFunction(k => document.querySelector(`[data-testid="lock-field-${k}"]`)?.getAttribute('aria-pressed') === 'true', key);
    }
    check((await detail.getByTestId('metadata-locks-summary').innerText()) === 'Locked: Cover image, Tags, Screenshots and 1 more', 'The summary must name the locks: ' + await detail.getByTestId('metadata-locks-summary').innerText());
    await detail.getByRole('tab', { name: 'Overview' }).click();
    for (const key of ['rating', 'tags', 'screenshots']) {
      const mark = detail.locator('#game-detail-panel-Overview').getByTestId('lock-mark-' + key);
      check(/is locked\. Show metadata protection$/.test(await mark.getAttribute('aria-label') || ''), key + ': the mark must say what it does');
      await mark.focus();
      await page.keyboard.press('Enter');
      await page.waitForFunction(k => document.activeElement?.getAttribute('data-testid') === 'lock-field-' + k, key);
      if (key === 'tags') await page.keyboard.press('Escape');
      else await detail.getByTestId('info-return').click();
      await page.waitForFunction(k => document.activeElement?.getAttribute('data-testid') === 'lock-mark-' + k, key);
    }
    // Someone who edits a locked field reads what the lock means, and the edit saves.
    await detail.getByTestId('tags-edit-toggle').click();
    check(await detail.locator('#game-detail-panel-Overview #lock-note-tags').isVisible(), 'Editing locked tags must explain the lock');
    await detail.getByLabel('New tag').fill('mine');
    await detail.getByLabel('New tag').press('Enter');
    await page.waitForFunction(() => /mine/.test(JSON.parse(localStorage.getItem('wlib-mock-games'))[0].tags));
    await detail.getByRole('tab', { name: 'Info' }).click();
    const note = detail.locator('#game-detail-panel-Info #lock-note-cover_image_path');
    check(!(await note.isVisible()), 'The note must wait for the edit');
    await detail.locator('#detail-cover').focus();
    check(await note.isVisible() && await detail.locator('#detail-cover').getAttribute('aria-describedby') === 'lock-note-cover_image_path', 'Editing a locked field must explain the lock');
    await detail.getByTestId('lock-mark-cover_image_path').click();
    await page.waitForFunction(() => document.activeElement?.getAttribute('data-testid') === 'lock-field-cover_image_path');
    check(await detail.getByTestId('info-return').count() === 0, 'A mark in Info offers no way back to Overview');

    // 8. Check light, dark, scaled, and TV layouts.
    for (const cfg of [
      { theme: 'light', scale: '100', tv: 'off' },
      { theme: 'dark', scale: '100', tv: 'off' },
      { theme: 'dark', scale: '130', tv: 'off' },
      { theme: 'dark', scale: '100', tv: 'on' },
    ]) {
      await page.evaluate(({ theme, scale, tv }) => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-interface-scale', scale);
        localStorage.setItem('wlib-tv-mode', tv);
      }, cfg);
      await page.reload();
      await card.getByText('Source Title', { exact: true }).first().click();
      await detail.getByRole('tab', { name: 'Info' }).click();
      const protection = detail.getByTestId('metadata-protection-card');
      await protection.waitFor();
      await openLocks();
      const layout = await protection.evaluate(el => ({
        light: document.documentElement.classList.contains('light'),
        tv: document.documentElement.classList.contains('tv-mode'),
        scale: Number(document.documentElement.style.getPropertyValue('--ui-scale')),
        overflow: el.scrollWidth - el.clientWidth,
      }));
      check(layout.light === (cfg.theme === 'light') && layout.tv === (cfg.tv === 'on') &&
        layout.scale === (layout.tv ? 1.5 : Number(cfg.scale) / 100) && layout.overflow <= 1,
        'Unexpected protection layout ' + JSON.stringify({ cfg, layout }));
      for (const key of ['rating', 'tags', 'screenshots', 'cover_image_path']) {
        check(await detail.getByTestId('lock-field-' + key).getAttribute('aria-pressed') === 'true',
          'Lock lost after reload for ' + key);
      }
    }

    // 9. Where fields come from: compare, follow, undo, unavailable choice,
    // copy, reset and lock (configure-metadata-preferences).
    await page.evaluate(() => {
      localStorage.setItem('wlib-theme', 'dark');
      localStorage.setItem('wlib-interface-scale', '100');
      localStorage.setItem('wlib-tv-mode', 'off');
      localStorage.setItem('wlib-mock-field-orders', '{}');
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ sources_off: [] }));
      localStorage.setItem('wlib-mock-games', JSON.stringify([{
        id: 902,
        title: 'Compare Title',
        exe_path: '/games/compare/game.exe',
        ownership: 'owned',
        f95_url: 'https://f95zone.to/threads/compare.90200/',
        developer: 'Studio Compare',
        overview: 'Initial overview',
        links: [
          { source: 'dlsite', id: 'RJ01234567', url: 'https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html' },
          { source: 'vndb', id: 'v17', url: 'https://vndb.org/v17' },
        ],
        metadata_locked: false,
        locked_fields: [],
      }]));
    });
    const openCompare = async () => {
      await page.reload();
      const compareCard = page.locator('[data-game-id="902"]').first();
      await compareCard.waitFor();
      await compareCard.getByText('Compare Title', { exact: true }).first().click();
      await detail.getByRole('tab', { name: 'Info' }).click();
      const toggle = detail.getByTestId('field-sources-toggle');
      await toggle.focus();
      await page.keyboard.press('Enter');
      check(await toggle.getAttribute('aria-expanded') === 'true', 'Enter must open Where fields come from');
    };
    const reason = field => detail.getByTestId('field-reason-' + field).innerText();
    const compare = async field => {
      const button = detail.getByTestId('field-compare-' + field);
      if (await button.getAttribute('aria-expanded') !== 'true') await button.click();
    };
    await openCompare();
    await compare('title');
    const sites = await detail.locator('#field-sources-compare-title li').evaluateAll(items => items.map(item => item.dataset.site));
    check(sites.join() === 'f95,dlsite,vndb', 'Compare lists each listing: ' + sites.join());
    await detail.getByTestId('field-follow-title-dlsite').click();
    await detail.getByTestId('field-inherit-title').waitFor();
    check((await reason('title')).startsWith('Follows DLsite'), 'Follow explains its choice: ' + await reason('title'));
    await page.getByRole('button', { name: 'Undo' }).last().click();
    await detail.getByTestId('field-inherit-title').waitFor({ state: 'detached' });
    check(!(await reason('title')).startsWith('Follows'), 'Undo removes the choice');

    await compare('title');
    await detail.getByTestId('field-follow-title-vndb').click();
    await detail.getByTestId('field-inherit-title').waitFor();
    await page.evaluate(() => localStorage.setItem('wlib-mock-settings', JSON.stringify({ sources_off: ['vndb'] })));
    await openCompare();
    const dormant = await reason('title');
    // A choice of a site turned off is not named (redesign-game-source-management).
    check(dormant.startsWith('Your chosen source is not available on this device.') && dormant.includes('From F95Zone') && !dormant.includes('VNDB'),
      'Unavailable choice is explained: ' + dormant);
    check(await detail.getByTestId('field-inherit-title').count() === 1, 'Inherit stays for a hidden choice');
    await detail.getByTestId('field-inherit-title').click();
    await detail.getByTestId('field-inherit-title').waitFor({ state: 'detached' });

    await compare('overview');
    await detail.getByTestId('field-copy-overview-f95').click();
    await detail.getByTestId('field-reset-overview').waitFor();
    check((await reason('overview')).startsWith('Your copied value'), 'Copy marks the value as yours');
    check(!(await detail.getByTestId('field-copy-rating-f95').count()), 'Site ratings have no Copy');
    await detail.getByTestId('field-reset-overview').click();
    await detail.getByTestId('field-reset-overview').waitFor({ state: 'detached' });
    check(!(await reason('overview')).startsWith('Your copied value'), 'Reset ends the copy');

    // The comparison has no Lock button: a locked field shows the mark.
    check(await detail.getByTestId('field-lock-developer').count() === 0, 'An unlocked field shows a mark');
    await openLocks();
    await detail.getByTestId('lock-field-developer').click();
    await detail.getByTestId('field-lock-developer').waitFor();
    await compare('developer');
    check(await detail.getByTestId('field-follow-developer-dlsite').isDisabled(), 'A locked field cannot follow a source');
    await detail.getByTestId('field-lock-developer').getByRole('button').click();
    await page.waitForFunction(() => document.activeElement?.getAttribute('data-testid') === 'lock-field-developer');
    await page.keyboard.press('Enter');
    await detail.getByTestId('field-lock-developer').waitFor({ state: 'detached' });

    for (const cfg of [{ theme: 'light', scale: '100', tv: 'off' }, { theme: 'dark', scale: '150', tv: 'off' }]) {
      await page.evaluate(({ theme, scale, tv }) => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-interface-scale', scale);
        localStorage.setItem('wlib-tv-mode', tv);
      }, cfg);
      await openCompare();
      await compare('title');
      const box = detail.getByTestId('field-sources');
      const overflow = await box.evaluate(el => el.scrollWidth - el.clientWidth);
      check(overflow <= 1, 'Comparison fits at ' + JSON.stringify(cfg));
      const color = await detail.getByTestId('field-reason-title').evaluate(el => getComputedStyle(el).color);
      check(color !== 'rgba(0, 0, 0, 0)', 'Reason text is visible at ' + JSON.stringify(cfg));
    }

    check(pageErrors.length === 0, `Page errors: ${pageErrors.join('; ')}`);
    return { ok: true, checked: ['field-locks', 'nested-lock-all', 'reset-guards', 'unlock-vs-reset', 'inline-errors', 'lock-marks', 'layouts', 'field-sources'] };
  } finally {
    page.off('pageerror', onError);
    await page.unroute(images, image);
    await page.evaluate(({ prevGames, prevSettings, prevFail, prevTheme, prevScale, prevTv, prevOrders }) => {
      if (prevGames === null) localStorage.removeItem('wlib-mock-games');
      else localStorage.setItem('wlib-mock-games', prevGames);
      if (prevSettings === null) localStorage.removeItem('wlib-mock-settings');
      else localStorage.setItem('wlib-mock-settings', prevSettings);
      if (prevFail === null) localStorage.removeItem('wlib-mock-lock-save-fail');
      else localStorage.setItem('wlib-mock-lock-save-fail', prevFail);
      if (prevTheme === null) localStorage.removeItem('wlib-theme');
      else localStorage.setItem('wlib-theme', prevTheme);
      if (prevScale === null) localStorage.removeItem('wlib-interface-scale');
      else localStorage.setItem('wlib-interface-scale', prevScale);
      if (prevTv === null) localStorage.removeItem('wlib-tv-mode');
      else localStorage.setItem('wlib-tv-mode', prevTv);
      if (prevOrders === null) localStorage.removeItem('wlib-mock-field-orders');
      else localStorage.setItem('wlib-mock-field-orders', prevOrders);
    }, { prevGames, prevSettings, prevFail, prevTheme, prevScale, prevTv, prevOrders });
    await page.reload();
  }
}
