// SPDX-License-Identifier: GPL-3.0-or-later
async page => {
  const url=page.url(), viewport=page.viewportSize();
  const keys = ['wlib-mock-platform','wlib-mock-settings','wlib-interface-scale','wlib-tv-mode','wlib-accent'];
  const old = await page.evaluate(keys => keys.map(key => localStorage.getItem(key)), keys);
  try {
    await page.setViewportSize({width:1440,height:800});
    await page.evaluate(() => { localStorage.setItem('wlib-mock-platform','linux'); localStorage.setItem('wlib-mock-settings',JSON.stringify({})); delete window.pywebview; });
    await page.goto(new URL('/#/settings',url).toString()); await page.reload();
    const runnerToggle = page.locator('#wine-proton .settings-group-toggle');
    await runnerToggle.waitFor();
    const dispatch = async action => page.evaluate(async action => {
      const url = '/src/utils/controllerActions.ts'; // by URL: the resource timing buffer can be full in Vite dev
      (await import(url)).dispatchController(action, () => {});
    },action);
    await page.locator('#library input[type="checkbox"]').first().focus();
    await dispatch({type:'move',direction:'left'});
    if (!await page.evaluate(() => !!document.activeElement?.closest('nav[aria-label="Settings sections"]'))) throw Error('Left did not enter section list');
    await page.getByRole('button',{name:'Appearance',exact:true}).focus();
    await dispatch({type:'activate'});
    if (!await page.evaluate(() => !!document.activeElement?.closest('#appearance'))) throw Error('A did not focus section control');
    await dispatch({type:'search'});
    if (!await page.locator('#settings-search-desktop').evaluate(el => document.activeElement === el)) throw Error('Y did not focus search');
    await page.getByRole('button',{name:'Appearance',exact:true}).focus();
    await dispatch({type:'activate'}); await dispatch({type:'nextTab'});
    if (!await page.evaluate(() => !!document.activeElement?.closest('#steam'))) throw Error('RB did not focus next section');
    const proton = page.locator('#settings-proton-path');
    await runnerToggle.focus();
    await dispatch({type:'activate'});
    // The runner select opens the controller list; "Custom path…" there opens the path field and focuses it.
    const runner = page.locator('#settings-proton-runner');
    await runner.waitFor();
    await page.waitForFunction(() => [...document.querySelectorAll('#settings-proton-runner option')].some(option => option.text.includes('(Lutris)')));
    await runner.focus();
    await dispatch({type:'activate'});
    await page.locator('[data-controller-select]').getByText('UMU-Proton',{exact:true}).click();
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}').proton_path === 'UMU-Proton');
    await runner.focus();
    await dispatch({type:'activate'});
    await page.locator('[data-controller-select]').getByText('Custom path…',{exact:true}).click();
    await proton.waitFor();
    await page.waitForFunction(() => document.activeElement?.id === 'settings-proton-path');
    await proton.fill('/keyboard-save');
    await page.keyboard.press('ArrowDown');
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('wlib-mock-settings') || '{}').proton_path === '/keyboard-save');
    // Wait for the sidebar's width transition too: a measurement between two of its frames sees a layout that is
    // never painted, before the page has moved the jump target back into place.
    const settle = () => page.evaluate(async () => {
      const frames = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      await frames();
      await Promise.allSettled(document.getAnimations().filter(item => item instanceof CSSTransition).map(item => item.finished));
      await frames();
    });
    const checkJump = async (id, scale) => {
      await settle();
      const state = await page.evaluate(id => {
        const section = document.getElementById(id), active = document.activeElement;
        const control = (active.closest('label') || active).getBoundingClientRect();
        const head = section.firstElementChild.getBoundingClientRect();
        const main = document.querySelector('main').getBoundingClientRect();
        const bar = document.querySelector('.settings-narrow-bar').getBoundingClientRect();
        return {
          gap: head.top - (bar.height ? bar.bottom : main.top),
          visible: section.contains(active) && control.top >= head.bottom - 1 && control.bottom <= main.bottom,
          current: document.querySelector('[data-settings-nav] [aria-current]')?.dataset.sectionId,
          scale: Number(document.documentElement.style.getPropertyValue('--ui-scale')) * 100,
        };
      }, id);
      if (Math.abs(state.gap) > 2 || !state.visible || state.current !== id || state.scale !== scale)
        throw Error(`Bad ${id} jump at ${scale}%: ${JSON.stringify(state)}`);
    };
    await page.setViewportSize({width:1280,height:800});
    const appearance = page.locator('[data-section-id="appearance"]');
    for (const scale of [80, 100, 120, 150, 'tv']) {
      await page.locator('#interface-scale').selectOption(scale === 'tv' ? '100' : String(scale));
      await page.locator('#tv-mode').selectOption(scale === 'tv' ? 'on' : 'off');
      await settle();
      await appearance.press('Enter');
      await checkJump('appearance', scale === 'tv' ? 150 : scale);
      await dispatch({type:'prevTab'});
      await checkJump('sources', scale === 'tv' ? 150 : scale);
      await appearance.focus();
      await dispatch({type:'activate'});
      await checkJump('appearance', scale === 'tv' ? 150 : scale);
    }
    const radios = page.locator('#appearance [role="radio"]');
    await radios.first().press('ArrowLeft');
    if (!await radios.last().evaluate(el => el === document.activeElement && el.ariaChecked === 'true')) throw Error('Accent did not wrap');
    await page.keyboard.press('ArrowDown');
    if (await page.locator('#appearance [role="radio"][tabindex="0"]').count() !== 1 ||
        !await radios.first().evaluate(el => el === document.activeElement && el.ariaChecked === 'true')) throw Error('Accent tab stop did not follow selection');
    await page.keyboard.press('Tab');
    if (!await page.locator('.accent-color-input').evaluate(el => el === document.activeElement && !el.closest('[role="radiogroup"]'))) throw Error('Tab did not reach Custom separately');
    await page.keyboard.press('Shift+Tab');
    await dispatch({type:'move',direction:'right'});
    await dispatch({type:'activate'});
    if (!await radios.nth(1).evaluate(el => el === document.activeElement && el.ariaChecked === 'true')) throw Error('Controller could not choose the next accent');

    await page.setViewportSize({width:960,height:720});
    await settle();
    const picker = page.locator('#settings-section-select');
    await picker.press('End');
    await page.keyboard.press('ArrowUp');
    if (await picker.inputValue() !== 'steam' || !await picker.evaluate(el => el === document.activeElement)) throw Error('Section arrows left the menu');
    await page.keyboard.press('End');
    await page.keyboard.press('Tab');
    await checkJump('advanced', 150);
    if (!await page.locator('#settings-close-behavior').evaluate(el => el === document.activeElement)) throw Error('Tab missed the first usable control');
    return 'PASS: section jumps at all tested scales, TV, narrow picker, accents, controller and keyboard saves';
  } finally {
    await page.evaluate(({keys,old}) => { delete window.pywebview; for (const [i,k] of keys.entries()) old[i] === null ? localStorage.removeItem(k) : localStorage.setItem(k,old[i]); },{keys,old});
    if(viewport) await page.setViewportSize(viewport); await page.goto(url);
  }
}
