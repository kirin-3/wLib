// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/no_backdrop_blur_ui_check.js.
// Dialogs over the library use a solid scrim: no element may use a backdrop filter.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url();
  const keys = ['wlib-mock-games', 'wlib-mock-platform'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  // Every element on the page, with its computed backdrop-filter when it is not "none".
  const filtered = () => page.evaluate(() => [...document.querySelectorAll('*')]
    .map(element => ({ element, value: getComputedStyle(element).backdropFilter || getComputedStyle(element).webkitBackdropFilter || 'none' }))
    .filter(item => item.value && item.value !== 'none')
    .map(item => `${item.element.tagName.toLowerCase()}.${String(item.element.className).slice(0, 60)}: ${item.value}`));
  const scrimOf = dialog => dialog.evaluate(element => {
    let node = element;
    while (node && !node.classList.contains('fixed')) node = node.parentElement;
    const scrim = node && [...node.children].find(child => child.classList.contains('inset-0') && child.classList.contains('absolute'));
    return scrim ? getComputedStyle(scrim).backgroundColor : '';
  });
  const results = [];
  try {
    await page.evaluate(() => { delete window.pywebview; localStorage.setItem('wlib-mock-games', JSON.stringify([1,2,3,4,5,6].map(id => ({ id, title: `Blur fixture ${id}`, exe_path: `/games/${id}/game` })))); localStorage.setItem('wlib-mock-platform', 'linux'); });
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.locator('.game-card').first().waitFor({ timeout: 10000 });

    // Confirm dialog, opened through the shared helper.
    await page.evaluate(async () => {
      const { confirmAction } = await import('/src/utils/confirm.ts');
      void confirmAction({ title: 'Blur fixture', message: 'Check the overlay.', confirmLabel: 'OK' });
    });
    const confirm = page.getByRole('dialog', { name: 'Blur fixture', exact: true });
    await confirm.waitFor();
    check((await filtered()).length === 0, `Confirm dialog: ${JSON.stringify(await filtered())}`);
    const confirmScrim = await scrimOf(confirm);
    check(['rgba(0, 0, 0, 0.85)', 'oklab(0 0 0 / 0.85)'].includes(confirmScrim), `Confirm dialog scrim is ${confirmScrim}`);
    results.push('confirm');
    await confirm.getByRole('button', { name: 'Cancel' }).click();
    await confirm.waitFor({ state: 'detached' });

    // Add game, from the library header.
    await page.locator('.library-add-menu').getByRole('button', { name: 'Add game', exact: true }).click();
    const add = page.getByRole('dialog').filter({ hasText: 'Add game' }).first();
    await add.waitFor();
    check((await filtered()).length === 0, `Add game: ${JSON.stringify(await filtered())}`);
    results.push('add game');
    await page.keyboard.press('Escape');
    await add.waitFor({ state: 'detached' });

    // Install archive, through its app-wide event.
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-install-archive', { detail: {} })));
    const archive = page.getByRole('dialog').filter({ hasText: /archive/i }).first();
    await archive.waitFor();
    check((await filtered()).length === 0, `Install archive: ${JSON.stringify(await filtered())}`);
    results.push('install archive');
    return `PASS: no backdrop filter with the ${results.join(', ')} dialogs open, and the confirm scrim is black at 85%`;
  } finally {
    await page.evaluate(items => { delete window.pywebview; for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, old);
    await page.goto(url);
  }
}
