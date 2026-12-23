// SPDX-License-Identifier: GPL-3.0-or-later
// The question "Keep wLib running?" (App.vue, utils/closeRequest.ts).
// Run with playwright-cli run-code --filename tests/close_question_ui_check.js.
async page => {
  const url = page.url(), viewport = page.viewportSize();
  const keys = ['wlib-mock-platform', 'wlib-mock-settings', 'wlib-mock-games', 'wlib-interface-scale', 'wlib-tv-mode', 'wlib-theme'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  let step = 'setup';
  const work = [
    { kind: 'download', job: '', count: 3, titles: ['Alpha', 'Beta', 'Gamma'] },
    { kind: 'files', job: 'install', count: 1, titles: ['Delta'] },
    { kind: 'game', job: '', count: 1, titles: ['Epsilon with a very long name that has to wrap in the dialog'] },
  ];
  const close = () => page.evaluate(work => window.dispatchEvent(new CustomEvent('wlib-close-request', { detail: { work } })), work);
  const dispatch = action => page.evaluate(async action => {
    const url = '/src/utils/controllerActions.ts';
    (await import(url)).dispatchController(action, () => {});
  }, action);
  const calls = () => page.evaluate(() => window.__calls);
  const dialog = page.getByRole('dialog', { name: 'Keep wLib running?', exact: true });
  const focused = () => page.evaluate(() => document.activeElement?.textContent?.trim() || document.activeElement?.getAttribute('type') || '');
  const open = async (theme, scale, tv) => {
    await page.evaluate(([theme, scale, tv]) => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-mock-settings', '{}');
      localStorage.setItem('wlib-mock-games', '[]');
      localStorage.setItem('wlib-theme', theme);
      localStorage.setItem('wlib-interface-scale', scale);
      localStorage.setItem('wlib-tv-mode', tv);
    }, [theme, scale, tv]);
    await page.goto(new URL('/#/', url).toString()); await page.reload();
    await page.locator('main').first().waitFor();
    await page.evaluate(() => {
      window.__calls = [];
      window.pywebview = { api: {
        close_request_shown: async () => { window.__calls.push(['shown', !!document.querySelector('#confirm-title')]); return { success: true }; },
        answer_close_request: async (...args) => { window.__calls.push(args); return { success: true }; },
      } };
    });
  };
  const fits = async name => {
    const bad = await dialog.evaluate(el => {
      const box = el.getBoundingClientRect(), out = [];
      if (box.left < 0 || box.top < 0 || box.right > innerWidth + 1 || box.bottom > innerHeight + 1) out.push('dialog');
      for (const button of el.querySelectorAll('button, label')) {
        const b = button.getBoundingClientRect();
        if (b.left < box.left - 1 || b.right > box.right + 1 || b.bottom > box.bottom + 1 || button.scrollWidth > button.clientWidth + 1) out.push(button.textContent.trim());
      }
      return out;
    });
    if (bad.length) throw Error(`${name}: outside: ${bad}`);
  };
  try {
    await page.setViewportSize({ width: 1200, height: 800 });
    step = 'keyboard, dark, 100 %';
    await open('dark', '100', 'off');
    await close(); await dialog.waitFor();
    await page.waitForFunction(() => window.__calls.length === 1);
    if (JSON.stringify(await calls()) !== '[["shown",true]]') throw Error('Confirmed before it was on screen: ' + JSON.stringify(await calls()));
    const text = await dialog.textContent();
    for (const part of ['“Alpha”, “Beta” and 1 more', 'The install of “Delta” is running. Quitting stops it', 'Epsilon', 'playtime is not counted']) {
      if (!text.includes(part)) throw Error('Missing: ' + part);
    }
    await page.waitForFunction(() => document.activeElement?.textContent?.trim() === 'Cancel');
    if (await dialog.getByRole('checkbox').isChecked()) throw Error('Remember is ticked');
    await fits(step);
    // A second close keeps the one question and confirms it again.
    await close();
    await page.waitForFunction(() => window.__calls.length === 2);
    if (await dialog.count() !== 1) throw Error('Two questions');
    await page.keyboard.press('Escape'); await dialog.waitFor({ state: 'hidden' });
    await page.waitForFunction(() => JSON.stringify(window.__calls.at(-1)) === '["cancel",false]');
    await close(); await dialog.waitFor();
    await dialog.getByRole('checkbox').focus(); await page.keyboard.press('Space');
    for (let i = 0; i < 6 && await focused() !== 'Keep running'; i++) await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => JSON.stringify(window.__calls.at(-1)) === '["keep",true]');
    if (await dialog.count()) throw Error('The question stayed open');

    step = 'the question comes before another one';
    await page.evaluate(async () => {
      const url = '/src/utils/confirm.ts';
      void (await import(url)).confirmAction({ title: 'Other question', message: 'x', confirmLabel: 'OK' });
    });
    const other = page.getByRole('dialog', { name: 'Other question', exact: true });
    await other.waitFor();
    await close(); await dialog.waitFor();
    await dialog.getByRole('button', { name: 'Quit now', exact: true }).click();
    await page.waitForFunction(() => JSON.stringify(window.__calls.at(-1)) === '["quit",false]');
    await other.getByRole('button', { name: 'OK' }).click(); await other.waitFor({ state: 'hidden' });

    step = 'controller, light, 150 %';
    await open('light', '150', 'off');
    await close(); await dialog.waitFor(); await fits(step);
    await page.waitForFunction(() => document.activeElement?.textContent?.trim() === 'Cancel');
    await dispatch({ type: 'move', direction: 'right' });
    if (await focused() !== 'Quit now') throw Error('Right went to ' + await focused());
    await dispatch({ type: 'move', direction: 'right' });
    if (await focused() !== 'Keep running') throw Error('Right went to ' + await focused());
    await dispatch({ type: 'move', direction: 'up' });
    if (await focused() !== 'checkbox') throw Error('Up went to ' + await focused());
    await dispatch({ type: 'activate' });
    if (!await dialog.getByRole('checkbox').isChecked()) throw Error('A did not tick the checkbox');
    await dispatch({ type: 'back' }); await dialog.waitFor({ state: 'hidden' });
    await page.waitForFunction(() => window.__calls.at(-1)?.[0] === 'cancel');

    step = 'TV mode';
    await page.setViewportSize({ width: 1280, height: 800 });
    await open('dark', '150', 'on');
    if (!await page.evaluate(() => document.documentElement.classList.contains('tv-mode'))) throw Error('TV mode is off');
    await close(); await dialog.waitFor(); await fits(step);
    await page.waitForFunction(() => document.activeElement?.textContent?.trim() === 'Cancel');
    await dispatch({ type: 'move', direction: 'right' }); await dispatch({ type: 'move', direction: 'right' });
    await dispatch({ type: 'activate' });
    await page.waitForFunction(() => JSON.stringify(window.__calls.at(-1)) === '["keep",false]');

    step = 'open a page from the tray';
    await page.evaluate(() => window.dispatchEvent(new CustomEvent('wlib-open-page', { detail: { path: '/downloads' } })));
    await page.waitForFunction(() => location.hash === '#/downloads');
    return 'PASS: keyboard, controller, dark 100 %, light 150 %, TV mode, one question for two closes';
  } catch (error) { throw new Error(`${step}: ${error}`);
  } finally {
    await page.evaluate(([keys, old]) => { delete window.pywebview; keys.forEach((key, i) => old[i] === null ? localStorage.removeItem(key) : localStorage.setItem(key, old[i])); }, [keys, old]);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
