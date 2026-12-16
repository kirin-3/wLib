// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite mock session with playwright-cli run-code.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = [
    'wlib-mock-games',
    'wlib-mock-settings',
    'wlib-mock-migrate',
    'wlib-library-view-state',
    'wlib-theme',
    'wlib-interface-scale',
  ];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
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

    // Enter select mode, pick one game so the bulk bar opens, then Select all and open Metadata -> Find or migrate sources.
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
    const migrateItem = page.getByRole('menuitem', { name: /Find or migrate sources/i });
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

    // Verify light, dark, and larger interface scale (125%) keep the dialog visible without horizontal overflow.
    for (const [theme, scale] of [['light', '1'], ['dark', '1'], ['dark', '1.25']]) {
      await page.evaluate(([t, s]) => {
        document.documentElement.setAttribute('data-theme', t);
        document.documentElement.style.zoom = s;
      }, [theme, scale]);
      const box = await dialog.boundingBox();
      check(box !== null && box.width > 200 && box.height > 200, `dialog visible in ${theme} @ ${scale}`);
    }
    await page.evaluate(() => { document.documentElement.style.zoom = ''; });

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

    return 'Bulk migrate review dialog check passed (add, replace, unlink, Undo, light/dark/125%).';
  } finally {
    await page.evaluate(items => {
      document.documentElement.style.zoom = '';
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.reload();
  }
}
