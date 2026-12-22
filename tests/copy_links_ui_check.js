// SPDX-License-Identifier: GPL-3.0-or-later
// Copy link actions in the Library menu, the Updates menu, the Game Detail
// More menu and the Discover preview. Run against the Vite mock app with
// playwright-cli run-code --filename tests/copy_links_ui_check.js.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-games', 'wlib-library-view-state'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  // The clipboard records writes; a failing write is switched on per step.
  const stubs = await page.addInitScript(() => {
    window.__copied = []; window.__clipboardFails = false; window.__opened = [];
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async text => { if (window.__clipboardFails) throw Error('denied'); window.__copied.push(text); } } });
    document.execCommand = () => false;
  });
  const copied = () => page.evaluate(() => window.__copied.slice());
  const resetCopied = () => page.evaluate(() => { window.__copied = []; });
  const toast = text => page.getByText(text, { exact: true }).last();
  try {
    await page.evaluate(() => {
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        { id: 1, title: 'F95 fixture', exe_path: '/game', version: '1.0', latest_version: '2.0', f95_url: 'https://f95zone.to/threads/223393/', lc_url: 'https://lewdcorner.com/threads/1234/' },
        { id: 2, title: 'Store fixture', exe_path: '/game', links: [{ source: 'dlsite', id: 'RJ01', url: 'https://www.dlsite.com/maniax/work/=/product_id/RJ01.html' }] },
        { id: 3, title: 'Bare fixture', exe_path: '/game', version: '1.0', latest_version: '2.0' },
      ]));
      localStorage.removeItem('wlib-library-view-state');
    });
    await page.goto(new URL('/#/', url).toString()); await page.reload();

    // Library menu.
    const menuFor = async title => {
      await page.locator('[data-game-id]').filter({ hasText: title }).first().click({ button: 'right' });
      return page.getByRole('dialog', { name: `Actions for ${title}` });
    };
    let menu = await menuFor('F95 fixture');
    const items = await menu.locator(':scope > button').allInnerTexts();
    const open = items.indexOf('Open F95 thread');
    check(open >= 0 && items[open + 1] === 'Copy F95 thread link', `Library F95 items: ${items}`);
    await menu.getByRole('button', { name: 'Copy F95 thread link' }).click();
    await toast('Link copied.').waitFor();
    check(JSON.stringify(await copied()) === '["https://f95zone.to/threads/223393/"]', 'Library copy URL');
    check(await menu.count() === 0, 'Library menu closes after copy');
    menu = await menuFor('Store fixture');
    const storeItems = await menu.locator(':scope > button').allInnerTexts();
    check(storeItems[storeItems.indexOf('Open DLsite page') + 1] === 'Copy DLsite page link', `Library store items: ${storeItems}`);
    await page.keyboard.press('Escape');
    menu = await menuFor('Bare fixture');
    const bareItems = await menu.locator(':scope > button').allInnerTexts();
    check(!bareItems.some(item => /^(Open|Copy) (F95|LC|DLsite|VNDB|Ryuugames|store)/.test(item)), `Library bare items: ${bareItems}`);
    await page.keyboard.press('Escape');

    // Clipboard failure.
    await resetCopied(); await page.evaluate(() => { window.__clipboardFails = true; });
    menu = await menuFor('F95 fixture');
    await menu.getByRole('button', { name: 'Copy F95 thread link' }).click();
    await toast('Could not copy the link.').waitFor();
    await page.evaluate(() => { window.__clipboardFails = false; });

    // Game Detail: Open stays in the header; Copy link and other thread pages are in More.
    await page.locator('[data-game-id]').filter({ hasText: 'F95 fixture' }).first().click();
    const detail = page.getByRole('dialog').filter({ has: page.getByRole('button', { name: 'Open F95 thread' }) });
    await detail.getByRole('button', { name: 'Open F95 thread' }).waitFor();
    check(await detail.getByRole('button', { name: 'Copy F95 thread link', exact: true }).count() === 0, 'The header has no Copy button');
    const more = detail.getByRole('button', { name: 'More actions' });
    await more.click();
    const copyF95 = detail.getByRole('menuitem', { name: 'Copy F95 thread link', exact: true });
    await copyF95.waitFor();
    await copyF95.focus();
    await resetCopied(); await page.keyboard.press('Enter');
    await page.waitForFunction(() => window.__copied.length === 1);
    check((await copied())[0] === 'https://f95zone.to/threads/223393/', 'Detail F95 copy URL');
    check(await more.evaluate(el => document.activeElement === el), 'Focus goes back to More after a copy');
    await more.click();
    const copyLc = detail.getByRole('menuitem', { name: 'Copy LC thread link', exact: true });
    if (await copyLc.count()) {
      await resetCopied(); await copyLc.click();
      await page.waitForFunction(() => window.__copied.length === 1);
      check((await copied())[0] === 'https://lewdcorner.com/threads/1234/', 'Detail LC copy URL');
    } else {
      await page.keyboard.press('Escape');
    }
    await page.keyboard.press('Escape');
    await detail.waitFor({ state: 'hidden' });

    // Updates menu.
    await page.goto(new URL('/#/updates', url).toString());
    const moreFor = title => page.locator('li, article, [data-update-row], tr').filter({ hasText: title }).getByRole('button', { name: 'More update actions' }).first();
    await moreFor('F95 fixture').click();
    let updateMenu = page.getByRole('menu').last();
    const updateItems = await updateMenu.getByRole('menuitem').allInnerTexts();
    const threadAt = updateItems.findIndex(item => item.includes('Open F95 thread'));
    check(threadAt >= 0 && updateItems[threadAt + 1]?.includes('Copy F95 thread link'), `Updates items: ${updateItems}`);
    await resetCopied();
    await updateMenu.getByRole('menuitem', { name: 'Copy F95 thread link' }).click();
    await page.waitForFunction(() => window.__copied.length === 1);
    check((await copied())[0] === 'https://f95zone.to/threads/223393/', 'Updates copy URL');
    await moreFor('Bare fixture').click();
    updateMenu = page.getByRole('menu').last();
    check(!(await updateMenu.getByRole('menuitem').allInnerTexts()).some(item => item.includes('F95 thread')), 'Updates bare game has no thread items');
    await page.keyboard.press('Escape');

    // Discover preview "Found on".
    await page.goto(new URL('/#/discover', url).toString());
    const card = page.locator('[data-discover-key]').first();
    await card.waitFor(); await card.click();
    const preview = page.getByRole('dialog');
    const sites = preview.locator('.discover-site');
    await sites.first().waitFor();
    const rows = await sites.count();
    for (let i = 0; i < rows; i++) {
      const row = sites.nth(i);
      const name = (await row.locator('.discover-site-name').innerText()).trim();
      const hasOpen = await row.getByRole('button', { name: /^Open the / }).count();
      const copyButton = row.getByRole('button', { name: `Copy the ${name} page link` });
      check(await copyButton.count() === hasOpen, `Found on row ${name}: copy only with open`);
      if (!hasOpen) continue;
      await resetCopied(); await copyButton.click();
      await page.waitForFunction(() => window.__copied.length === 1);
      check((await copied())[0].startsWith('https://'), `Found on copy URL for ${name}`);
    }
    return 'PASS: copy link in Library, Detail, Updates and Discover preview';
  } finally {
    // An init script runs on every later load of this page: remove it for the next check.
    await stubs.dispose();
    await page.evaluate(([keys, old]) => keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])), [keys, old]);
    await page.goto(url);
    await page.reload();
  }
}
