// SPDX-License-Identifier: GPL-3.0-or-later
// EasyRPG Player in Settings and Game Detail (library-features 5.2 and 5.6), mock UI.
// Run with: playwright-cli run-code --filename tests/easyrpg_ui_check.js
// Screenshots go to the folder in localStorage key "wlib-check-shots" when set.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-mock-platform', 'wlib-mock-easyrpg', 'wlib-library-view-state', 'wlib-theme'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const shots = await page.evaluate(() => localStorage.getItem('wlib-check-shots') || '');
  const url = page.url();
  const goto = route => page.goto(new URL(`/#${route}`, url).toString());
  const games = [
    { id: 1, title: 'Old RM Game', exe_path: '/g/rm/RPG_RT.exe', engine: 'RPGM', launch_mode: 'auto' },
    { id: 2, title: 'DynRPG Game', exe_path: '/g/dynrpg/RPG_RT.exe', engine: 'RPGM', launch_mode: 'auto' },
    { id: 3, title: 'MV Game', exe_path: '/g/mv/Game.exe', engine: 'RPGM', launch_mode: 'auto' },
  ];
  const dialog = page.getByRole('dialog');
  const stored = id => page.evaluate(id => JSON.parse(localStorage.getItem('wlib-mock-games')).find(game => game.id === id), id);
  const setup = async (platform, easyrpg) => {
    await page.evaluate(([games, platform, easyrpg]) => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-games', JSON.stringify(games));
      localStorage.removeItem('wlib-mock-settings');
      localStorage.setItem('wlib-mock-platform', platform);
      if (easyrpg) localStorage.setItem('wlib-mock-easyrpg', easyrpg); else localStorage.removeItem('wlib-mock-easyrpg');
      localStorage.setItem('wlib-library-view-state', JSON.stringify({ layoutMode: 'list' }));
      localStorage.setItem('wlib-theme', 'dark');
    }, [games, platform, easyrpg]);
    await goto('/'); await page.reload();
    await page.getByRole('row', { name: 'Old RM Game', exact: true }).waitFor();
  };
  const openLaunch = async title => {
    await page.getByRole('row', { name: title, exact: true }).press('Enter');
    await dialog.getByRole('tab', { name: 'Compatibility', exact: true }).click();
  };
  const note = () => dialog.getByTestId('auto-launch-runtime-note');
  // Each choice saves as it changes, and the dialog stays open.
  const save = async () => {
    await page.waitForTimeout(300);
    check(await dialog.isVisible(), 'A saved choice must keep the dialog open');
  };
  try {
    await page.setViewportSize({ width: 1440, height: 900 });

    // Linux, player missing: Wine with the reason and an Install link.
    await setup('linux', '');
    await openLaunch('Old RM Game');
    await note().waitFor();
    check((await note().textContent()).includes('EasyRPG Player is not installed'), `Missing note: ${await note().textContent()}`);
    await dialog.getByTestId('easyrpg-select').waitFor();
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });

    // Install from Settings, then Auto detect uses EasyRPG.
    await goto('/settings'); await page.reload();
    await page.locator('#easyrpg .settings-group-toggle').click();
    await page.getByTestId('easyrpg-install').click();
    await page.getByTestId('easyrpg-status').getByText('Uses the copy wLib installed').waitFor();
    await goto('/'); await page.reload();
    await openLaunch('Old RM Game');
    await dialog.getByText('Auto detect → EasyRPG Player').waitFor();
    if (shots) await dialog.getByTestId('easyrpg-choice').locator('xpath=..').screenshot({ path: `${shots}/easyrpg-detail-linux.png` });

    // Off keeps the game on Wine and saves the choice.
    await dialog.getByTestId('easyrpg-select').selectOption('off');
    await dialog.getByText('EasyRPG is off for this game').waitFor();
    await save();
    check((await stored(1)).easyrpg_mode === 'off', 'Off is saved');
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });

    // DynRPG games stay on Wine with the reason; other RPG Maker games get no choice.
    await openLaunch('DynRPG Game');
    await dialog.getByText('DynRPG plugins').waitFor();
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    await openLaunch('MV Game');
    await page.waitForTimeout(500);
    check(!await dialog.getByTestId('easyrpg-choice').count(), 'No EasyRPG choice for an MV game');
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });

    // Windows: "Play with EasyRPG" switch, off by default, saved as on.
    await setup('windows', 'installed');
    await openLaunch('Old RM Game');
    const toggle = dialog.getByTestId('easyrpg-windows-switch');
    await toggle.waitFor();
    check(!await toggle.isChecked(), 'Play with EasyRPG is off by default on Windows');
    check(!await dialog.getByTestId('easyrpg-select').count(), 'Windows has no Linux select');
    await toggle.check();
    if (shots) await dialog.getByTestId('easyrpg-choice').screenshot({ path: `${shots}/easyrpg-detail-windows.png` });
    await save();
    check((await stored(1)).easyrpg_mode === 'on', 'Windows switch saves on');
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    await openLaunch('MV Game');
    await page.waitForTimeout(500);
    check(!await dialog.getByTestId('easyrpg-choice').count(), 'No Windows switch for an MV game');
    await page.keyboard.press('Escape');

    // Windows Settings: no Flatpak note, Install offered when missing.
    await page.evaluate(() => localStorage.removeItem('wlib-mock-easyrpg'));
    await goto('/settings'); await page.reload();
    await page.locator('#easyrpg .settings-group-toggle').click();
    await page.getByTestId('easyrpg-install').waitFor();
    check(!await page.locator('#easyrpg').getByText('Flatpak').count(), 'No Flatpak note on Windows');
    return 'PASS: Linux missing/installed/off/DynRPG notes, Install from Settings, MV games unchanged, Windows switch';
  } finally {
    await page.evaluate(items => { for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, previous);
    await page.reload();
  }
}
