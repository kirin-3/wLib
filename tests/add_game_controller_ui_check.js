// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/add_game_controller_ui_check.js.
// Add game with a controller: focus starts in the shared input, the D-pad walks the
// fields in order, the hints bar names Menu as Save, and Menu saves (or goes to the
// field to fix, as the Save button does).
async page => {
  const old = await page.evaluate(() => localStorage.getItem('wlib-mock-games'));
  const url = page.url();
  const fail = message => { throw Error(message); };
  try {
    await page.goto(new URL('/#/', url).toString()); await page.reload();
    await page.getByRole('heading', { name: 'Your library' }).waitFor();
    const dispatch = async action => page.evaluate(async action => {
      const module = await import('/src/utils/controllerActions.ts'); // by URL: the resource timing buffer can be full in Vite dev
      const modality = await import('/src/utils/inputModality.ts');
      modality.setInputModality('controller');
      module.dispatchController(action, () => {});
      window.dispatchEvent(new Event('wlib-controller-action'));
    }, action);
    const activeName = () => page.evaluate(() => {
      const el = document.activeElement;
      if (!(el instanceof HTMLElement)) return '';
      const label = el.id ? document.querySelector(`label[for="${el.id}"]`) : null;
      return (label?.textContent || el.getAttribute('aria-label') || el.textContent || '').replace(/\s+/g, ' ').trim();
    });
    await page.keyboard.press('Control+n');
    const dialog = page.getByRole('dialog', { name: 'Add game' });
    await dialog.waitFor();
    await page.waitForFunction(() => document.activeElement?.id === 'add-game-lookup');
    if (!(await page.locator('#add-game-lookup').evaluate(el => el.hasAttribute('data-controller-primary')))) fail('Shared input is not the controller primary');

    // The D-pad and A choose a suggestion. Back closes the list and keeps the draft.
    const lookup = dialog.locator('#add-game-lookup');
    await lookup.fill('https://vndb.org/v12345');
    await dialog.locator('[data-lookup-option="identity"]').waitFor();
    await dispatch({ type: 'move', direction: 'down' });
    if (!await dialog.locator('[data-lookup-option="identity"]:focus').count()) fail('D-pad missed the suggestion');
    await dispatch({ type: 'back' });
    if (await dialog.locator('[data-lookup-option]').count() || !await lookup.evaluate(el => el === document.activeElement)
        || !await lookup.inputValue()) fail('Back lost the draft or left the list open');
    await lookup.fill('Controller suggestion');
    await dialog.locator('[data-lookup-option="title"]').waitFor();
    await dispatch({ type: 'move', direction: 'down' });
    await dispatch({ type: 'activate' });
    if (await dialog.locator('#add-game-title').inputValue() !== 'Controller suggestion') fail('A missed the suggestion');
    await dialog.locator('#add-game-title').fill('');
    await lookup.focus();

    // Down from the top: every field in form order, Title and the executable included.
    const order = [await activeName()];
    for (let i = 0; i < 11; i++) { await dispatch({ type: 'move', direction: 'down' }); order.push(await activeName()); }
    const expected = ['Title, game link or code', 'Game title Required', 'Path to executable', 'Ownership', 'Developer', 'Engine', 'Installed version', 'Tags', 'Cover image URL', 'Choose image file', 'Collections', 'Launch options'];
    for (const [i, name] of expected.entries()) if (!order[i]?.startsWith(name)) fail(`D-pad order: ${JSON.stringify(order)}`);
    if (order[2]?.includes('Required')) fail(`Executable must not be marked Required: ${order[2]}`);

    const hints = await page.locator('.controller-hints').innerText();
    if (!/Menu\s+Save/.test(hints)) fail(`Hints bar has no Menu Save: ${hints}`);

    // Menu with no title: like Save, it goes to the field to fix and says why.
    await page.locator('#add-game-developer').focus();
    await dispatch({ type: 'menu' });
    if ((await page.evaluate(() => document.activeElement?.id)) !== 'add-game-title') fail('Menu did not focus the missing title');
    if ((await page.locator('#add-game-save-reason').innerText()) !== 'Add a title.') fail('No Save reason');

    // Title-only save defaults to Wishlist and shows the resulting state before saving.
    const ownership = page.locator('#add-game-ownership');
    if (await ownership.inputValue() !== 'wishlist') fail('Expected Wishlist before choosing a file');
    const summaryText = await page.locator('[data-ownership-summary]').innerText();
    if (!summaryText.includes('Wishlist') || !summaryText.includes('Set up')) fail(`Unexpected ownership summary: ${summaryText}`);
    await page.fill('#add-game-title', 'Controller Title Only');
    await dispatch({ type: 'menu' });
    await dialog.waitFor({ state: 'detached' });
    await page.getByText('Added “Controller Title Only” to your wishlist.').waitFor();

    // Reopen with the same title: non-blocking warning offers Open existing and Continue, and allows a separate save.
    await page.keyboard.press('Control+n');
    await dialog.waitFor();
    await page.fill('#add-game-title', 'Controller Title Only');
    const titleWarning = page.locator('[data-title-warning]');
    await titleWarning.waitFor();
    if (!(await titleWarning.getByRole('button', { name: 'Open existing' }).isVisible())) fail('Title warning missing Open existing');
    await titleWarning.getByRole('button', { name: 'Continue' }).click();
    await titleWarning.waitFor({ state: 'detached' });

    await page.fill('#add-game-title', 'Controller add check');
    await page.fill('#add-game-exe', '/games/controller-add/game.sh');
    if (await ownership.inputValue() !== 'owned') fail('Expected Owned after choosing a file');
    await ownership.selectOption('unknown');
    await page.fill('#add-game-exe', '/games/controller-add/other.sh');
    if (await ownership.inputValue() !== 'unknown') fail('A path change overwrote explicit ownership');
    await dispatch({ type: 'menu' });
    await dialog.waitFor({ state: 'detached' });
    await page.getByText('Added “Controller add check”.').waitFor();
    const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.title === 'Controller add check'));
    if (saved?.ownership !== 'unknown') fail('Menu save lost explicit ownership');
    const wishOnly = await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.title === 'Controller Title Only'));
    if (!wishOnly || wishOnly.exe_path !== '' || wishOnly.ownership !== 'wishlist') fail('Title-only save did not persist as pathless wishlist');
    return `PASS: controller order ${order.join(' > ')}; title-only, warning and Menu saves`;
  } finally {
    await page.evaluate(async value => {
      (await import('/src/utils/inputModality.ts')).setInputModality('pointer');
      value === null ? localStorage.removeItem('wlib-mock-games') : localStorage.setItem('wlib-mock-games', value);
    }, old);
    await page.goto(url);
  }
}
