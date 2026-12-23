// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/settings_ui_check.js.
async page => {
  const url = page.url();
  const keys = ['wlib-mock-settings', 'wlib-mock-platform', 'wlib-mock-games'];
  const old = await page.evaluate(keys => keys.map(k => [k, localStorage.getItem(k)]), keys);
  let step = 'setup';
  try {
    await page.evaluate(() => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-games', '[]');
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ proton_path: '/old', wine_prefix_path: '/prefix', library_folders: ['/existing'], library_folder: '/existing' }));
    });
    await page.goto(new URL('/#/settings', url).toString()); await page.reload();
    const proton = page.locator('#settings-proton-path');
    const prefix = page.locator('#settings-prefix-path');
    await page.locator('#wine-proton .settings-group-toggle').click();
    await proton.waitFor(); await page.waitForFunction(() => !document.querySelector('#settings-proton-path').disabled);
    if (await page.getByRole('button', {name:'Save changes'}).count() || await page.getByRole('button', {name:'Discard', exact:true}).count()) throw Error('Shared save actions remain');
    await page.evaluate(() => {
      window.__data = { ...JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}'), library_folders: ['/existing'], library_folder: '/existing' };
      window.__calls = []; window.__fail = false;
      window.pywebview = {api:{
        save_settings: payload => new Promise(resolve => setTimeout(() => {
          window.__calls.push(payload);
          if (window.__fail) { window.__fail = false; resolve({success:false,error:'fixture failure'}); }
          else { Object.assign(window.__data, payload); resolve({success:true}); }
        }, 500)),
        get_settings: () => new Promise(resolve => setTimeout(() => resolve({...window.__data}), 300)),
      }};
    });
    step = 'backup limit';
    const keep = page.locator('#save-backup-keep');
    const custom = page.getByLabel('Number of save backups to keep');
    await keep.selectOption('custom');
    await custom.press('Tab');
    await page.locator('#keep-error').waitFor();
    await page.getByRole('button', {name: 'Cancel: Save backups to keep per game', exact: true}).click();
    if (await keep.inputValue() !== 'all') throw Error('Custom changed Keep all');
    await keep.selectOption('custom');
    await custom.fill('17'); await custom.press('Tab');
    await page.waitForFunction(() => window.__data.save_backup_keep === 17);
    for (const draft of ['', '0', '1.5', '100']) {
      await custom.fill(draft); await custom.press('Tab');
      await page.locator('#keep-error').waitFor();
      if (await custom.inputValue() !== draft) throw Error('Invalid draft was replaced');
    }
    await custom.press('Escape');
    if (await custom.inputValue() !== '17') throw Error('Cancel lost the saved limit');
    step = 'automatic backups';
    const auto = page.getByRole('switch', {name: 'Back up saves after playing', exact: true});
    const autoKeep = page.locator('#auto-save-backup-keep');
    const autoCustom = page.getByLabel('Number of automatic backups to keep');
    if (await auto.isChecked()) throw Error('Automatic backups must be off by default');
    if (await autoKeep.inputValue() !== '5') throw Error('The automatic limit must be 5 by default');
    await auto.focus(); await page.keyboard.press('Space');
    await page.waitForFunction(() => window.__data.auto_backup_saves === true);
    await autoKeep.selectOption('all');
    await page.waitForFunction(() => window.__data.auto_save_backup_keep === 'all');
    await page.waitForFunction(() => !document.querySelector('#auto-save-backup-keep').disabled);
    await autoKeep.selectOption('custom');
    for (const draft of ['', '0', '1.5', '100']) {
      await autoCustom.fill(draft); await autoCustom.press('Tab');
      await page.locator('#auto-keep-error').waitFor();
    }
    await page.getByRole('button', {name: 'Cancel: Automatic backups to keep per game', exact: true}).click();
    if (await autoKeep.inputValue() !== 'all') throw Error('Cancel lost the automatic limit');
    await autoKeep.selectOption('custom');
    await autoCustom.fill('7'); await autoCustom.press('Enter');
    await page.waitForFunction(() => window.__data.auto_save_backup_keep === 7);
    await page.evaluate(() => { window.__fail = true; });
    await auto.focus(); await page.keyboard.press('Space');
    await page.locator('[data-settings-row="general-auto-backup-saves"]').getByText('Not saved', {exact: false}).waitFor();
    if (!(await auto.isChecked())) throw Error('A failed save must put the switch back');
    await auto.focus(); await page.keyboard.press('Space');
    await page.waitForFunction(() => window.__data.auto_backup_saves === false);
    if (await page.evaluate(() => window.__data.save_backup_keep) !== 17) throw Error('The other limit changed');
    const finder = page.getByRole('searchbox').first();
    await finder.fill('after exit');
    await page.locator('[data-settings-row="general-auto-backup-saves"]').waitFor({state: 'visible'});
    await finder.fill('');
    step = 'first save';
    await proton.fill('/new-proton'); await proton.blur();
    await page.getByText('Saving…', {exact:true}).first().waitFor();
    await prefix.fill('/editing-prefix');
    await page.waitForFunction(() => window.__data.proton_path === '/new-proton');
    await page.getByText('Saved', {exact:true}).first().waitFor();
    if (await prefix.inputValue() !== '/editing-prefix') throw Error('Focused edit was overwritten by reload');
    const limits = await page.evaluate(() => window.__calls.filter(call => 'save_backup_keep' in call).map(call => call.save_backup_keep));
    if (JSON.stringify(limits) !== '[17]') throw Error('Unexpected backup limits: ' + JSON.stringify(limits));
    step = 'prefix save';
    await prefix.blur();
    await page.waitForFunction(() => window.__data.wine_prefix_path === '/editing-prefix');
    step = 'failed save';
    await page.evaluate(() => { window.__fail = true; });
    await proton.fill('/retry'); await proton.blur();
    await page.locator('#wine-proton .settings-group-toggle').click();
    await proton.waitFor({state:'hidden'});
    await page.getByRole('alert').filter({hasText:'fixture failure'}).waitFor();
    if (await proton.inputValue() !== '/retry') throw Error('Failed save lost typed value');
    const search = page.getByRole('searchbox', { name: 'Search settings' });
    await search.fill('no-matching-setting');
    await proton.waitFor({state: 'hidden'});
    await page.getByRole('button', {name: /Review unsaved edits/}).click();
    if (await search.inputValue() || !await proton.evaluate(el => el === document.activeElement)) throw Error('Failed edit was not revealed and focused');
    await proton.blur();
    await page.waitForFunction(() => window.__data.proton_path === '/retry');
    step = 'status save';
    const status = page.getByLabel('Custom status name');
    await status.fill('Custom'); await page.getByRole('button',{name:'Add Status'}).click();
    await page.waitForFunction(() => window.__data.custom_play_statuses?.includes('Custom'));
    const count = await page.evaluate(() => window.__calls.length);
    await status.fill('Custom'); await page.getByRole('button',{name:'Add Status'}).click();
    await page.getByRole('alert').filter({hasText:/already|duplicate/i}).waitFor();
    if (await page.evaluate(() => window.__calls.length) !== count) throw Error('Duplicate status saved');
    step = 'URM and duplicate folder';
    await page.locator('#tools .settings-group-toggle').click();
    const urm = page.locator('#urm-source');
    await urm.fill('/new-mod.rpa'); await urm.blur();
    await page.waitForFunction(() => window.__data.urm_rpa_path === '/new-mod.rpa');
    await page.evaluate(() => { window.pywebview.api.browse_directory = () => '/existing'; });
    await page.getByRole('button',{name:'Add library folder'}).click();
    await page.getByText('That folder is already a library folder.').waitFor();
    if (await page.locator('#library').getByText('/existing',{exact:true}).count() !== 1) throw Error('Duplicate folder was added');
    step = 'closing and notifications';
    const closing = page.locator('#settings-close-behavior');
    const trayOption = closing.locator('option[value="tray"]');
    if (await closing.inputValue() !== 'ask') throw Error('Closing must ask by default');
    if (await trayOption.isDisabled()) throw Error('The tray choice is off on a desktop with a tray');
    if (await page.getByTestId('close-behavior-no-tray').count()) throw Error('A reason shows on a desktop with a tray');
    await closing.selectOption('tray');
    await page.waitForFunction(() => window.__data.close_behavior === 'tray');
    await page.waitForFunction(() => !document.querySelector('#settings-close-behavior').disabled);
    await page.evaluate(() => { window.__fail = true; });
    await closing.selectOption('quit');
    await page.locator('[data-settings-row="advanced-close-window"]').getByText('Not saved', {exact: false}).waitFor();
    if (await closing.inputValue() !== 'tray') throw Error('A failed save must put the choice back');
    // "Remember my choice" in the question changes the open page too.
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-close-behavior-changed', {detail: 'finish'})));
    await page.waitForFunction(() => document.querySelector('#settings-close-behavior').value === 'finish');
    const notices = page.getByRole('switch', {name: 'Download notifications', exact: true});
    const awake = page.getByRole('switch', {name: 'Keep the computer awake while downloading', exact: true});
    if (!(await notices.isChecked()) || await awake.isChecked()) throw Error('Wrong defaults of the download switches');
    await notices.focus(); await page.keyboard.press('Space');
    await page.waitForFunction(() => window.__data.download_notifications === false);
    await awake.focus(); await page.keyboard.press('Space');
    await page.waitForFunction(() => window.__data.keep_awake_downloads === true);
    await search.fill('tray');
    await closing.waitFor({state: 'visible'});
    if (await proton.isVisible()) throw Error('Search for "tray" shows other rows');
    await search.fill('');
    step = 'leave flush';
    await page.getByLabel('Library folder pattern').fill('{title}/new');
    await page.evaluate(() => { window.location.hash = '#/'; });
    await page.waitForFunction(() => window.__data.library_folder_pattern === '{title}/new');
    step = 'desktop without a tray';
    await page.evaluate(() => { Object.assign(window.__data, {tray_available: false, close_behavior: 'tray'}); window.location.hash = '#/settings'; });
    const reason = page.getByTestId('close-behavior-no-tray');
    await reason.filter({hasText: 'this desktop has none'}).waitFor();
    if (!(await trayOption.isDisabled()) || await closing.inputValue() !== 'tray') throw Error('The stored choice must stay, but cannot be chosen');
    if (!(await closing.getAttribute('aria-describedby') || '').includes('settings-close-behavior-no-tray')) throw Error('The reason does not describe the choice');
    await closing.selectOption('finish');
    await page.waitForFunction(() => window.__data.close_behavior === 'finish');
    return 'PASS: autosave progress, failure retry, reload protection, duplicate status, leave flush, closing choice and download switches';
  } catch (error) { throw new Error(`${step}: ${error}`);
  } finally {
    await page.evaluate(old => { delete window.pywebview; for (const [k,v] of old) v === null ? localStorage.removeItem(k) : localStorage.setItem(k,v); },old);
    await page.goto(url);
  }
}
