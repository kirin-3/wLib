// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite mock session with playwright-cli run-code.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ['wlib-mock-games','wlib-mock-settings','wlib-library-view-state','wlib-theme'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
      const link = (source) => ({ source, id: '1', url: 'https://example.com/' });
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        { id: 1, title: 'F95 only', exe_path: '/a', f95_url: 'https://f95zone.to/threads/a.1/' },
        { id: 2, title: 'F95 DLsite', exe_path: '/b', f95_url: 'https://f95zone.to/threads/b.2/', links: [link('dlsite')] },
        { id: 3, title: 'Ryuugames linked', exe_path: '/c', links: [link('ryuugames'), link('dlsite'), link('vndb')] },
      ]));
      localStorage.setItem('wlib-library-view-state', JSON.stringify({layoutMode:'list', isFiltersCollapsed:false}));
      localStorage.setItem('wlib-mock-settings', JSON.stringify({library_filter_presets:[{name:'Old'}]}));
    });
    await page.reload();
    // A click on a source pill toggles include. Its "Exclude <name>" button toggles exclude.
    // The pill's state is on the wrapper around both buttons; an excluded name adds ", excluded".
    const source = name => page.getByRole('button', {name: new RegExp(`^${name}(?:\\s*,\\s*(?:included|excluded))?$`)});
    const sourceState = name => source(name).locator('xpath=..').getAttribute('data-filter-state');
    const excludeSource = async name => { await source(name).hover(); await page.getByRole('button', {name: `Exclude ${name}`, exact: true}).click(); };
    const title = name => page.getByRole('button', {name, exact:true});
    await title('F95 only').waitFor();
    for (const [name, expected] of [['F95Zone',['F95 only','F95 DLsite']], ['DLsite',['F95 DLsite','Ryuugames linked']], ['VNDB',['Ryuugames linked']], ['Ryuugames',['Ryuugames linked']]]) {
      await source(name).click();
      check(await sourceState(name) === 'include', `${name}: included`);
      for (const game of ['F95 only','F95 DLsite','Ryuugames linked']) check(await title(game).count() === (expected.includes(game) ? 1 : 0), `${name}: ${game}`);
      await excludeSource(name);
      check(await sourceState(name) === 'exclude', `${name}: excluded`);
      for (const game of ['F95 only','F95 DLsite','Ryuugames linked']) check(await title(game).count() === (expected.includes(game) ? 0 : 1), `${name} excluded: ${game}`);
      await excludeSource(name);
      check(await sourceState(name) === 'neutral', `${name}: neutral`);
    }
    await source('DLsite').click();
    await source('VNDB').click();
    // The Filters badge counts active sections (docs/frontend.md): two
    // included sources are one Sources section, while the chip row shows a chip each.
    check(await page.getByRole('button', {name:/^Filters/}).getAttribute('aria-label') === 'Filters, 1 active', 'the included sources should count as one section');
    await page.getByRole('button', {name:'Save as smart collection', exact:true}).click();
    await page.getByLabel('Smart collection name').fill('Sources test');
    await page.getByRole('button', {name:'Save', exact:true}).click();
    await page.reload();
    // Saving opens the new smart tab and clears the user's own filters.
    check(await page.locator('[data-collection-tab][data-collection-kind="smart"][data-collection="Sources test"]').getAttribute('aria-selected') === 'true', 'saving opens the new smart tab');
    check(await page.getByRole('button', {name: 'Clear all', exact: true}).count() === 0, 'saving clears the user filters');
    await source('F95Zone').click();
    // Smart tabs scope the view live without replacing the user's own filters.
    await page.locator('[data-collection-tab][data-collection-kind="smart"][data-collection="Sources test"]').click();
    check(await source('F95Zone').getAttribute('aria-pressed') === 'true', 'opening smart tab keeps user source filter');
    check(await title('F95 DLsite').count() === 1 && await title('F95 only').count() === 0 && await title('Ryuugames linked').count() === 0, 'smart tab intersects with user filter');
    await page.locator('[data-collection-tab][data-collection-kind="smart"][data-collection="Old"]').click();
    check(await title('F95 only').count() === 1 && await title('F95 DLsite').count() === 1 && await title('Ryuugames linked').count() === 0, 'old preset without source rules leaves user filter active');
    await page.getByRole('tab', {name: 'All', exact: true}).click();
    await source('F95Zone').click();
    // The footer theme control cycles System, Light, Dark; its name states the current mode.
    const themeToggle = page.getByRole('button', {name: /^Theme: /});
    for (const theme of ['light', 'dark']) {
      const wanted = `Theme: ${theme === 'dark' ? 'Dark' : 'Light'}.`;
      for (let step = 0; step < 3 && !(await themeToggle.getAttribute('aria-label')).startsWith(wanted); step++) await themeToggle.click();
      check((await themeToggle.getAttribute('aria-label')).startsWith(wanted), `${theme} theme selected`);
      check(await source('DLsite').isVisible(), `${theme} source visible`);
      await page.screenshot({path:`/tmp/wlib-source-${theme}.png`});
    }
    // Game details: the closed Sources line, its rows and the ways to Info.
    await page.locator('[data-game-id="2"]').first().click();
    const detail = page.getByRole('dialog').first();
    const toggle = detail.getByTestId('sources-manage-toggle');
    await toggle.waitFor();
    check(/^F95Zone \+ \d+ more$/.test(await detail.getByTestId('sources-line').innerText()), 'the closed line names the main source');
    check(await detail.locator('.source-row').count() === 0 && await detail.getByRole('button', { name: 'Make primary' }).count() === 0, 'no source rows or controls before Manage');
    await toggle.focus();
    await page.keyboard.press('Enter');
    check(await toggle.evaluate(el => el === document.activeElement && el.getAttribute('aria-expanded') === 'true'), 'Manage opens in place');
    const f95Row = detail.locator('[data-summary-site="f95"]');
    await f95Row.waitFor();
    check(await f95Row.locator('.source-primary-badge').count() === 1, 'F95 is primary in the summary');
    check((await f95Row.locator('[data-source-roles]').innerText()).includes('Details'), 'F95 supplies details');
    check(await detail.locator('[data-summary-site="dlsite"]').count() === 1, 'DLsite has a summary row');
    // A draft on the Info tab stays while a path goes there and back.
    await detail.getByRole('tab', { name: 'Info', exact: true }).click();
    const draft = detail.locator('#detail-bookmark-url');
    await draft.fill('https://example.org/draft');
    await detail.getByRole('tab', { name: 'Overview', exact: true }).click();
    // From Sources to the group of all choices; from Tags and Screenshots to their own choice, open.
    for (const [path, section, expanded] of [['data', 'info-data', 'false'], ['tags', 'tag-sources', 'true'], ['gallery', 'gallery-sources', 'true']]) {
      const button = detail.locator(`[data-info-path="${path}"]`);
      await button.focus();
      await page.keyboard.press('Enter');
      await page.waitForFunction(([id, open]) => document.activeElement?.closest(`[data-testid="${id}"]`) && document.activeElement.getAttribute('aria-expanded') === open, [section, expanded]);
      if (path === 'data') {
        const titles = await detail.getByTestId('info-data').locator('.source-disclosure-title').allInnerTexts();
        check(titles.join('|') === 'Where fields come from|Where tags come from|Where screenshots come from|Where updates and status come from|Where downloads come from', `every choice is in the group: ${titles}`);
      }
      // Escape (controller Back) returns too.
      if (path === 'tags') await page.keyboard.press('Escape');
      else await detail.getByTestId('info-return').click();
      await page.waitForFunction(p => document.activeElement?.getAttribute('data-info-path') === p, path);
      check(await detail.getByRole('tab', { name: 'Overview', exact: true }).getAttribute('aria-selected') === 'true', `${path}: back shows Overview`);
    }
    await detail.getByRole('tab', { name: 'Info', exact: true }).click();
    check(await draft.inputValue() === 'https://example.org/draft', 'the Info draft stays');
    await draft.fill('');
    await detail.getByRole('tab', { name: 'Overview', exact: true }).click();
    // Sources is still open; Make primary keeps its Undo.
    const dlsiteControls = detail.locator('#detail-sources-manage .source-row').filter({ has: page.locator('[data-site="dlsite"]') });
    await dlsiteControls.getByRole('button', { name: 'Make primary' }).click();
    await page.waitForFunction(() => !!document.querySelector('[data-summary-site="dlsite"] .source-primary-badge'));
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.waitForFunction(() => !!document.querySelector('[data-summary-site="f95"] .source-primary-badge'));
    await detail.getByTestId('sources-manage-done').click();
    await page.waitForFunction(() => document.activeElement?.getAttribute('data-testid') === 'sources-manage-toggle');
    check(await detail.locator('#detail-sources-manage').count() === 0, 'Done closes the controls');
    await page.keyboard.press('Escape');
    await detail.waitFor({ state: 'hidden' });
    return 'All source filters, group count, old/new presets, both themes, the Sources summary, its paths, draft, focus and Undo passed.';
  } finally {
    await page.evaluate(items => { for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, previous);
    await page.reload();
  }
}
