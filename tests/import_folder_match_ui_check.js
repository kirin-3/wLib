// SPDX-License-Identifier: GPL-3.0-or-later
// Import folder auto-link UI check: sure match imported with links, removed match
// imported without links, unsure candidate selection, conflict row, in dark and light themes.
// Run against the Vite mock app with:
//   playwright-cli run-code --filename tests/import_folder_match_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = [
    'wlib-mock-games',
    'wlib-mock-scan-games',
    'wlib-mock-settings',
    'wlib-theme',
    'wlib-library-view-state',
  ];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);

  const openImportAndScan = async (theme) => {
    await page.evaluate((t) => {
      localStorage.setItem('wlib-theme', t);
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        {
          id: 1,
          title: 'Eternum',
          exe_path: '/existing/Eternum/Eternum.exe',
          version: '0.7',
          f95_url: 'https://f95zone.to/threads/94189/',
        },
      ]));
      localStorage.setItem('wlib-mock-scan-games', JSON.stringify([
        { title: 'CelSector', version: '0.9.1', engine: "Ren'Py", exe_path: '/scan/CelSector-0.9.1-pc/CelSector.exe' },
        { title: 'Summertime Saga', version: '0.20.16', engine: "Ren'Py", exe_path: '/scan/SummertimeSaga-0.20.16-pc/SummertimeSaga.exe' },
        { title: 'Eternum', version: '0.8', engine: "Ren'Py", exe_path: '/scan/Eternum-0.8-pc/Eternum.exe' },
        { title: 'Quest', version: '1.2', engine: 'RPGM', exe_path: '/scan/Quest-1.2/Game.exe' },
        // A second build of CelSector in the same batch: added without links.
        { title: 'CelSector', version: '0.9.2', engine: "Ren'Py", exe_path: '/scan/CelSector-0.9.2-pc/CelSector.exe' },
      ]));
      localStorage.setItem('wlib-mock-settings', JSON.stringify({
        catalog_enabled: true,
        lc_enabled: true,
      }));
      localStorage.removeItem('wlib-library-view-state');
    }, theme);
    await page.goto(new URL('/#/', url).toString());
    await page.reload();

    // Open Add menu -> Import folder
    await page.getByRole('button', { name: 'More ways to add' }).click();
    await page.getByRole('menuitem', { name: 'Import folder' }).click();
    const dialog = page.getByRole('dialog', { name: 'Import folder' });
    await dialog.waitFor();
    await dialog.getByLabel('Games folder').fill('/scan');
    await dialog.getByRole('button', { name: 'Scan', exact: true }).click();
    await dialog.locator('[data-match-kind="linked"]').first().waitFor();
    return dialog;
  };

  try {
    // 1. Check dark theme rendering and states
    let dialog = await openImportAndScan('dark');
    check(await dialog.locator('[data-match-kind="linked"]').count() === 3, 'Dark: three sure linked rows');
    check(await dialog.locator('[data-match-kind="shared"]').count() === 1, 'Dark: same-batch duplicate row noted');
    check(
      await dialog.locator('[data-match-kind="conflict"]').innerText() === 'Already in your library as Eternum',
      'Dark: conflict note shown',
    );
    check(await dialog.locator('[data-match-kind="unsure"] select').count() === 1, 'Dark: unsure select shown');

    // 2. Check light theme rendering + full import flow
    dialog = await openImportAndScan('light');
    const celLinkedText = await dialog.locator('li').filter({ hasText: 'CelSector' }).first().locator('[data-match-kind="linked"]').innerText();
    check(celLinkedText.includes('Linked: CelSector · F95 · LC · Steam'), `CelSector label: ${celLinkedText}`);

    // Only one identity is selected by default; the rest are partners.
    const celRow = dialog.locator('li').filter({ hasText: 'CelSector' }).first();
    const pressed = await celRow.locator('[data-identity][aria-pressed="true"]').evaluateAll(els => els.map(e => e.dataset.identity));
    check(JSON.stringify(pressed) === '["f95:184321"]', `CelSector default selection: ${JSON.stringify(pressed)}`);
    // Save LC and Steam too.
    await celRow.locator('[data-identity="lc:24510"]').click();
    await celRow.locator('[data-identity="steam:2901100"]').click();
    const pressed2 = await celRow.locator('[data-identity][aria-pressed="true"]').count();
    check(pressed2 === 3, `CelSector three identities selected: ${pressed2}`);

    // Remove match on Summertime Saga
    await dialog.getByRole('button', { name: 'Remove match for Summertime Saga' }).click();
    check(
      await dialog.locator('li').filter({ hasText: 'Summertime Saga' }).locator('[data-match-kind="linked"]').count() === 0,
      'Summertime Saga match removed',
    );

    // Pick candidate on Quest unsure row
    await dialog.locator('[data-match-kind="unsure"] select').selectOption('g:quest1');

    // Import all 5 games
    await dialog.getByRole('button', { name: 'Add 5 games' }).click();
    await dialog.waitFor({ state: 'hidden' });

    const games = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]'));
    const byExe = Object.fromEntries(games.map(g => [g.exe_path, g]));

    const cel = byExe['/scan/CelSector-0.9.1-pc/CelSector.exe'];
    check(cel && cel.f95_url === 'https://f95zone.to/threads/184321/', `CelSector F95: ${JSON.stringify(cel)}`);
    check(cel.lc_url === 'https://lewdcorner.com/threads/24510/', `CelSector LC: ${JSON.stringify(cel)}`);
    check(cel.version === '0.9.1', `CelSector version kept: ${cel.version}`);
    check(Array.isArray(cel.links) && cel.links.some(l => l.source === 'steam' && l.id === '2901100'), `CelSector steam link: ${JSON.stringify(cel.links)}`);

    const ss = byExe['/scan/SummertimeSaga-0.20.16-pc/SummertimeSaga.exe'];
    check(ss && !ss.f95_url && !ss.lc_url && !(ss.links && ss.links.length), `Removed match imported without links: ${JSON.stringify(ss)}`);
    check(ss.version === '0.20.16', `Summertime Saga version kept: ${ss.version}`);

    const et = byExe['/scan/Eternum-0.8-pc/Eternum.exe'];
    check(et && !et.f95_url && !et.lc_url && !(et.links && et.links.length), `Conflict row imported without links: ${JSON.stringify(et)}`);

    // No automatic merge: the library Eternum is unchanged and the folder is a new game.
    const existing = games.find(g => g.id === 1);
    check(existing && existing.exe_path === '/existing/Eternum/Eternum.exe' && existing.version === '0.7', `Existing Eternum unchanged: ${JSON.stringify(existing)}`);
    check(games.filter(g => g.title === 'Eternum').length === 2, 'Conflict row is a separate game');

    const quest = byExe['/scan/Quest-1.2/Game.exe'];
    check(quest && quest.f95_url === 'https://f95zone.to/threads/210001/', `Selected unsure candidate imported with F95: ${JSON.stringify(quest)}`);
    check(!(quest.links && quest.links.length) && !quest.lc_url, `Unsure pick saves only its default identity: ${JSON.stringify(quest)}`);

    const cel2 = byExe['/scan/CelSector-0.9.2-pc/CelSector.exe'];
    check(cel2 && !cel2.f95_url && !cel2.lc_url && !(cel2.links && cel2.links.length), `Same-batch duplicate imported without links: ${JSON.stringify(cel2)}`);
    check(cel2.version === '0.9.2', `Duplicate row keeps its own version: ${cel2.version}`);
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
