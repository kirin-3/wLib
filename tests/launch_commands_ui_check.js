// SPDX-License-Identifier: GPL-3.0-or-later
// Launch commands in Game Detail and Settings (library-features task 3.5), mock UI.
// Run with: playwright-cli run-code --filename tests/launch_commands_ui_check.js
// Screenshots go to the folder in localStorage key "wlib-check-shots" when set.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-mock-platform', 'wlib-library-view-state', 'wlib-theme', 'wlib-interface-scale'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const shots = await page.evaluate(() => localStorage.getItem('wlib-check-shots') || '');
  const url = page.url();
  const goto = route => page.goto(new URL(`/#${route}`, url).toString());
  const games = [
    { id: 1, title: 'Imported Commands', exe_path: '/g/1/game.sh', launch_mode: 'native', pre_launch_command: 'rclone sync remote:saves %game_dir%/save', post_exit_command: '', launch_commands_review: 1 },
    { id: 2, title: 'Failing Before', exe_path: '/g/2/game.sh', launch_mode: 'native', pre_launch_command: 'false', post_exit_command: '' },
    { id: 3, title: 'Failing After', exe_path: '/g/3/game.sh', launch_mode: 'native', pre_launch_command: '', post_exit_command: 'false' },
  ];
  const storedGame = id => page.evaluate(id => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.id === id), id);
  const dialog = page.getByRole('dialog');
  const toast = text => page.locator('[role="alert"], [role="status"]').filter({ hasText: text }).first();
  const openGame = async title => {
    await page.getByRole('row', { name: title, exact: true }).press('Enter');
    await dialog.getByRole('heading', { name: title }).first().waitFor();
  };
  const closeDialog = async () => { await page.keyboard.press('Escape'); await dialog.waitFor({ state: 'hidden' }); };
  try {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.evaluate(games => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ pre_launch_command: 'notify-send "every game"', launch_commands_review: false }));
      localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode: 'list' }));
      localStorage.setItem('wlib-theme', 'dark');
      localStorage.setItem('wlib-interface-scale', '100');
    }, games);
    await goto('/'); await page.reload();
    await page.getByRole('row', { name: 'Imported Commands', exact: true }).waitFor();

    // A command under review refuses the launch; the toast opens the Launch tab.
    await openGame('Imported Commands');
    await dialog.getByRole('button', { name: 'Play', exact: true }).first().click();
    await closeDialog().catch(() => {});
    await toast('Review them in Game Detail').waitFor();
    await page.getByRole('button', { name: 'Review commands' }).first().click();
    const banner = dialog.getByTestId('launch-commands-review');
    await banner.waitFor();
    check(await dialog.getByRole('tab', { name: 'Launch', exact: true }).getAttribute('aria-selected') === 'true', 'Review opens the Launch tab');
    const integrations = dialog.getByTestId('launch-integrations');
    check(await integrations.evaluate(el => el.open), 'Review opens Launch > Integrations');
    check((await dialog.getByTestId('launch-integrations-state').textContent()) === 'Commands wait for review', 'The Integrations summary names the review');
    const beforeField = dialog.getByTestId('launch-command-pre_launch_command');
    check(await beforeField.inputValue() === 'rclone sync remote:saves %game_dir%/save', 'Before field shows the imported command');
    check((await dialog.getByTestId('game-launch-commands').textContent()).includes('outside the sandbox'), 'Help line says the command runs on the host');
    await banner.scrollIntoViewIfNeeded();
    if (shots) await dialog.getByTestId('game-launch-commands').screenshot({ path: `${shots}/launch-commands-review-dark.png` });
    await dialog.getByTestId('launch-commands-allow').click();
    await banner.waitFor({ state: 'hidden' });
    check((await storedGame(1)).launch_commands_review === 0, 'Allow ends the review');

    // Field validation: an unclosed quote is refused next to the field.
    await beforeField.fill('notify-send "Game started');
    await beforeField.press('Tab');
    await dialog.getByText('A quote is not closed').first().waitFor();
    check((await storedGame(1)).pre_launch_command === 'rclone sync remote:saves %game_dir%/save', 'A bad command is not saved');
    await beforeField.fill('notify-send "Game started"');
    await beforeField.press('Tab');
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-games'))[0].pre_launch_command === 'notify-send "Game started"');
    await closeDialog();

    // Clear removes the commands that wait for review.
    await page.evaluate(() => {
      const games = JSON.parse(localStorage.getItem('wlib-mock-games'));
      games[0].launch_commands_review = 1;
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
    });
    await page.reload();
    await openGame('Imported Commands');
    await dialog.getByRole('tab', { name: 'Launch', exact: true }).click();
    await dialog.getByTestId('launch-commands-clear').click();
    await dialog.getByTestId('launch-commands-review').waitFor({ state: 'hidden' });
    check((await storedGame(1)).pre_launch_command === '', 'Clear removes the command');
    check(await dialog.getByTestId('launch-command-pre_launch_command').inputValue() === '', 'Clear empties the field');
    await closeDialog();

    // A failed Before command shows its text in the launch error.
    await openGame('Failing Before');
    await dialog.getByRole('button', { name: 'Play', exact: true }).first().click();
    await toast('Before launch command failed (exit code 1)').waitFor();
    await closeDialog().catch(() => {});

    // A failed After command shows a warning after Stop.
    await page.evaluate(() => { for (const button of document.querySelectorAll('[role="alert"] button[aria-label*="Dismiss"], [role="status"] button[aria-label*="Dismiss"]')) button.click(); });
    await openGame('Failing After');
    await dialog.getByRole('button', { name: 'Play', exact: true }).first().click();
    // Stop is ignored while the launch guard holds; try until the confirm shows.
    const confirmStop = page.getByRole('button', { name: 'Stop game', exact: true });
    for (let attempt = 0; attempt < 20 && !await confirmStop.count(); attempt += 1) {
      await dialog.getByRole('button', { name: 'Stop', exact: true }).first().click();
      await page.waitForTimeout(500);
    }
    await confirmStop.click();
    await toast('After exit command failed (exit code 1)').waitFor();
    check((await toast('After exit command failed').textContent()).includes('Failing After'), 'The warning names the game');
    await closeDialog().catch(() => {});

    // Settings: global commands, review banner, validation.
    await page.evaluate(() => {
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ pre_launch_command: 'notify-send "every game"', post_exit_command: '', launch_commands_review: true }));
    });
    await goto('/settings'); await page.reload();
    const group = page.locator('#launch-commands');
    await group.scrollIntoViewIfNeeded();
    const settingsBanner = page.getByTestId('settings-launch-commands-review');
    await settingsBanner.waitFor();
    if (shots) await group.screenshot({ path: `${shots}/launch-commands-settings-dark.png` });
    await page.getByTestId('settings-launch-commands-allow').click();
    await settingsBanner.waitFor({ state: 'hidden' });
    check(await page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings')).launch_commands_review) === false, 'Settings Allow ends the review');
    const afterSetting = page.getByTestId('settings-post_exit_command');
    await afterSetting.fill('echo \\');
    await afterSetting.press('Tab');
    await group.getByText('The line ends with a backslash').first().waitFor();
    await afterSetting.fill('notify-send done');
    await afterSetting.press('Tab');
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-settings')).post_exit_command === 'notify-send done');

    // Settings search finds the rows.
    await page.getByRole('searchbox').first().fill('after exit');
    await page.getByTestId('settings-post_exit_command').waitFor();

    // Light theme and 150 %: the banner and fields fit.
    for (const [theme, scale] of [['light', '100'], ['dark', '150']]) {
      await page.evaluate(([theme, scale]) => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-interface-scale', scale);
        const games = JSON.parse(localStorage.getItem('wlib-mock-games'));
        games[0].pre_launch_command = 'rclone sync remote:saves %game_dir%/save';
        games[0].launch_commands_review = 1;
        localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      }, [theme, scale]);
      await goto('/'); await page.reload();
      await openGame('Imported Commands');
      await dialog.getByRole('tab', { name: 'Launch', exact: true }).click();
      const commands = dialog.getByTestId('game-launch-commands');
      await commands.scrollIntoViewIfNeeded();
      const box = await commands.boundingBox();
      const dialogBox = await dialog.boundingBox();
      check(box && dialogBox && box.x >= dialogBox.x - 1 && box.x + box.width <= dialogBox.x + dialogBox.width + 1, `Commands fit at ${theme} ${scale}%`);
      if (shots) await commands.screenshot({ path: `${shots}/launch-commands-${theme}-${scale}.png` });
      await closeDialog();
    }
    return 'PASS: review refuses launch, Allow, Clear, validation, Before failure, After warning, Settings group, search, themes';
  } finally {
    await page.evaluate(items => { for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, previous);
    await page.reload();
  }
}
