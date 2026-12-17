// SPDX-License-Identifier: GPL-3.0-or-later
// Bulk Find or migrate sources + Review source links dialog + Undo UI check.
// Flow: filter "No site", Select all, Metadata -> Find or migrate sources, verify sure match
// + conflict candidate disabled + "None of these" default, pick one candidate,
// Apply selected, Undo. Also verifies Undo restores sure matches and light/dark themes.
// Run against the Vite mock app with:
//   playwright-cli run-code --filename tests/find_links_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = [
    'wlib-mock-games',
    'wlib-mock-settings',
    'wlib-theme',
    'wlib-interface-scale',
    'wlib-library-view-state',
  ];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);

  const seed = async (theme, scale = '1') => {
    await page.evaluate(({ t, s }) => {
      localStorage.setItem('wlib-theme', t);
      localStorage.setItem('wlib-interface-scale', s);
      localStorage.setItem('wlib-mock-settings', JSON.stringify({
        catalog_enabled: true,
        lc_enabled: true,
      }));
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        {
          id: 1,
          title: 'Eternum',
          exe_path: '/games/Eternum/Eternum.exe',
          version: '0.7',
          f95_url: 'https://f95zone.to/threads/94189/',
        },
        {
          id: 2,
          title: 'CelSector',
          exe_path: '/games/CelSector-0.9.1-pc/CelSector.exe',
          version: '0.9.1',
        },
        {
          id: 3,
          title: 'Quest',
          exe_path: '/games/Quest-1.2/Game.exe',
          version: '1.2',
        },
        {
          id: 4,
          title: 'Eternum Copy',
          exe_path: '/games/Eternum-0.8-pc/Eternum.exe',
          version: '0.8',
        },
      ]));
      localStorage.removeItem('wlib-library-view-state');
    }, { t: theme, s: scale });
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
  };

  const openFindLinks = async () => {
    // Open Filters -> No site
    const filtersBtn = page.getByRole('button', { name: /Filters/i }).first();
    await filtersBtn.click();
    await page.getByRole('button', { name: 'No site', exact: true }).first().click();
    // Close overlay filter drawer if needed (Press Escape if filters button stays covered)
    const selectBtn = page.getByRole('button', { name: 'Select', exact: true }).first();
    if (!(await selectBtn.isVisible())) {
      await page.keyboard.press('Escape');
    }
    await selectBtn.click();
    // Click first visible game card so BulkActionBar opens, then click Select all
    await page.locator('[data-game-id]').first().click();
    await page.getByRole('region', { name: 'Bulk actions' }).waitFor();
    const selectAllBtn = page.getByRole('button', { name: 'Select all', exact: true });
    if (await selectAllBtn.count()) {
      await selectAllBtn.first().click();
    } else {
      await page.locator('[data-bulk-menu="actions"]').click();
      await page.getByRole('menuitem', { name: 'Select all' }).click();
    }
    // Open Metadata -> Find or migrate sources (works in both wide bar and compact Actions menu)
    const metaTrigger = page.locator('[data-bulk-menu="metadata"]');
    if (await metaTrigger.count()) {
      await metaTrigger.click();
    } else {
      await page.locator('[data-bulk-menu="actions"]').click();
      await page.locator('[data-bulk-group="metadata"]').click();
    }
    const findLinksItem = page.getByRole('menuitem', { name: 'Find or migrate sources', exact: true });
    await findLinksItem.waitFor();
    await findLinksItem.click();
  };

  try {
    // Pass 1: Dark theme + 1.25 scale — test sure match + review dialog + pick + Undo
    await seed('dark', '1.25');
    await openFindLinks();

    const dialog = page.getByRole('dialog', { name: 'Review source links' });
    await dialog.waitFor();

    // CelSector was auto-linked immediately (sure match), keeping version 0.9.1
    let stored = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]'));
    let cel = stored.find(g => g.id === 2);
    check(cel && cel.f95_url === 'https://f95zone.to/threads/184321/', `CelSector sure link: ${JSON.stringify(cel)}`);
    check(cel.version === '0.9.1', `CelSector version kept: ${cel.version}`);

    // Review dialog shows Quest and Eternum Copy, both starting at "None of these"
    const questGroup = dialog.locator('[data-review-game-id="3"]');
    const eternumCopyGroup = dialog.locator('[data-review-game-id="4"]');
    await questGroup.waitFor();
    await eternumCopyGroup.waitFor();
    check(await questGroup.getByRole('radio', { name: 'None of these' }).isChecked(), 'Quest starts at None of these');
    check(await eternumCopyGroup.getByRole('radio', { name: 'None of these' }).isChecked(), 'Eternum Copy starts at None of these');

    // Conflict candidate on Eternum Copy is disabled and shows reason
    const conflictRadio = eternumCopyGroup.locator('input[type="radio"][value="g:eternum"]');
    check(await conflictRadio.isDisabled(), 'Conflict radio is disabled');
    check((await eternumCopyGroup.innerText()).includes('Already in your library as Eternum'), 'Conflict reason shown');

    // Pick Quest of Shadows and click Apply selected
    await questGroup.locator('input[type="radio"][value="g:quest1"]').check();
    await dialog.getByRole('button', { name: 'Apply selected', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });

    stored = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]'));
    let quest = stored.find(g => g.id === 3);
    check(quest && quest.f95_url === 'https://f95zone.to/threads/210001/', `Quest linked from review: ${JSON.stringify(quest)}`);

    // Click Undo on the toast -> Quest loses its added link
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      const q = list.find(g => g.id === 3);
      return q && !q.f95_url;
    });

    // Pass 2: Light theme — verify Undo on sure-match toast restores CelSector
    await seed('light', '1');
    await openFindLinks();
    await dialog.waitFor();
    await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });

    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      const c = list.find(g => g.id === 2);
      return c && !c.f95_url && !c.lc_url && !(c.links && c.links.length);
    });
  } finally {
    await page.evaluate(({ ks, vals }) => {
      ks.forEach((k, i) => {
        if (vals[i] === null) localStorage.removeItem(k);
        else localStorage.setItem(k, vals[i]);
      });
    }, { ks: keys, vals: old });
  }
  return 'ok';
}
