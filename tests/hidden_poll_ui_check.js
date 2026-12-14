// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/hidden_poll_ui_check.js.
// On the Updates page with a running update check: while the window is hidden
// the status poll runs at most once per 30 s, and one poll runs right after
// the window becomes visible again (utils/polling.ts, design D7). The app's
// own update poll (App.vue) reads the same status; each poll is checked by its
// caller.
// Takes about 70 s.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url();
  const allCalls = () => page.evaluate(() => window.__wlibStatusCalls.slice());
  const statusCalls = async (source = 'UpdatesView') => (await allCalls()).filter(call => call.source === source).map(call => call.time);
  try {
    await page.evaluate(() => { delete window.pywebview; });
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
    await page.locator('#app').waitFor({ timeout: 15000 });
    // A controlled window state, and a check that never ends.
    await page.evaluate(async () => {
      window.__visible = true;
      window.__focused = true;
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (window.__visible ? 'visible' : 'hidden') });
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => !window.__visible });
      document.hasFocus = () => window.__focused;
      const loaded = performance.getEntriesByType('resource').map(entry => entry.name).find(name => new URL(name).pathname === '/src/services/api.ts');
      const { api } = await import(loaded || '/src/services/api.ts');
      window.__wlibStatusCalls = [];
      const invoke = api.invoke.bind(api);
      api.invoke = async (method, ...args) => {
        if (method !== 'get_update_status') return invoke(method, ...args);
        const stack = new Error().stack || '';
        const source = stack.includes('UpdatesView.vue') ? 'UpdatesView' : stack.includes('App.vue') ? 'App' : 'other';
        window.__wlibStatusCalls.push({ time: performance.now(), source });
        return { running: true, cancelling: false, outcome: 'running', error: '', total: 10, checked: 3, current: 'Game', results: [], delay_seconds: 2 };
      };
    });
    await page.goto(new URL('/#/updates', url).toString());
    await page.waitForFunction(() => window.__wlibStatusCalls.filter(call => call.source === 'UpdatesView').length >= 3, null, { timeout: 10000 });
    const active = await statusCalls();
    const activeGaps = active.slice(1).map((time, index) => time - active[index]);
    check(activeGaps.every(gap => gap < 4000), `active polls are not about 2 s apart: ${JSON.stringify(activeGaps)}`);

    // Hide the window. The wait that already started still ends after 2 s.
    await page.evaluate(() => {
      window.__visible = false;
      window.__focused = false;
      window.dispatchEvent(new Event('blur'));
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await page.waitForTimeout(3000);
    const hiddenFrom = await page.evaluate(() => performance.now());
    await page.waitForTimeout(61000);
    const hiddenTo = await page.evaluate(() => performance.now());
    const hiddenIn = async source => (await statusCalls(source)).filter(time => time > hiddenFrom && time <= hiddenTo);
    const hidden = await hiddenIn('UpdatesView');
    check(hidden.length >= 1 && hidden.length <= 2, `Updates page status calls in 61 s hidden: ${hidden.length}`);
    const hiddenGaps = hidden.slice(1).map((time, index) => time - hidden[index]);
    check(hiddenGaps.every(gap => gap >= 29500), `hidden polls closer than 30 s: ${JSON.stringify(hiddenGaps)}`);
    const appHidden = await hiddenIn('App');
    check(appHidden.length <= 2, `App status calls in 61 s hidden: ${appHidden.length}`);
    check((await hiddenIn('other')).length === 0, 'status calls from an unknown caller');

    // Show it again: one poll at once.
    const before = (await statusCalls()).length;
    const shownAt = await page.evaluate(() => {
      window.__visible = true;
      window.__focused = true;
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('focus'));
      return performance.now();
    });
    await page.waitForTimeout(700);
    const shown = (await statusCalls()).slice(before);
    check(shown.length === 1, `status calls right after visible: ${shown.length}`);
    check(shown[0] - shownAt < 500, `the poll after visible waited ${Math.round(shown[0] - shownAt)} ms`);
    return `PASS: active gaps ${activeGaps.map(Math.round).join('/')} ms; ${hidden.length} calls in 61 s hidden (App poll: ${appHidden.length}) (gaps ${hiddenGaps.map(Math.round).join('/') || 'none'} ms); 1 call ${Math.round(shown[0] - shownAt)} ms after visible`;
  } finally {
    await page.goto(new URL('/#/', url).toString());
    await page.reload();
  }
}
