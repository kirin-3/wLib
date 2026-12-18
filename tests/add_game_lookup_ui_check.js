// SPDX-License-Identifier: GPL-3.0-or-later
// Add game shared input: type a title, walk the suggestions with the arrow keys,
// choose one with Enter, Esc closes only the list, and the list stays inside the
// dialog. Runs in dark and light themes, at 150% scale and in TV mode.
// Run against the Vite mock app with:
//   playwright-cli run-code --filename tests/add_game_lookup_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-theme', 'wlib-tv-mode', 'wlib-interface-scale', 'wlib-mock-add-game'];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);
  const results = [];
  try {
    for (const profile of [
      { theme: 'dark', scale: '100', tv: false },
      { theme: 'light', scale: '100', tv: false },
      { theme: 'dark', scale: '150', tv: false },
      { theme: 'dark', scale: '100', tv: true },
    ]) {
      const name = `${profile.theme} ${profile.scale}%${profile.tv ? ' TV' : ''}`;
      await page.evaluate(({ theme, scale, tv }) => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-interface-scale', scale);
        if (tv) localStorage.setItem('wlib-tv-mode', 'on');
        else localStorage.removeItem('wlib-tv-mode');
        localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: true, lc_enabled: true }));
        localStorage.setItem('wlib-mock-games', JSON.stringify([]));
        // The mock partner lookup answers one fixed game for every thread; turn it off.
        localStorage.setItem('wlib-mock-add-game', 'not-in-catalog');
      }, profile);
      await page.goto(new URL('/#/', url).toString());
      await page.reload();
      await page.getByRole('heading', { name: 'Your library' }).waitFor();
      await page.keyboard.press('Control+n');
      const dialog = page.getByRole('dialog', { name: 'Add game' });
      await dialog.waitFor();
      const lookup = dialog.locator('#add-game-lookup');
      await page.waitForFunction(() => document.activeElement?.id === 'add-game-lookup');
      await page.keyboard.type('Quest');
      const list = dialog.locator('#add-game-lookup-list');
      await dialog.locator('[data-lookup-option="result"]').first().waitFor();
      check((await lookup.getAttribute('aria-expanded')) === 'true', `${name}: list not expanded`);

      // The list stays inside the dialog and every option has readable text.
      const box = await dialog.boundingBox();
      const listBox = await list.boundingBox();
      check(box && listBox && listBox.x >= box.x - 1 && listBox.x + listBox.width <= box.x + box.width + 1,
        `${name}: list leaves the dialog ${JSON.stringify({ box, listBox })}`);
      const colors = await list.locator('[role="option"]').first().evaluate(el => {
        const style = getComputedStyle(el);
        return { color: style.color, background: getComputedStyle(el.closest('[role="listbox"]')).backgroundColor };
      });
      check(colors.color !== colors.background, `${name}: option text matches its background`);

      // Arrow keys move the active option; Enter chooses it.
      await page.keyboard.press('ArrowDown');
      const activeId = await lookup.getAttribute('aria-activedescendant');
      check(Boolean(activeId), `${name}: ArrowDown set no active option`);
      const chosenTitle = (await page.locator(`[id="${activeId}"]`).innerText()).split('\n')[0].trim();
      await page.keyboard.press('Enter');
      await dialog.locator('[data-selected-item]').first().waitFor();
      const title = await dialog.locator('#add-game-title').inputValue();
      check(title && chosenTitle.includes(title), `${name}: title ${JSON.stringify(title)} not from ${JSON.stringify(chosenTitle)}`);

      // Esc with the list open closes only the list; the next Esc closes the dialog.
      await lookup.focus();
      await page.keyboard.type('Quest');
      await dialog.locator('[data-lookup-option]').first().waitFor();
      await page.keyboard.press('Escape');
      check(await list.isHidden(), `${name}: Esc did not close the list`);
      check(await dialog.isVisible(), `${name}: Esc with the list open closed the dialog`);
      await page.keyboard.press('Escape');
      const confirm = page.getByRole('dialog').filter({ hasText: 'Discard' });
      if (await confirm.count()) await confirm.getByRole('button', { name: /Discard/ }).first().click();
      await dialog.waitFor({ state: 'detached' });
      results.push(name);
    }
    await page.evaluate(() => localStorage.removeItem('wlib-tv-mode'));
    const openMenu = async () => {
      await page.goto(new URL('/#/', url).toString());
      await page.reload();
      await page.getByRole('button', { name: 'More ways to add' }).click();
      await page.getByRole('menuitem', { name: 'Import folder' }).waitFor();
    };
    const select = async name => {
      await openMenu();
      await page.getByRole('menuitem', { name }).click();
    };
    await select('Import folder');
    await page.getByRole('dialog', { name: 'Import folder' }).waitFor();
    await select('Install from archive');
    await page.locator('#install-archive-title').waitFor();
    await select('Import another library');
    await page.locator('.backup-tab-active').filter({ hasText: 'From another app' }).waitFor();
    await select('Browse catalog');
    await page.waitForURL('**/#/discover**');
    await page.evaluate(() => localStorage.setItem('wlib-mock-settings', JSON.stringify({ catalog_enabled: false })));
    await openMenu();
    check(await page.getByRole('menuitem', { name: 'Browse catalog' }).count() === 0, 'Catalog is visible when disabled');
    await page.keyboard.press('Escape');
    results.push('all four menu actions and catalog off');

    await page.getByRole('button', { name: 'Add game', exact: true }).first().click();
    const draft = page.getByRole('dialog', { name: 'Add game' });
    await draft.locator('#add-game-title').fill('My local title');
    await draft.locator('#add-game-engine').fill('My engine');
    await draft.getByRole('button', { name: 'Install from archive' }).click();
    await page.locator('#install-archive-title').waitFor();
    await page.locator('#install-archive-file').fill('/games/Archive-1.2.zip');
    await page.locator('#install-archive-file').press('Tab');
    check(await page.getByPlaceholder('Game title', { exact: true }).inputValue() === 'My local title', 'Installer lost the title');
    await page.getByRole('button', { name: 'Cancel', exact: true }).click();
    await draft.waitFor();
    check(await draft.locator('#add-game-title').inputValue() === 'My local title', 'Cancel lost the title');
    check(await draft.locator('#add-game-engine').inputValue() === 'My engine', 'Cancel lost the engine');
    check(await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')).length === 0), 'Cancel added a game');
    results.push('archive handoff and cancel');
    return `PASS: ${results.join(', ')}`;
  } finally {
    await page.evaluate(({ ks, values }) => ks.forEach((k, i) => {
      if (values[i] === null) localStorage.removeItem(k); else localStorage.setItem(k, values[i]);
    }), { ks: keys, values: old });
  }
}
