// SPDX-License-Identifier: GPL-3.0-or-later
async page => {
  const url = page.url(), viewport = page.viewportSize();
  const platform = await page.evaluate(() => localStorage.getItem('wlib-mock-platform'));
  try {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(new URL('/#/',url).toString());
    await page.evaluate(() => {
      localStorage.setItem('wlib-mock-platform', 'linux');
      window.__saves = 0; window.__available = false;
      window.pywebview = {api:{
        get_settings: () => window.__available ? {proton_path:'/stored', wine_prefix_path:'/prefix', library_folder:'', library_folders:[], custom_play_statuses:[], collections:[]} : Promise.reject(new Error('database locked')),
        save_settings: () => { window.__saves++; return {success:true}; },
        list_companion_tools: () => window.__available ? {success:true, tools:[]} : Promise.reject(new Error('database locked')),
      }};
    });
    await page.getByRole('link',{name:'Settings',exact:true}).click();
    await page.getByRole('alert').filter({hasText:'Could not load settings'}).waitFor();
    const folder = page.getByLabel('Browser downloads folder', { exact: true });
    if (!await folder.isDisabled()) throw Error('Field is enabled after settings load failed');
    if (!await page.getByLabel('Enable debug logging').isDisabled()) throw Error('Immediate toggle is enabled after settings load failed');
    await page.getByRole('link',{name:'Library',exact:true}).click();
    await page.waitForTimeout(200);
    if (await page.evaluate(() => window.__saves) !== 0) throw Error('Failed load caused a save');
    await page.evaluate(() => { window.__available = true; });
    await page.getByRole('link',{name:'Settings',exact:true}).click();
    await page.waitForFunction(() => document.querySelector('[aria-label="Browser downloads folder"]') && !document.querySelector('[aria-label="Browser downloads folder"]').disabled);
    await page.getByLabel('Browser downloads folder', { exact: true }).fill('/new-downloads');
    await page.getByLabel('Browser downloads folder', { exact: true }).blur();
    await page.waitForFunction(() => window.__saves === 1);

    // Retry on the page brings every group back, not only the main form.
    await page.evaluate(() => { location.hash = '#/'; window.__available = false; });
    await page.locator('.settings-page').waitFor({state:'detached'});
    await page.evaluate(() => { location.hash = '#/settings'; });
    await page.getByRole('alert').filter({hasText:'Could not load settings'}).waitFor();
    const fields = ['#settings-pre_launch_command','#settings-easyrpg-player-path','#torrent-seed-mode'];
    for (const field of fields) if (!await page.locator(field).isDisabled()) throw Error(`${field} is enabled after a failed load`);
    // A closed group does not claim a value that it could not read.
    for (const id of ['launch-commands','torrents','html-games','source-sites','custom-tools']) {
      await page.locator(`#${id}-summary`).waitFor({timeout:3000});
      const said = await page.locator(`#${id}-summary`).textContent();
      if (!said.includes('Could not load')) throw Error(`${id} says "${said}" after a failed load`);
    }
    await page.evaluate(() => { window.__available = true; });
    const retry = page.getByRole('button',{name:'Retry',exact:true});
    await retry.focus(); await page.keyboard.press('Enter');
    for (const field of fields) await page.waitForFunction(field => !document.querySelector(field).disabled, field, {timeout:5000});
    await retry.waitFor({state:'detached'});
    if (await page.evaluate(() => document.activeElement?.id) !== 'settings-search-desktop') throw Error('Retry lost the focus');

    // One failed group: the page says which one, and Retry keeps an edit that is not saved.
    await page.evaluate(() => {
      location.hash = '#/';
      window.__reads = 0; window.__failSave = false;
      window.pywebview.api.get_easyrpg_status = () => window.__status ? {success:true, available:false, reason:'Not installed', can_install:false} : Promise.reject(new Error('no answer'));
      window.pywebview.api.save_settings = () => window.__failSave ? {success:false, error:'fixture failure'} : {success:true};
    });
    await page.locator('.settings-page').waitFor({state:'detached'});
    await page.evaluate(() => { location.hash = '#/settings'; });
    const line = page.getByRole('alert').filter({hasText:'Could not load these settings: EasyRPG Player.'});
    await line.waitFor();
    await page.evaluate(() => { window.__failSave = true; window.__status = true; });
    const downloads = page.getByLabel('Browser downloads folder', { exact: true });
    await downloads.fill('/draft'); await downloads.blur();
    await page.getByRole('alert').filter({hasText:'Fixture failure'}).waitFor();
    await retry.click();
    await line.waitFor({state:'detached'});
    if (await downloads.inputValue() !== '/draft') throw Error('Retry replaced an edit that was not saved');
    return 'PASS: failed settings load blocks autosaves; Retry brings every group back and keeps unsaved edits';
  } finally { await page.evaluate(old => { delete window.pywebview; old === null ? localStorage.removeItem('wlib-mock-platform') : localStorage.setItem('wlib-mock-platform', old); }, platform); if (viewport) await page.setViewportSize(viewport); await page.goto(url); await page.reload(); }
}
