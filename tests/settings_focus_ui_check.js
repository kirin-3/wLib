// SPDX-License-Identifier: GPL-3.0-or-later
// Run in an isolated Vite browser: playwright-cli run-code --filename tests/settings_focus_ui_check.js
// Settings: every group heading has a height, focus never lands under the sticky
// parts, and focus stays in the list after collection and folder changes.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url(), viewport = page.viewportSize();
  const keys = ['wlib-mock-platform', 'wlib-mock-settings', 'wlib-mock-games', 'wlib-interface-scale', 'wlib-ui-motion'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  let step = 'setup';
  const active = () => page.evaluate(() => {
    const el = document.activeElement;
    return el?.getAttribute('aria-label') || el?.id || el?.textContent?.trim() || el?.tagName;
  });
  const focused = async name => {
    await page.waitForFunction(name => {
      const el = document.activeElement;
      return (el?.getAttribute('aria-label') || el?.id || el?.textContent?.trim()) === name;
    }, name, { timeout: 3000 }).catch(async () => { throw new Error(`focus is on "${await active()}", not on "${name}"`); });
  };
  const open = async (scale = '100') => {
    await page.evaluate(scale => {
      delete window.pywebview;
      localStorage.setItem('wlib-mock-platform', 'linux');
      localStorage.setItem('wlib-ui-motion', 'off');
      localStorage.setItem('wlib-interface-scale', scale);
      localStorage.setItem('wlib-mock-games', '[]');
      localStorage.setItem('wlib-mock-settings', JSON.stringify({
        collections: ['One', 'Two', 'Three'], library_folder: '/games', library_folders: ['/games', '/more', '/old'],
        library_filter_presets: ['Alpha', 'Beta'].map(name => ({ name, filters: {} })),
      }));
    }, scale);
    await page.goto(new URL('/#/settings', url).toString()); await page.reload();
    await page.waitForFunction(() => document.querySelectorAll('#running-games [data-settings-group]').length === 10);
    await page.locator('#collections .settings-list-name', { hasText: /^Three$/ }).waitFor();
    await page.waitForTimeout(300);
  };
  try {
    for (const [width, height, scale] of [[1280, 800, '100'], [800, 600, '100'], [1280, 800, '150']]) {
      await page.setViewportSize({ width, height });
      await open(scale);
      step = `group headings at ${width}x${height}, ${scale}%`;
      const flat = await page.locator('[data-settings-group] > [data-settings-subheading]').evaluateAll(heads => heads
        .map(head => [head.parentElement.id, Math.round(head.getBoundingClientRect().height), head.querySelector('.settings-group-toggle') ? 36 : 20])
        .filter(([, height, least]) => height < least));
      check(!flat.length, `Headings without a height: ${JSON.stringify(flat)}`);

      step = `backward focus at ${width}x${height}, ${scale}%`;
      const hidden = await page.evaluate(async () => {
        const main = document.querySelector('main'), bar = document.querySelector('.settings-narrow-bar');
        const controls = [...document.querySelectorAll('.settings-sections :is(input, select, button, a[href], summary)')]
          .filter(el => !el.disabled && el.getClientRects().length && !el.closest('.settings-section-head'));
        const out = [];
        main.scrollTop = main.scrollHeight;
        for (const el of controls.reverse()) {
          el.focus();
          await new Promise(requestAnimationFrame);
          const head = el.closest('section[id]').firstElementChild.getBoundingClientRect();
          const edge = Math.max(head.bottom, bar.getClientRects().length ? bar.getBoundingClientRect().bottom : 0);
          const box = (el.matches('.sr-only') ? el.closest('label') || el : el).getBoundingClientRect();
          if (box.top < edge - 1 && box.height < main.clientHeight - edge) out.push(`${el.id || el.textContent.trim().slice(0, 20)} ${Math.round(box.top - edge)}`);
        }
        return { total: controls.length, out };
      });
      check(hidden.total > 60 && !hidden.out.length, `${hidden.out.length} of ${hidden.total} controls under the heading: ${hidden.out.slice(0, 4)}`);

      step = `sticky controls do not scroll the page at ${width}x${height}, ${scale}%`;
      // From no focus at all: a mouse click and the shortcut. Then from a control in the page.
      const search = page.locator('#settings-search-desktop, #settings-search-mobile').filter({ visible: true });
      const scrollTop = () => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(document.querySelector('main').scrollTop)))));
      const reset = async () => {
        await page.evaluate(() => { document.activeElement?.blur(); document.querySelector('main').scrollTop = 2000; });
        return scrollTop();
      };
      for (const [name, go] of [
        // Not locator.click(): that scrolls by itself first.
        ['click', async () => { const box = await search.boundingBox(); await page.mouse.click(box.x + 30, box.y + box.height / 2); }],
        ['Ctrl+F', () => page.keyboard.press('Control+f')],
        ['Tab to the sections', () => page.keyboard.press('Tab')],
      ]) {
        const before = name.startsWith('Tab') ? await scrollTop() : await reset(); // Tab goes on from the search field.
        await go();
        check(Math.abs(await scrollTop() - before) < 2, `${name} scrolled the page by ${await scrollTop() - before}`);
      }
      await search.focus();
      await search.press('Control+a');
      const top = await page.evaluate(() => document.querySelector('main').scrollTop);
      await page.keyboard.type(' ');
      await page.waitForTimeout(150);
      check(Math.abs(await page.evaluate(() => document.querySelector('main').scrollTop) - top) < 2, 'Typing in search scrolled the page');
    }
    step = 'the shared page scroller is clean on other pages';
    await page.evaluate(() => { location.hash = '#/'; });
    await page.waitForFunction(() => !document.querySelector('.settings-page') && !document.querySelector('main')?.style.scrollPaddingTop);

    step = 'a late change above the focused control';
    await page.setViewportSize({ width: 800, height: 600 });
    await open();
    const top = selector => page.locator(selector).evaluate(el => Math.round(el.getBoundingClientRect().top));
    const grow = async px => {
      await page.evaluate(px => { const el = document.querySelector('#library'); el.style.overflow = 'hidden'; el.style.height = `${el.offsetHeight + px}px`; }, px);
      await page.waitForTimeout(150);
    };
    await page.locator('#interface-scale').focus();
    await page.keyboard.press('Shift+Tab');
    const before = await top('#tv-mode');
    for (const px of [-56, 180]) {
      await grow(px);
      check(Math.abs(await top('#tv-mode') - before) <= 1, `${px} px above moved the focused control from ${before} to ${await top('#tv-mode')}`);
    }
    // A control that the user scrolled away from does not pull the page back.
    await page.evaluate(() => document.querySelector('main').scrollTo(0, 1000));
    await page.waitForTimeout(100);
    await grow(-60);
    check(await page.evaluate(() => document.querySelector('main').scrollTop) === 1000, 'A late change scrolled a page that the user had moved');

    await page.setViewportSize({ width: 1280, height: 800 });
    await open();
    step = 'focus stays on a control while its slow save turns it off';
    await page.locator('#sandbox .settings-group-toggle').click();
    await page.evaluate(() => {
      window.pywebview = { api: { save_settings: async payload => {
        await new Promise(resolve => setTimeout(resolve, 300));
        localStorage.setItem('wlib-mock-settings', JSON.stringify({ ...JSON.parse(localStorage.getItem('wlib-mock-settings')), ...payload }));
        return { success: true };
      } } };
    });
    for (const id of ['settings-local-only', 'sandbox-new-games', 'settings-enable-logging']) {
      const control = page.locator(`#${id}`);
      const was = await control.isChecked();
      await control.focus(); await page.keyboard.press('Space');
      await page.waitForFunction(id => document.getElementById(id).disabled, id);
      await page.waitForFunction(([id, was]) => { const el = document.getElementById(id); return !el.disabled && el.checked !== was; }, [id, was]);
      await page.waitForFunction(id => document.activeElement?.id === id, id, { timeout: 1000 }).catch(async () => { throw new Error(`${id}: focus is on "${await active()}"`); });
    }
    await page.evaluate(() => { delete window.pywebview; });

    step = 'focus after a button that goes away';
    await page.locator('#download-sources .settings-group-toggle').click();
    await page.getByTestId('download-order-toggle').click();
    await page.locator('#download-sources [data-move]:not(:disabled)').first().click();
    await page.getByTestId('download-order-apply').click();
    await page.waitForFunction(() => document.activeElement?.dataset.testid === 'download-order-toggle');
    await page.getByTestId('download-sources-reset').click();
    await page.waitForFunction(() => document.activeElement?.matches('#download-sources .settings-group-toggle'));

    for (const [kind, prefix, list] of [['manual', '', ['One', 'Two', 'Three']], ['smart', 'smart collection ', ['Alpha', 'Beta']]]) {
      const button = name => page.getByRole('button', { name, exact: true });
      const names = () => page.locator(`[data-collection-row="${kind}"] .settings-list-name`).allTextContents();
      step = `move ${kind}`;
      await button(`Move ${prefix}${list[0]} down`).click();
      await page.waitForFunction(([kind, first]) => document.querySelector(`[data-collection-row="${kind}"] .settings-list-name`)?.textContent === first, [kind, list[1]]);
      await focused(`Move ${prefix}${list[0]} ${list.length > 2 ? 'down' : 'up'}`);
      await page.keyboard.press('Enter');
      if (list.length > 2) {
        await page.waitForFunction(() => document.querySelectorAll('[data-collection-row="manual"] .settings-list-name')[2]?.textContent === 'One');
        await focused('Move One up'); // Down is off at the end of the list.
      } else await page.waitForFunction(first => document.querySelector('[data-collection-row="smart"] .settings-list-name')?.textContent === first, list[0]);
      step = `rename ${kind}`;
      const order = await names();
      await button(`Rename ${prefix}${order[0]}`).click();
      await focused(`Rename ${prefix}${order[0]}`);
      check(await page.evaluate(() => document.activeElement.tagName) === 'INPUT', 'Rename did not focus the field');
      await page.keyboard.press('Escape');
      await focused(`Rename ${prefix}${order[0]}`);
      check(await page.evaluate(() => document.activeElement.tagName) === 'BUTTON', 'Cancel did not go back to Rename');
      await page.keyboard.press('Enter');
      await page.waitForFunction(() => document.activeElement?.tagName === 'INPUT');
      await page.keyboard.type(`New ${kind}`); // The old name is selected.
      await page.keyboard.press('Enter');
      await focused(`Rename ${prefix}New ${kind}`);
      step = `remove ${kind}`;
      const count = (await names()).length;
      for (let left = count; left > 0; left--) {
        const now = await names();
        await button(`Remove ${prefix || 'collection '}${now[0]}`).click();
        await page.getByRole('alertdialog').or(page.getByRole('dialog')).getByRole('button', { name: 'Remove', exact: true }).click();
        await page.waitForFunction(([kind, left]) => document.querySelectorAll(`[data-collection-row="${kind}"]`).length === left, [kind, left - 1]);
        await focused(left > 1 ? `Remove ${prefix || 'collection '}${now[1]}` : 'New collection name');
      }
    }

    step = 'remove a library folder';
    const folders = () => page.evaluate(() => JSON.parse(localStorage.getItem('wlib-mock-settings')).library_folders);
    await page.getByRole('button', { name: 'Remove /more', exact: true }).click();
    await focused('Remove /old');
    await page.getByText('Removed /more from the library folders. Files stay on disk.').waitFor();
    check((await folders()).join() === '/games,/old', `Folder not removed: ${await folders()}`);
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.locator('#library').getByText('/more', { exact: true }).waitFor();
    check((await folders()).join() === '/games,/more,/old', `Undo gave ${await folders()}`);
    step = 'undo a folder after the page closed';
    await page.getByRole('button', { name: 'Remove /old', exact: true }).click();
    await page.getByText('Removed /old from the library folders.').waitFor();
    await page.evaluate(() => { location.hash = '#/'; });
    await page.locator('.settings-page').waitFor({ state: 'detached' });
    await page.evaluate(() => { location.hash = '#/settings'; });
    await page.locator('#library').getByText('/more', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Undo', exact: true }).last().click();
    await page.locator('#library').getByText('/old', { exact: true }).waitFor();
    check((await folders()).join() === '/games,/more,/old', `Undo on the new page gave ${await folders()}`);
    return 'PASS: group headings, focus under sticky parts, focus after collection changes, folder undo, focus kept in late layout changes, slow saves and resets';
  } catch (error) { throw new Error(`${step}: ${error}`);
  } finally {
    await page.evaluate(old => { delete window.pywebview; for (const [key, value] of old) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, old);
    if (viewport) await page.setViewportSize(viewport);
    await page.goto(url);
  }
}
