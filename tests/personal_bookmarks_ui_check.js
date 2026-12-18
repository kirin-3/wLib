// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/personal_bookmarks_ui_check.js.
// Verifies personal bookmark confirmation, labelling, editing, invalid input,
// cancellation without mutating the saved game, focus restoration, removal,
// explicit external opening, hidden primary page action for bookmark-only games,
// and zero automatic requests to bookmark URLs across light, dark, scaled and TV layouts.
async page => {
  const prevGames = await page.evaluate(() => localStorage.getItem('wlib-mock-games'));
  const prevSettings = await page.evaluate(() => localStorage.getItem('wlib-mock-settings'));
  const prevTheme = await page.evaluate(() => localStorage.getItem('wlib-theme'));
  const prevScale = await page.evaluate(() => localStorage.getItem('wlib-interface-scale'));
  const prevTv = await page.evaluate(() => localStorage.getItem('wlib-tv-mode'));
  const url = page.url();
  const fail = message => { throw Error(message); };
  const check = (cond, message) => { if (!cond) fail(message); };

  const bookmarkRequests = [];
  const pageErrors = [];
  const onError = error => pageErrors.push(error.message);
  page.on('pageerror', onError);
  const bookmarkRoute = /^https?:\/\/(?:indie-creator\.example|dev-notes\.example|future-host\.example)\//;
  const routeHandler = async route => {
    bookmarkRequests.push(route.request().url());
    await route.abort();
  };
  await page.route(bookmarkRoute, routeHandler);

  try {
    await page.evaluate(() => {
      const settings = JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}');
      settings.catalog_enabled = false;
      localStorage.setItem('wlib-mock-settings', JSON.stringify(settings));
      localStorage.setItem('wlib-mock-games', JSON.stringify([]));
    });
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.getByRole('heading', { name: 'Your library' }).waitFor();

    // Stub window.open to observe explicit external browser opens without popping tabs.
    await page.evaluate(() => {
      window.__openedBookmarkUrls = [];
      window.__origOpen = window.open;
      window.open = (targetUrl) => {
        window.__openedBookmarkUrls.push(String(targetUrl));
        return null;
      };
    });

    // 1. Add a title-only game in Add Game modal.
    await page.keyboard.press('Control+n');
    const addDialog = page.getByRole('dialog', { name: 'Add game' });
    await addDialog.waitFor();
    await addDialog.locator('#add-game-title').fill('Bookmark Chronicle');
    // An unknown host in the shared input is offered as a bookmark and needs confirmation.
    const lookup = addDialog.locator('#add-game-lookup');
    await lookup.fill('https://future-host.example/news');
    const offer = addDialog.locator('[data-lookup-option="bookmark"]');
    await offer.waitFor();
    await offer.click();
    await addDialog.locator('[data-bookmark-confirm]').waitFor();
    await addDialog.locator('[data-cancel-bookmark]').click();
    check(await lookup.evaluate(el => el === document.activeElement), 'Cancel did not return focus to the shared input');
    const save = addDialog.getByRole('button', { name: 'Save to library' });
    await lookup.fill('');
    await lookup.fill('https://future-host.example/news');
    await offer.waitFor();
    await offer.click();
    await addDialog.locator('#add-game-bookmark-confirm-label').fill('News');
    await addDialog.locator('[data-confirm-bookmark]').click();
    check((await lookup.inputValue()) === '', 'Confirmed address left in the shared input');
    const editDraft = addDialog.getByRole('button', { name: 'Edit bookmark News' });
    await editDraft.click();
    const draftLabel = addDialog.getByLabel('Bookmark label', { exact: true });
    check(await draftLabel.evaluate(el => el === document.activeElement), 'Add did not focus bookmark label');
    await draftLabel.press('Escape');
    check(await editDraft.evaluate(el => el === document.activeElement), 'Add did not restore edit focus');
    await addDialog.getByRole('button', { name: 'Remove bookmark News' }).click();
    await save.click();
    await addDialog.waitFor({ state: 'detached' });

    // 2. Open Game Detail -> Info tab -> Other site pages.
    const card = page.locator('[data-game-id]').filter({ hasText: 'Bookmark Chronicle' }).first();
    await card.waitFor();
    await card.getByText('Bookmark Chronicle', { exact: true }).first().click();
    const detail = page.getByRole('dialog');
    await detail.waitFor();
    await detail.getByRole('tab', { name: 'Info' }).click();

    const siteInput = detail.locator('#detail-site-url');
    const addLinkBtn = detail.getByRole('button', { name: 'Add link' });

    // 3. Unsafe / malformed known URLs explain the error and offer no bookmark fallback.
    for (const [badUrl, expectedText] of [
      ['https://user:pass@indie-creator.example/game', 'username or password'],
      ['javascript:alert(1)', 'http:// and https://'],
      ['https://www.dlsite.com/maniax/work/=/product_id/BAD.html', 'not a supported DLsite page URL'],
    ]) {
      await siteInput.fill(badUrl);
      await addLinkBtn.click();
      await detail.getByTestId('site-link-error').waitFor();
      const errText = (await detail.getByTestId('site-link-error').textContent()) || '';
      check(errText.includes(expectedText), `Expected "${expectedText}", got "${errText}"`);
      check((await detail.getByTestId('detail-bookmark-confirm').count()) === 0, 'Unsafe input offered bookmark fallback');
    }

    // 4. Unknown host triggers explicit confirmation; cancelling changes nothing and restores focus.
    const unknownUrl = 'https://indie-creator.example/game?ref=home#changelog';
    await siteInput.fill(unknownUrl);
    await addLinkBtn.click();
    const confirmBox = detail.getByTestId('detail-bookmark-confirm');
    await confirmBox.waitFor();
    check((await confirmBox.textContent()).includes(unknownUrl), 'Confirmation missing normalized URL');
    const confirmLabelId = await page.evaluate(() => document.activeElement?.id || '');
    check(confirmLabelId === 'detail-bookmark-confirm-label', `Expected focus on confirm label, got ${confirmLabelId}`);

    // Changing the text invalidates the original confirmation.
    await siteInput.fill('https://future-host.example/news');
    await confirmBox.waitFor({ state: 'detached' });
    await siteInput.fill(unknownUrl);
    await addLinkBtn.click();
    await detail.getByTestId('detail-bookmark-confirm-cancel').click();
    await confirmBox.waitFor({ state: 'detached' });
    const afterCancelFocus = await page.evaluate(() => document.activeElement?.id || '');
    check(afterCancelFocus === 'detail-site-url', `Expected focus back on #detail-site-url, got ${afterCancelFocus}`);
    const afterCancelBookmarks = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]')[0].personal_bookmarks);
    check(afterCancelBookmarks.length === 0, 'Cancel must not save any bookmark');

    // 5. Confirm with label -> saved in personal_bookmarks (not links).
    await addLinkBtn.click();
    await confirmBox.waitFor();
    await detail.locator('#detail-bookmark-confirm-label').fill('Creator Devlog');
    await detail.getByTestId('detail-bookmark-confirm-save').click();
    await confirmBox.waitFor({ state: 'detached' });
    const afterConfirmFocus = await page.evaluate(() => document.activeElement?.id || '');
    check(afterConfirmFocus === 'detail-site-url', `Expected focus back on #detail-site-url after save, got ${afterConfirmFocus}`);

    // 6. Add a second bookmark directly via Personal bookmarks inputs.
    await detail.locator('#detail-bookmark-url').fill('https://dev-notes.example/guide#routes');
    await detail.locator('#detail-bookmark-label').fill('Route Guide');
    await detail.getByRole('button', { name: 'Add bookmark' }).click();
    await detail.getByRole('button', { name: 'Open bookmark Route Guide' }).waitFor();

    // 7. Edit first bookmark: invalid input leaves saved game unchanged, cancel restores focus, valid edit saves.
    await detail.getByRole('button', { name: 'Edit bookmark Creator Devlog' }).click();
    check(await detail.getByLabel('Edit bookmark label').evaluate(el => el === document.activeElement), 'Detail did not focus bookmark label');
    const editUrlInput = detail.getByLabel('Edit bookmark URL');
    await editUrlInput.fill('https://user:pass@indie-creator.example/game');
    await detail.getByTestId('bookmark-edit-save').click();
    await detail.getByTestId('bookmark-edit-error').waitFor();
    const afterBadEdit = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]')[0].personal_bookmarks[0]);
    check(afterBadEdit.url === unknownUrl, 'Invalid edit must not change saved bookmark');

    await detail.getByTestId('bookmark-edit-cancel').click();
    const afterCancelEditFocus = await page.evaluate(() => document.activeElement?.getAttribute('data-bookmark-edit') || '');
    check(afterCancelEditFocus === '0', `Expected focus back on Edit button 0, got ${afterCancelEditFocus}`);

    await detail.getByRole('button', { name: 'Edit bookmark Creator Devlog' }).click();
    await detail.getByLabel('Edit bookmark label').fill('Updated Devlog');
    await detail.getByTestId('bookmark-edit-save').click();
    await detail.getByRole('button', { name: 'Open bookmark Updated Devlog' }).waitFor();

    // 8. Overview tab shows both bookmarks separately and hides the primary game page action.
    await detail.getByRole('tab', { name: 'Overview' }).click();
    const overviewSection = detail.getByTestId('overview-personal-bookmarks');
    await overviewSection.waitFor();
    check((await detail.getByRole('button', { name: /^Open (?:F95|LC|DLsite|VNDB|Ryuugames|store) /i }).count()) === 0, 'Primary game page action must stay hidden for bookmark-only games');
    await overviewSection.getByRole('button', { name: 'Updated Devlog' }).click();
    await overviewSection.getByRole('button', { name: 'Route Guide' }).click();
    const openedUrls = await page.evaluate(() => window.__openedBookmarkUrls);
    check(
      openedUrls.length === 2 &&
      openedUrls[0] === unknownUrl &&
      openedUrls[1] === 'https://dev-notes.example/guide#routes',
      `Unexpected opened URLs: ${JSON.stringify(openedUrls)}`,
    );

    // 9. Remove second bookmark and verify persistence.
    await detail.getByRole('tab', { name: 'Info' }).click();
    await detail.getByRole('button', { name: 'Remove bookmark Route Guide' }).click();
    await page.waitForTimeout(150);
    const savedGame = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]')[0]);
    check(savedGame.links.length === 0, 'Bookmarks must never enter game links');
    check(
      savedGame.personal_bookmarks.length === 1 &&
      savedGame.personal_bookmarks[0].label === 'Updated Devlog' &&
      savedGame.personal_bookmarks[0].url === unknownUrl,
      `Unexpected saved bookmarks: ${JSON.stringify(savedGame.personal_bookmarks)}`,
    );

    // 10. Verify light, dark, scaled and TV layouts render without horizontal overflow.
    for (const cfg of [
      { theme: 'dark', scale: '100', tv: 'off' },
      { theme: 'light', scale: '100', tv: 'off' },
      { theme: 'dark', scale: '130', tv: 'off' },
      { theme: 'dark', scale: '100', tv: 'on' },
    ]) {
      await page.evaluate(({ theme, scale, tv }) => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-interface-scale', scale);
        localStorage.setItem('wlib-tv-mode', tv);
      }, cfg);
      await page.reload();
      await card.getByText('Bookmark Chronicle', { exact: true }).first().click();
      await detail.getByRole('tab', { name: 'Info' }).click();
      const section = detail.getByTestId('detail-personal-bookmarks');
      await section.getByRole('button', { name: 'Open bookmark Updated Devlog' }).waitFor();
      const layout = await section.evaluate(el => ({
        light: document.documentElement.classList.contains('light'),
        tv: document.documentElement.classList.contains('tv-mode'),
        scale: Number(document.documentElement.style.getPropertyValue('--ui-scale')),
        overflow: el.scrollWidth - el.clientWidth,
      }));
      check(layout.light === (cfg.theme === 'light') && layout.tv === (cfg.tv === 'on') &&
        layout.scale === (layout.tv ? 1.5 : Number(cfg.scale) / 100) && layout.overflow <= 1,
        'Unexpected bookmark layout ' + JSON.stringify({ cfg, layout }));
    }

    check(pageErrors.length === 0, 'Browser errors: ' + pageErrors.join(', '));
    // 11. Zero automatic network requests to any bookmark URL during the whole flow.
    check(bookmarkRequests.length === 0, `Unexpected automatic requests to bookmarks: ${JSON.stringify(bookmarkRequests)}`);

    await detail.getByRole('button', { name: 'Close' }).click();
    await detail.waitFor({ state: 'detached' });
    return {
      ok: true,
      openedUrls,
      bookmarkRequests: bookmarkRequests.length,
      savedBookmarks: savedGame.personal_bookmarks,
    };
  } finally {
    page.off('pageerror', onError);
    await page.unroute(bookmarkRoute, routeHandler);
    await page.evaluate(({ prevGames, prevSettings, prevTheme, prevScale, prevTv }) => {
      if (window.__origOpen) window.open = window.__origOpen;
      const restore = (k, v) => (v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v));
      restore('wlib-mock-games', prevGames);
      restore('wlib-mock-settings', prevSettings);
      restore('wlib-theme', prevTheme);
      restore('wlib-interface-scale', prevScale);
      restore('wlib-tv-mode', prevTv);
    }, { prevGames, prevSettings, prevTheme, prevScale, prevTv });
    await page.reload();
  }
}
