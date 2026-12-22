// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite mock session with playwright-cli run-code.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-library-view-state', 'wlib-theme', 'wlib-ui-motion', 'wlib-interface-scale'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
      localStorage.setItem('wlib-mock-games', JSON.stringify([
        {
          id: 1,
          title: 'Better Source Game',
          exe_path: '/games/better/game.exe',
          links: [{ source: 'ryuugames', id: '42', url: 'https://www.ryuugames.com/?p=42' }],
          source_issues: ['better_source'],
        },
        {
          id: 2,
          title: 'Gone Source Game',
          exe_path: '/games/gone/game.exe',
          f95_url: 'https://f95zone.to/threads/9901/',
          source_issues: ['source_gone'],
        },
        {
          id: 3,
          title: 'Off Site Game',
          exe_path: '/games/off/game.exe',
          links: [{ source: 'ryuugames', id: '43', url: 'https://www.ryuugames.com/?p=43' }],
          source_issues: ['source_off'],
        },
        {
          id: 4,
          title: 'Healthy Game',
          exe_path: '/games/healthy/game.exe',
          f95_url: 'https://f95zone.to/threads/5501/',
        },
      ]));
      localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode: 'list', isFiltersCollapsed: false }));
      localStorage.setItem('wlib-ui-motion', 'off');
    });
    await page.reload();

    const section = page.locator('#library-filter-source-issues');
    await section.waitFor({ state: 'visible' });

    // Exact three options in the specified order.
    const optionTexts = await section.locator('button').allInnerTexts();
    const trimmed = optionTexts.map(t => t.trim()).filter(Boolean);
    check(
      JSON.stringify(trimmed) === JSON.stringify(['Additional source available', 'Source gone', 'Source turned off']),
      `unexpected source issues options: ${JSON.stringify(trimmed)}`,
    );

    // Suggestions apart from source problems.
    const groupLabels = (await section.locator('.filter-subgroup-label').allInnerTexts()).map(t => t.trim());
    check(
      JSON.stringify(groupLabels) === JSON.stringify(['Suggestions', 'Needs attention']),
      `unexpected source issue groups: ${JSON.stringify(groupLabels)}`,
    );
    const suggestions = section.getByRole('group', { name: 'Suggestions' });
    check(
      (await suggestions.locator('button').allInnerTexts()).map(t => t.trim()).join('|') === 'Additional source available',
      'Suggestions group holds Additional source available',
    );

    const pill = label => section.getByRole('button', { name: new RegExp(`^${label}(?:\\s*,\\s*included)?$`) });
    const title = name => page.getByRole('button', { name, exact: true });
    await title('Healthy Game').waitFor();

    // Selecting one issue narrows visible games.
    await pill('Source gone').click();
    check(await title('Gone Source Game').count() === 1, 'Gone Source Game visible');
    check(await title('Healthy Game').count() === 0, 'Healthy Game hidden');
    check(await title('Better Source Game').count() === 0, 'Better Source Game hidden');

    // Selecting two issues matches either (any-of) and counts as 1 active filter group.
    await pill('Additional source available').click();
    check(await title('Gone Source Game').count() === 1, 'Gone Source Game still visible');
    check(await title('Better Source Game').count() === 1, 'Better Source Game visible');
    check(await title('Off Site Game').count() === 0, 'Off Site Game hidden');
    const filtersLabel = await page.getByRole('button', { name: /^Filters/ }).getAttribute('aria-label');
    check(filtersLabel === 'Filters, 1 active', `expected Filters, 1 active, got ${filtersLabel}`);

    // Section Clear button clears only Source issues.
    const clearBtn = page.getByRole('button', { name: 'Clear source issue filters', exact: true });
    check(await clearBtn.isVisible(), 'section clear button visible');
    await clearBtn.click();
    check(await title('Healthy Game').count() === 1, 'Healthy Game visible after section clear');
    check(await clearBtn.count() === 0, 'section clear button hidden when empty');

    // Collapsible section toggle works.
    const toggle = page.getByRole('button', { name: 'Source issues', exact: true });
    await toggle.click();
    check(await toggle.getAttribute('aria-expanded') === 'false', 'section collapsed');
    await toggle.click();
    check(await toggle.getAttribute('aria-expanded') === 'true', 'section expanded');

    // Verify in both light and dark themes.
    const themeToggle = page.getByRole('button', { name: /^Theme: / });
    for (const theme of ['light', 'dark']) {
      const wanted = `Theme: ${theme === 'dark' ? 'Dark' : 'Light'}.`;
      for (let step = 0; step < 3 && !(await themeToggle.getAttribute('aria-label')).startsWith(wanted); step++) {
        await themeToggle.click();
      }
      check((await themeToggle.getAttribute('aria-label')).startsWith(wanted), `${theme} theme selected`);
      check(await pill('Additional source available').isVisible(), `${theme} pill visible`);
    }

    // Diagnostics in game details (redesign-game-source-management): a
    // reviewed suggestion, a dormant choice of a site turned off and a stale
    // approval, by keyboard and controller, in both themes and two scales.
    await page.evaluate(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      list.push({
        id: 5, title: 'Suggested Game', exe_path: '/games/suggested/game.exe',
        f95_url: 'https://f95zone.to/threads/5502/',
        source_issues: ['better_source'],
        source_suggestions: [{ site: 'dlsite', external_id: 'RJ01005502', benefits: ['build', 'gallery'], observed: ['gallery'] }],
        metadata_field_choices: { cover_image_path: 'vndb' },
      });
      localStorage.setItem('wlib-mock-games', JSON.stringify(list));
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ onboarding: 'done', sources_off: ['vndb'] }));
    });
    await page.reload();
    const openSuggested = async () => {
      await page.locator('[data-game-id="5"]').first().click();
      const dialog = page.getByRole('dialog').first();
      await dialog.getByTestId('suggested-source').waitFor();
      return dialog;
    };
    // A failed review must not offer cached suggestions without a revision.
    await page.evaluate(async () => {
      const { api } = await import('/src/services/api.ts');
      api.getGameSourceSummary = async () => ({ success: false, error: 'Unavailable' });
    });
    await page.locator('[data-game-id="5"]').first().click();
    let detail = page.getByRole('dialog').first();
    const retry = detail.getByRole('button', { name: 'Retry loading sources' });
    await retry.waitFor();
    check(await detail.locator('[data-source-attach], [data-summary-benefits]').count() === 0, 'failed review offers no cached sources');
    await page.evaluate(async () => {
      const { api } = await import('/src/services/api.ts');
      delete api.getGameSourceSummary;
    });
    await retry.click();
    // The suggestion and the choice without a value show while Sources is closed.
    await detail.getByTestId('suggested-source').waitFor();
    check(await detail.getByTestId('sources-manage').count() === 0, 'a suggestion does not open Sources');
    const benefit = detail.locator('[data-summary-benefits]');
    check((await benefit.innerText()).trim() === 'Adds screenshots; can add downloads', `observed and potential benefits: ${await benefit.innerText()}`);
    const fallback = detail.locator('[data-source-fallback]');
    const fallbackText = (await fallback.innerText()).trim();
    check(fallbackText.startsWith('Cover image: your chosen source is not available on this device.'), `policy fallback: ${fallbackText}`);
    check(!/VNDB/.test(fallbackText), 'the fallback never names a site turned off');
    check(await fallback.getByRole('button', { name: 'Open Settings', exact: true }).count() === 1, 'the fallback offers Settings');

    // Stale approval: the library changes after the review; nothing is saved.
    const manage = detail.getByTestId('sources-manage-toggle');
    await manage.focus();
    await page.keyboard.press('Enter');
    check(await manage.getAttribute('aria-expanded') === 'true', 'Manage sources opens by keyboard');
    const save = detail.locator('#detail-sources-manage [data-source-attach]');
    await save.waitFor();
    await page.evaluate(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      const game = list.find(g => g.id === 5);
      game.links = [{ source: 'itch', id: 'later', url: 'https://later.itch.io/game' }];
      localStorage.setItem('wlib-mock-games', JSON.stringify(list));
    });
    await save.focus();
    await page.keyboard.press('Enter');
    await page.getByText('This suggestion changed. Check the Sources section again.').first().waitFor();
    const links = () => page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]').find(g => g.id === 5).links.map(l => l.source));
    check(JSON.stringify(await links()) === '["itch"]', 'a stale approval saves nothing');
    // The reloaded review can be approved; the controller presses Save to game.
    await save.waitFor();
    await save.focus();
    await page.evaluate(async () => {
      (await import('/src/utils/inputModality.ts')).setInputModality('controller');
      (await import('/src/utils/controllerActions.ts')).dispatchController({ type: 'activate' }, () => {});
    });
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games') || '[]').find(g => g.id === 5).links.some(l => l.source === 'dlsite'));
    await page.evaluate(async () => {
      (await import('/src/utils/inputModality.ts')).setInputModality('pointer');
      const { toasts, dismissToast } = await import('/src/utils/toast.ts');
      for (const toast of [...toasts]) dismissToast(toast.id);
    });
    await page.keyboard.press('Escape');
    await detail.waitFor({ state: 'hidden' });

    // Compact layout: no sideways scroll in both themes and at 100 % and 130 %.
    await page.evaluate(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games') || '[]');
      list.find(g => g.id === 5).links = [];
      localStorage.setItem('wlib-mock-games', JSON.stringify(list));
    });
    await page.reload();
    detail = await openSuggested();
    for (const [theme, scale] of [['light', 100], ['dark', 100], ['light', 130], ['dark', 130]]) {
      await page.evaluate(async ([t, s]) => {
        document.documentElement.classList.toggle('light', t === 'light');
        document.documentElement.classList.toggle('dark', t === 'dark');
        (await import('/src/utils/interfaceScalePreference.ts')).setInterfaceScale(s);
      }, [theme, scale]);
      const section = detail.getByTestId('game-sources-section');
      await section.scrollIntoViewIfNeeded();
      check(await section.evaluate(el => el.scrollWidth <= el.clientWidth + 1), `Sources fit without sideways scroll in ${theme} @ ${scale}`);
      const colors = await benefit.evaluate(el => [getComputedStyle(el).color, getComputedStyle(el).backgroundColor]);
      check(colors[0] !== colors[1], `${theme} @ ${scale}: benefit text is readable`);
      await page.screenshot({ animations: 'disabled', path: `.playwright-cli/source-diagnostics-${theme}-${scale}.png` });
    }
    await page.evaluate(async () => (await import('/src/utils/interfaceScalePreference.ts')).setInterfaceScale(100));
    await page.keyboard.press('Escape');
    await detail.waitFor({ state: 'hidden' });
    // A disabled anchor still identifies a group, without an active partner row.
    await page.evaluate(() => {
      const list = JSON.parse(localStorage.getItem('wlib-mock-games'));
      Object.assign(list.find(g => g.id === 5), {
        f95_url: '', links: [{ source: 'vndb', id: 'v12', url: 'https://vndb.org/v12' }],
        source_suggestions: [{ site: 'f95', external_id: '5502', benefits: ['version'], observed: [] }],
      });
      localStorage.setItem('wlib-mock-games', JSON.stringify(list));
    });
    await page.reload();
    await page.locator('[data-game-id="5"]').first().click();
    const additional = page.getByTestId('additional-source');
    await additional.waitFor();
    check(/5502/.test(await additional.innerText()), 'partner identified even without an active row');
    await additional.getByRole('button').click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games')).find(g => g.id === 5).f95_url.endsWith('/5502/'));
    await additional.waitFor({ state: 'hidden' });
    return 'Source issues filter and Sources diagnostics UI check passed (observed and potential benefits, policy fallback, stale approval, keyboard, controller, light/dark, 100/130 %).';
  } finally {
    await page.evaluate(items => {
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.reload();
  }
}
