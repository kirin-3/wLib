// SPDX-License-Identifier: GPL-3.0-or-later
// Run against an isolated Vite mock session with playwright-cli run-code.
async (page) => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-library-view-state', 'wlib-theme'];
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
    return 'Source issues filter UI check passed in light and dark themes.';
  } finally {
    await page.evaluate(items => {
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.reload();
  }
}
