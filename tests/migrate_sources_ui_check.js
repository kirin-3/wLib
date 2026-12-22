// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite mock session with playwright-cli run-code.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = [
    'wlib-mock-games',
    'wlib-mock-settings',
    'wlib-mock-migrate',
    'wlib-mock-migrate-catalog',
    'wlib-library-view-state',
    'wlib-theme',
    'wlib-ui-motion',
    'wlib-interface-scale',
  ];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
      localStorage.setItem('wlib-ui-motion', 'off');
      localStorage.setItem('wlib-mock-migrate', 'mixed');
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        {
          id: 1,
          title: 'Quest',
          exe_path: '/games/Quest/Game.exe',
          version: '1.02',
        },
        {
          id: 2,
          title: 'Being a DIK',
          exe_path: '/games/BeingADIK/Game.exe',
          version: '1.02',
          f95_url: 'https://f95zone.to/threads/990002/',
          latest_version: '0.99',
          source_issues: ['source_gone'],
        },
        {
          id: 3,
          title: 'Dead Fallback',
          exe_path: '/games/DeadFallback/Game.exe',
          version: '1.0',
          f95_url: 'https://f95zone.to/threads/990003/',
          links: [{ source: 'ryuugames', id: '42', url: 'https://www.ryuugames.com/?p=42' }],
          source_issues: ['source_gone'],
        },
      ]));
      localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode: 'list', isFiltersCollapsed: true }));
    });
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.reload();

    // Enter select mode, pick one game so the bulk bar opens, then Select all and open Metadata -> Find or change sources.
    await page.getByRole('button', { name: 'Select', exact: true }).click();
    await page.locator('[data-game-id="1"]').click();
    await page.getByRole('button', { name: 'Select all', exact: true }).click();
    const metadataBtn = page.locator('[data-bulk-menu="metadata"]');
    if (await metadataBtn.count()) {
      await metadataBtn.click();
    } else {
      await page.locator('[data-bulk-menu="actions"]').click();
      await page.locator('[data-bulk-group="metadata"]').click();
    }
    const migrateItem = page.getByRole('menuitem', { name: /Find or change sources/i });
    await migrateItem.waitFor({ state: 'visible' });
    await migrateItem.click();

    const dialog = page.getByRole('dialog', { name: 'Review source links' });
    await dialog.waitFor({ state: 'visible' });

    // Row 1 (Add, unsure "Quest"): mode tag Add, starts at None of these, candidate shows installed + catalog versions & "will be skipped".
    const row1 = dialog.locator('[data-review-game-id="1"]');
    check((await row1.locator('[data-review-mode-tag]').innerText()).trim() === 'Add', 'row 1 mode tag Add');
    check(await row1.locator('input[value=""]').isChecked(), 'row 1 starts at None of these');
    const row1Text = await row1.innerText();
    check(row1Text.includes('Installed: 1.02') && row1Text.includes('Catalog: Ep.3 v0.5') && row1Text.includes('will be skipped'), `row 1 version skip text missing: ${row1Text}`);

    // Row 2 (Replace, sure "Being a DIK"): mode tag Replace, sure candidate preselected, has Unlink only option.
    const row2 = dialog.locator('[data-review-game-id="2"]');
    check((await row2.locator('[data-review-mode-tag]').innerText()).trim() === 'Replace', 'row 2 mode tag Replace');
    check(await row2.locator('input[value="g:beingadik"]').isChecked(), 'row 2 sure replace preselected');
    check(await row2.locator('input[value="__unlink__"]').count() === 1, 'row 2 offers Unlink only');

    // Row 3 (Replace -> switch to Unlink only): mode tag switches to Unlink.
    const row3 = dialog.locator('[data-review-game-id="3"]');
    await row3.locator('input[value="__unlink__"]').check();
    check((await row3.locator('[data-review-mode-tag]').innerText()).trim() === 'Unlink', 'row 3 mode tag Unlink');

    // Pick a candidate on row 1 (Quest of Shadows, Ep.3 v0.5 -> skipped version).
    await row1.locator('input[value="g:quest1"]').check();

    // Verify light, dark, and larger interface scale (130%) keep the dialog visible without horizontal overflow.
    for (const [theme, scale] of [['light', 100], ['dark', 100], ['light', 130], ['dark', 130]]) {
      await page.evaluate(async ([t, s]) => {
        document.documentElement.classList.toggle('light', t === 'light');
        const { setInterfaceScale } = await import('/src/utils/interfaceScalePreference.ts');
        setInterfaceScale(s);
      }, [theme, scale]);
      const box = await dialog.boundingBox();
      check(box !== null && box.width > 200 && box.height > 200, `dialog visible in ${theme} @ ${scale}`);
    }
    await page.evaluate(async () => (await import('/src/utils/interfaceScalePreference.ts')).setInterfaceScale(100));

    // Apply all three (add + replace + unlink) as one undoable step.
    await dialog.getByRole('button', { name: 'Apply selected', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });

    // Toast reports updated count + skipped versions and offers Undo.
    const undoBtn = page.getByRole('button', { name: 'Undo', exact: true });
    await undoBtn.waitFor({ state: 'visible' });
    const toastText = await page.locator('[role="status"], [role="alert"], .toast').first().innerText().catch(() => '');
    check(toastText.includes('3 games') && toastText.includes('version'), `toast should report 3 games and skipped versions: ${toastText}`);

    // Confirm stored mock games reflect add, replace, unlink.
    const afterApply = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]'));
    const g1 = afterApply.find(g => g.id === 1);
    const g2 = afterApply.find(g => g.id === 2);
    const g3 = afterApply.find(g => g.id === 3);
    check(g1.f95_url === 'https://f95zone.to/threads/210001/' && g1.skipped_version === 'Ep.3 v0.5', 'g1 added + version skipped');
    check(g2.f95_url === 'https://f95zone.to/threads/41008/' && g2.skipped_version === 'Ep.3 v0.5', 'g2 replaced + version skipped');
    check(!g3.f95_url && g3.links.length === 1 && g3.links[0].source === 'ryuugames', 'g3 unlinked and kept ryuugames');

    // Click Undo and verify all three return to their exact prior state.
    await undoBtn.click();
    await page.waitForFunction(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      const a = list.find(g => g.id === 1);
      const b = list.find(g => g.id === 2);
      const c = list.find(g => g.id === 3);
      return !a?.f95_url && b?.f95_url === 'https://f95zone.to/threads/990002/' && c?.f95_url === 'https://f95zone.to/threads/990003/';
    });

    // Other listings in Game Detail (support-multiple-source-listings).
    // Game 2 (F95 990002) has two Anime-Sharing threads of its work (2190002
    // Japanese, 2090002 English), a bundle thread and a second F95 thread
    // 9900029 that game 4 already owns.
    await page.evaluate(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      list.push({ id: 4, title: 'Owner', exe_path: '/games/Owner/Game.exe', f95_url: 'https://f95zone.to/threads/9900029/' });
      localStorage.setItem('wlib-mock-games', JSON.stringify(list));
      localStorage.setItem('wlib-mock-migrate-catalog', JSON.stringify([
        { key: 'f95:9900029', title: 'Being a DIK EN', f95_id: 9900029, lc_id: null },
      ]));
    });
    await page.reload();
    await page.locator('[data-game-id="2"]').click();
    const detail = page.getByRole('dialog').first();
    const listings = detail.locator('[data-testid="source-listings"]');
    const chosen = () => page.evaluate(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      return list.find(g => g.id === 2)?.source_listings ?? null;
    });
    // The compact summary shows roles; listings open only on request
    // (redesign-game-source-management).
    await detail.getByTestId('sources-manage-toggle').click();
    const summaryRow = detail.locator('[data-summary-site="f95"]');
    await summaryRow.waitFor();
    check(await summaryRow.locator('.source-primary-badge').count() === 1 && (await summaryRow.locator('[data-source-roles]').innerText()).trim().length > 0, 'the summary names roles');
    check(await listings.evaluate(el => !el.open), 'listings stay closed until asked for');
    const alternates = summaryRow.locator('[data-summary-alternates]');
    check(/^\d+ more on F95Zone$/.test((await alternates.innerText()).trim()), 'the count of a row names its site');
    check(/^All other listings\s*\(\d+\)$/.test((await listings.locator('summary').innerText()).trim()), 'the count of all sites says so');
    await alternates.focus();
    await page.keyboard.press('Enter');
    await listings.waitFor();
    check(await listings.evaluate(el => el.open), 'the alternate listings button opens Other listings');
    await page.waitForFunction(() => document.activeElement?.matches('[data-testid="source-listings"] > summary'));
    // Controller: back out after inspecting; focus returns, nothing is saved.
    const controller = async action => page.evaluate(async action => {
      const modality = await import('/src/utils/inputModality.ts');
      modality.setInputModality('controller');
      const module = await import('/src/utils/controllerActions.ts');
      module.dispatchController(action, () => {});
    }, action);
    await listings.locator('[data-listing="animesharing:2090002"] [data-listing-use]').focus();
    await controller({ type: 'back' });
    await page.waitForFunction(() => document.activeElement?.hasAttribute('data-summary-alternates'));
    check(await listings.evaluate(el => !el.open) && await detail.isVisible(), 'Back closes the listings, not Sources or the dialog');
    check(await chosen() === null, 'backing out changes no preference');
    await page.evaluate(async () => (await import('/src/utils/inputModality.ts')).setInputModality('pointer'));
    // Change source…: closing its review gives focus back to the button.
    const migrateButton = detail.getByTestId('migrate-source-btn');
    await migrateButton.focus();
    await page.keyboard.press('Enter');
    const review = page.getByRole('dialog').filter({ hasNot: page.locator('[data-testid="game-sources-section"]') }).last();
    await review.waitFor();
    await page.keyboard.press('Escape');
    await review.waitFor({ state: 'hidden' });
    await page.waitForFunction(() => document.activeElement?.getAttribute('data-testid') === 'migrate-source-btn');
    check(await detail.isVisible(), 'Escape closes only the migrate review');
    await alternates.focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.activeElement?.matches('[data-testid="source-listings"] > summary'));
    const listingSite = listings.locator('[data-listing-site="animesharing"]');
    const ambiguous = listingSite.locator('[data-listing="animesharing:1990002"]');
    check(await ambiguous.locator('[data-listing-use]').count() === 0, 'an ambiguous listing has no Use');
    check((await ambiguous.innerText()).includes('Several works'), 'ambiguous listing label');

    // Keyboard selection: focus Use on the English thread and press Enter.
    const english = listingSite.locator('[data-listing="animesharing:2090002"]');
    await english.locator('[data-listing-use]').focus();
    await page.keyboard.press('Enter');
    await english.locator('.source-primary-badge', { hasText: 'In use' }).waitFor();
    check(JSON.stringify(await chosen()) === '{"animesharing":"2090002"}', 'keyboard Use saved the choice');
    check((await english.innerText()).includes('Your choice'), 'the chosen listing is marked');
    const listingUndo = page.getByRole('button', { name: 'Undo', exact: true }).last();
    await listingUndo.waitFor({ state: 'visible' });
    await listingUndo.click();
    await page.waitForFunction(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      return (list.find(g => g.id === 2)?.source_listings ?? null) === null;
    });
    await english.locator('[data-listing-use]').waitFor();

    // A second press while the first request runs changes nothing more.
    await listingSite.evaluate(el => {
      for (const button of el.querySelectorAll('[data-listing-use]')) button.click();
    });
    await listingSite.locator('.source-primary-badge', { hasText: 'In use' }).waitFor();
    const afterDouble = await chosen();
    check(afterDouble?.animesharing === '2090002', `one choice after a double press: ${JSON.stringify(afterDouble)}`);

    // Duplicate protection: another game owns the second F95 thread.
    const otherThread = listings.locator('[data-listing="f95:9900029"]');
    check(await otherThread.locator('[data-listing-use]').count() === 0, 'a forum thread has no Use');
    await otherThread.locator('[data-listing-replace]').click();
    await page.getByRole('button', { name: 'Replace', exact: true }).click();
    await page.getByText(/Already in your library/).first().waitFor();
    const g2After = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]').find(g => g.id === 2));
    check(g2After.f95_url === 'https://f95zone.to/threads/990002/', 'the thread stays after a refused replace');

    // Controller: the activate button presses the focused Use.
    const japanese = listingSite.locator('[data-listing="animesharing:2190002"]');
    await page.evaluate(async () => {
      const modality = await import('/src/utils/inputModality.ts');
      modality.setInputModality('controller');
    });
    const controllerUse = japanese.locator('[data-listing-use]');
    await controllerUse.focus();
    await page.evaluate(async () => {
      const module = await import('/src/utils/controllerActions.ts');
      module.dispatchController({ type: 'activate' }, () => {});
    });
    await japanese.locator('.source-primary-badge', { hasText: 'In use' }).waitFor({ timeout: 5000 });
    check(JSON.stringify(await chosen()) === '{"animesharing":"2190002"}', 'controller Use saved the choice');
    await page.evaluate(async () => {
      const modality = await import('/src/utils/inputModality.ts');
      modality.setInputModality('pointer');
      const { toasts, dismissToast } = await import('/src/utils/toast.ts');
      for (const toast of [...toasts]) dismissToast(toast.id);
    });

    await japanese.locator('[data-listing-ignore]').click();
    await listingSite.getByRole('status').waitFor();
    check((await chosen())?.animesharing === '2190002', 'ignoring keeps the preference');
    await japanese.locator('[data-listing-restore]').click();
    await japanese.locator('.source-primary-badge', { hasText: 'In use' }).waitFor();
    await page.evaluate(async () => {
      const { toasts, dismissToast } = await import('/src/utils/toast.ts');
      for (const toast of [...toasts]) dismissToast(toast.id);
    });

    for (const [theme, scale] of [['light', 100], ['dark', 100], ['light', 130], ['dark', 130]]) {
      await page.evaluate(async ([t, s]) => {
        document.documentElement.classList.toggle('light', t === 'light');
        const { setInterfaceScale } = await import('/src/utils/interfaceScalePreference.ts');
        setInterfaceScale(s);
      }, [theme, scale]);
      await japanese.scrollIntoViewIfNeeded();
      const fits = await listings.evaluate(el => el.scrollWidth <= el.clientWidth + 1);
      check(fits, `Other listings fit without horizontal scroll in ${theme} @ ${scale}`);
      await page.screenshot({ animations: 'disabled', path: `.playwright-cli/source-listings-${theme}-${scale}.png` });
    }
    await page.evaluate(async () => (await import('/src/utils/interfaceScalePreference.ts')).setInterfaceScale(100));

    await listingSite.locator('[data-listing-reset]').click();
    await japanese.locator('[data-listing-use]').waitFor();
    check(JSON.stringify(await chosen()) === '{}', 'Use automatic records a clear');

    return 'Migrate and listing checks passed (summary, on-demand listings, controller back-out, add, replace, unlink, Undo, keyboard and controller, double press, ignore, restore, reset, duplicate thread, light/dark/130%).';
  } finally {
    await page.evaluate(items => {
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.reload();
  }
}
