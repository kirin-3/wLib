// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/add_game_collections_ui_check.js.
// The Collections group of Add game: the default from Settings, ticks with the mouse, the
// keyboard and a controller, a new collection, a taken name, the question before closing,
// a collection that is gone, both themes and a narrow window.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const same = (got, want, message) => check(JSON.stringify(got) === JSON.stringify(want), `${message}: ${JSON.stringify(got)}, expected ${JSON.stringify(want)}`);
  const url = page.url();
  const viewport = page.viewportSize();
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-mock-smart-collections', 'wlib-library-view-state', 'wlib-theme'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
      for (const key of ['wlib-mock-smart-collections', 'wlib-library-view-state']) localStorage.removeItem(key);
      localStorage.setItem('wlib-theme', 'dark');
      localStorage.setItem('wlib-mock-games', JSON.stringify([{ id: 1, title: 'Alpha', exe_path: '/games/alpha/game.sh', collections: [] }]));
      localStorage.setItem('wlib-mock-settings', JSON.stringify({
        collections: ['Inbox', 'Backlog', 'Best of'], new_game_collection: 'Inbox',
        library_filter_presets: [{ name: "Ren'Py now", filterEngines: ["Ren'Py"] }],
      }));
    });
    await page.goto(new URL('/#/', url).toString()); await page.reload();
    await page.getByRole('heading', { name: 'Your library' }).waitFor();

    const dialog = page.getByRole('dialog', { name: 'Add game' });
    const group = dialog.locator('[data-add-game-collections]');
    const toggle = group.getByRole('button', { name: /^Collections/ });
    const chip = name => group.getByRole('button', { name, exact: true });
    const ticked = () => group.locator('[aria-pressed="true"]').allInnerTexts();
    const focused = () => page.evaluate(() => document.activeElement?.textContent?.trim() ?? '');
    const openForm = async title => {
      await page.keyboard.press('Control+n');
      await dialog.waitFor();
      await group.getByText('Inbox').first().waitFor({ state: 'attached' });
      if (title) await dialog.locator('#add-game-title').fill(title);
    };
    const save = async () => {
      await dialog.getByRole('button', { name: 'Save to library' }).click();
      await dialog.waitFor({ state: 'detached' });
    };
    const members = title => page.evaluate(title => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.title === title)?.collections, title);
    const changeSettings = fields => page.evaluate(fields => {
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ ...JSON.parse(localStorage.getItem('wlib-mock-settings')), ...fields }));
    }, fields);

    // Closed at first, and the heading names the default. An unchanged form closes without a question.
    await openForm('');
    check(await toggle.getAttribute('aria-expanded') === 'false', 'The group must be closed at first');
    check(/Collections\s*Inbox/.test(await toggle.innerText()), `Heading: ${await toggle.innerText()}`);
    check(!await chip('Inbox').isVisible(), 'The list must be hidden while the group is closed');
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'detached' });
    await openForm('Default only');
    await save();
    same(await members('Default only'), ['Inbox'], 'Default');

    // Mouse.
    await openForm('Mouse');
    await toggle.click();
    await group.getByText('Smart collections are not listed: they fill themselves from their rules.').waitFor();
    check(await group.getByRole('button', { name: "Ren'Py now" }).count() === 0, 'A smart collection is offered');
    await chip('Backlog').click();
    await chip('Inbox').click();
    same(await ticked(), ['Backlog'], 'Ticks with the mouse');
    check(/Collections\s*Backlog/.test(await toggle.innerText()), `Heading after ticks: ${await toggle.innerText()}`);
    await save();
    same(await members('Mouse'), ['Backlog'], 'Mouse');

    // Keyboard: the focus stays on the collection, and its state is announced as pressed.
    await openForm('Keyboard');
    await toggle.focus();
    await page.keyboard.press('Enter');
    await page.keyboard.press('Tab');
    check(await focused() === 'Inbox', `Tab goes to the first collection, not ${await focused()}`);
    await page.keyboard.press('Space');
    check(await focused() === 'Inbox' && await chip('Inbox').getAttribute('aria-pressed') === 'false', 'Space must untick Inbox and keep the focus');
    await save();
    same(await members('Keyboard'), [], 'Unticked default');
    check(await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings')).new_game_collection) === 'Inbox', 'The setting must not change');

    // Controller: A opens the group, the D-pad reaches the collections, A ticks, Menu saves.
    const dispatch = action => page.evaluate(async action => {
      (await import('/src/utils/inputModality.ts')).setInputModality('controller');
      (await import('/src/utils/controllerActions.ts')).dispatchController(action, () => {});
      window.dispatchEvent(new Event('wlib-controller-action'));
    }, action);
    await openForm('Controller');
    await toggle.focus();
    await dispatch({ type: 'activate' });
    await chip('Inbox').waitFor();
    await dispatch({ type: 'move', direction: 'down' });
    // Down goes to the nearest button of the row, which depends on the widths.
    check(['Inbox', 'Backlog', 'Best of'].includes(await focused()), `D-pad down goes to ${await focused()}`);
    for (let i = 0; i < 2 && await focused() !== 'Inbox'; i++) await dispatch({ type: 'move', direction: 'left' });
    await dispatch({ type: 'move', direction: 'right' });
    check(await focused() === 'Backlog', `D-pad right goes to ${await focused()}`);
    await dispatch({ type: 'activate' });
    check(await focused() === 'Backlog' && await chip('Backlog').getAttribute('aria-pressed') === 'true', 'A must tick Backlog and keep the focus');
    await dispatch({ type: 'menu' });
    await dialog.waitFor({ state: 'detached' });
    same(await members('Controller'), ['Inbox', 'Backlog'], 'Controller');
    await page.evaluate(async () => (await import('/src/utils/inputModality.ts')).setInputModality('pointer'));

    // Only a changed tick: wLib asks before it closes. Back to the default: it does not.
    await openForm('');
    await toggle.click();
    await chip('Backlog').click();
    await page.keyboard.press('Escape');
    const question = page.getByRole('dialog', { name: 'Discard this game?' });
    await question.getByRole('button', { name: 'Keep editing' }).click();
    same(await ticked(), ['Inbox', 'Backlog'], 'Ticks after Keep editing');
    await chip('Backlog').click();

    // A taken name keeps the input; a new collection is ticked and stays after a cancel.
    await dialog.locator('#add-game-title').fill('Created');
    const name = group.getByLabel('New collection');
    await name.fill('backlog');
    await name.press('Enter');
    await group.getByRole('alert').filter({ hasText: /already exists/ }).waitFor();
    check(await dialog.locator('#add-game-title').inputValue() === 'Created', 'A taken name lost the title');
    await name.fill('To translate');
    await group.getByRole('button', { name: 'Add collection' }).click();
    await chip('To translate').waitFor();
    same(await ticked(), ['Inbox', 'To translate'], 'Ticks after a new collection');
    await page.keyboard.press('Escape');
    await question.getByRole('button', { name: 'Discard' }).click();
    await dialog.waitFor({ state: 'detached' });
    await openForm('Created');
    await toggle.click();
    same(await ticked(), ['Inbox'], 'A new form starts with the default');
    await chip('To translate').click();
    await save();
    same(await members('Created'), ['Inbox', 'To translate'], 'New collection');

    // Sync removes a ticked collection while the form is open.
    await openForm('Lost');
    await toggle.click();
    await chip('Backlog').click();
    await chip('Best of').click();
    await toggle.click();
    await changeSettings({ collections: ['Inbox', 'Best of', 'Fresh'] });
    await dialog.getByRole('button', { name: 'Save to library' }).click();
    await group.getByRole('alert').filter({ hasText: "The collection 'Backlog' does not exist." }).waitFor();
    await chip('Fresh').waitFor();
    check(await toggle.getAttribute('aria-expanded') === 'true', 'The error must open the group');
    check(await chip('Backlog').count() === 0, 'The lost collection is still listed');
    check(await members('Lost') === undefined, 'A game was added');
    check(await dialog.locator('#add-game-title').inputValue() === 'Lost', 'The draft lost its title');
    await save();
    same(await members('Lost'), ['Inbox', 'Best of'], 'Save without the lost collection');

    // Both themes and a narrow window: readable text, no sideways scroll, targets of 36px.
    await changeSettings({ collections: ['Inbox', 'Backlog', 'A collection with a really long name 1234'] });
    for (const theme of ['dark', 'light']) {
      await page.evaluate(theme => localStorage.setItem('wlib-theme', theme), theme);
      for (const width of [1280, 420]) {
        await page.setViewportSize({ width, height: 800 });
        await page.reload();
        await page.getByRole('button', { name: 'Add game', exact: true }).first().waitFor();
        await openForm('');
        await toggle.click();
        await chip('A collection with a really long name 1234').click();
        await page.waitForTimeout(250);
        const problems = await group.evaluate(element => {
          const body = element.closest('.add-game-body');
          const found = body.scrollWidth > body.clientWidth + 1 ? [`body scrolls sideways: ${body.scrollWidth} > ${body.clientWidth}`] : [];
          const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
          const over = (color, below) => {
            canvas.fillStyle = `rgb(${below.join(',')})`; canvas.fillRect(0, 0, 1, 1);
            canvas.fillStyle = color; canvas.fillRect(0, 0, 1, 1);
            return [...canvas.getImageData(0, 0, 1, 1).data].slice(0, 3);
          };
          const light = rgb => rgb.map(v => v / 255).map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
            .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
          const surface = over(getComputedStyle(element.closest('.add-game-dialog')).backgroundColor, [0, 0, 0]);
          for (const button of element.querySelectorAll('[aria-pressed]')) {
            const style = getComputedStyle(button);
            const fill = over(style.backgroundColor, surface);
            const [a, b] = [light(over(style.color, fill)), light(fill)].sort((x, y) => y - x);
            const ratio = (a + 0.05) / (b + 0.05);
            if (ratio < 4.5) found.push(`${button.textContent.trim()}: contrast ${ratio.toFixed(2)}`);
            if (button.getBoundingClientRect().height < 35.5) found.push(`${button.textContent.trim()}: ${button.getBoundingClientRect().height}px high`);
          }
          return found;
        });
        same(problems, [], `${theme} ${width}`);
        await page.keyboard.press('Escape');
        await question.getByRole('button', { name: 'Discard' }).click();
        await dialog.waitFor({ state: 'detached' });
      }
    }
    return 'PASS: default, mouse, keyboard and controller ticks, new and taken names, the close question, a lost collection, themes and widths';
  } finally {
    if (viewport) await page.setViewportSize(viewport);
    await page.evaluate(async items => {
      (await import('/src/utils/inputModality.ts')).setInputModality('pointer');
      for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, old);
    await page.goto(url); await page.reload();
  }
}
