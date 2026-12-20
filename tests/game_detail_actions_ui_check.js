// SPDX-License-Identifier: GPL-3.0-or-later
// Run in a fresh playwright-cli session against the Vite mock app.
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  await page.evaluate(() => {
    localStorage.setItem('wlib-mock-games', JSON.stringify([{id:1,title:'Action fixture',exe_path:'/games/Action/Game.exe'}]));
    localStorage.removeItem('wlib-library-view-state');
  });
  await page.reload();
  await page.getByRole('row', { name: 'Action fixture'}).press('Enter');
  const dialog = page.getByRole('dialog', {name:'Action fixture', exact:true});
  const more = dialog.getByRole('button', {name:'More actions'});
  check(await dialog.locator('.footer-action').count() === 0, 'Footer must not contain Remove');
  for (const theme of ['light','dark']) {
    await page.evaluate(theme => { localStorage.setItem('wlib-theme',theme); document.documentElement.classList.toggle('light',theme === 'light'); }, theme);
    await dialog.screenshot({path:`/tmp/wlib-detail-${theme}.png`});
  }
  await more.click();
  await dialog.getByRole('menuitem', {name:'Remove from library'}).waitFor();
  // Safe actions first; a separator; then Move, Uninstall and Remove. The two
  // that delete have danger text, and Uninstall never takes the first focus.
  const menu = dialog.getByRole('menu', {name:'Game actions'});
  const items = (await menu.getByRole('menuitem').allInnerTexts()).map(text => text.trim());
  check(JSON.stringify(items) === JSON.stringify(['Open folder', 'Move…', 'Uninstall…', 'Remove from library']), `More menu order: ${items}`);
  check(await page.evaluate(() => document.activeElement?.textContent?.trim()) === 'Open folder', 'Open folder must take the first focus');
  const danger = await menu.getByRole('menuitem').evaluateAll(els => els.map(el => el.classList.contains('popover-item--danger')));
  check(JSON.stringify(danger) === JSON.stringify([false, false, true, true]), `Danger items: ${danger}`);
  await page.keyboard.press('Escape');
  check(await dialog.isVisible() && await more.getAttribute('aria-expanded') === 'false', 'Escape must close only the menu');
  await more.click();
  await page.evaluate(async () => {
    const url = '/src/utils/controllerActions.ts'; // by URL: the resource timing buffer can be full in Vite dev
    (await import(url)).dispatchController({type:'back'}, () => { window.__backCalled = true; });
  });
  check(await dialog.isVisible() && await more.getAttribute('aria-expanded') === 'false' && !await page.evaluate(() => window.__backCalled), 'Controller Back must close only the menu');
  // Uninstall and Move open above Game Detail. Cancel or Esc closes only them,
  // and focus goes back to More.
  for (const verb of ['Uninstall', 'Move']) {
    await more.click(); await dialog.getByRole('menuitem', {name:`${verb}…`}).click();
    const fileDialog = page.getByRole('dialog', {name: new RegExp(`^${verb} Action fixture`)});
    await fileDialog.waitFor();
    check(await dialog.isVisible(), `${verb} must open above Game Detail`);
    check(await page.evaluate(() => getComputedStyle(document.querySelector('[aria-labelledby="game-detail-title"]').closest('.fixed')).zIndex) === '50', 'Game Detail must stay on its own layer');
    if (verb === 'Uninstall') await page.keyboard.press('Escape');
    else await fileDialog.getByRole('button', {name:'Cancel', exact:true}).click();
    await fileDialog.waitFor({state:'hidden'});
    check(await dialog.isVisible(), `Closing ${verb} must keep Game Detail open`);
    check(await more.evaluate(el => el === document.activeElement), `Focus must go back to More after ${verb}`);
  }
  // A confirmed uninstall closes Game Detail.
  await more.click(); await dialog.getByRole('menuitem', {name:'Uninstall…'}).click();
  const uninstall = page.getByRole('dialog', {name: /^Uninstall Action fixture/});
  const confirmUninstall = uninstall.getByRole('button', {name:'Uninstall', exact:true});
  await page.waitForFunction(() => { const b = [...document.querySelectorAll('button')].find(el => el.textContent.trim() === 'Uninstall'); return !!b && !b.disabled; });
  await confirmUninstall.click();
  await dialog.waitFor({state:'hidden'});
  await uninstall.waitFor({state:'hidden'});
  await page.getByRole('button',{name:'Undo',exact:true}).click();
  // The first toast fades out; wait for it, so the removal toast below is the only Undo.
  await page.getByRole('button',{name:'Undo',exact:true}).waitFor({state:'detached'});
  await page.getByRole('row', { name: 'Action fixture'}).press('Enter');
  await dialog.waitFor();
  await more.click(); await dialog.getByRole('menuitem', {name:'Remove from library'}).click();
  await dialog.waitFor({state:'hidden'});
  await page.getByRole('button',{name:'Undo',exact:true}).click();
  await page.getByRole('row', { name: 'Action fixture'}).waitFor();
  return 'PASS: actions menu order and focus, Escape, Back, Uninstall and Move stacked above Game Detail, confirmed uninstall closes it, removal and Undo';
}
