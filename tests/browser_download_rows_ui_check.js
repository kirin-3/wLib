// SPDX-License-Identifier: GPL-3.0-or-later
async page => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const originalUrl = page.url();
  const keys = ['wlib-mock-games', 'wlib-theme', 'wlib-ui-motion', 'wlib-mock-platform', 'wlib-mock-browser-download-rows', 'wlib-mock-download-demo'];
  const original = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const row = (section, title) => page.getByTestId(`section-${section}`).getByTestId('download-row').filter({ hasText: title });
  const button = (scope, name) => scope.getByRole('button', { name, exact: true });
  const checkActions = async (scope, names) => {
    for (const name of names) check(await button(scope, name).isEnabled(), `Missing action: ${name}`);
  };
  // F95Zone gives no version for the mock build, and now the picker knows the tracked version, so wLib asks before it adds the row.
  const acceptUnknownVersion = () => button(page.getByRole('dialog', { name: 'Download from F95Zone?' }), 'Download this build').click();
  const coverRoute = '**/__rows/*.svg';
  await page.route(coverRoute, handler => handler.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#36a"/></svg>' }));
  const rowFacts = () => {
    const probe = document.createElement('i');
    document.body.append(probe);
    const color = name => { probe.style.color = `var(${name})`; return getComputedStyle(probe).color; };
    const colors = { danger: color('--danger-text'), dangerEdge: color('--danger-border') };
    probe.remove();
    return {
      colors,
      sections: [...document.querySelectorAll('[data-testid^="section-"]')].map(section => ({
        id: section.dataset.testid.slice(8), edge: getComputedStyle(section.querySelector('ul')).borderTopColor,
        rows: [...section.querySelectorAll('ul > li')].map(row => {
          const style = getComputedStyle(row), cover = row.querySelector('[data-testid=row-cover]'), box = cover.getBoundingClientRect();
          const state = row.querySelector('[data-testid=download-state]');
          return {
            text: row.innerText.replace(/\s+/g, ' '), fill: style.backgroundColor, sides: `${style.borderLeftWidth}${style.borderBottomWidth}`, line: style.borderTopColor,
            width: Math.round(box.width), height: Math.round(box.height), image: !!cover.querySelector('img'),
            initials: cover.querySelector('.cover-placeholder-initials')?.textContent ?? '', swatch: cover.querySelector('.cover-placeholder')?.dataset.tagColor ?? '',
            state: state && getComputedStyle(state).color, icon: !!state?.querySelector('svg'),
          };
        }),
      })),
    };
  };
  const clear = 'rgba(0, 0, 0, 0)';
  try {
    // Every kind of download has the same wide cover or its initials, in flat rows inside one card per section.
    for (const theme of ['light', 'dark']) {
      await page.evaluate(theme => {
        for (const [key, value] of Object.entries({ 'wlib-theme': theme, 'wlib-ui-motion': 'off', 'wlib-mock-platform': 'linux', 'wlib-mock-browser-download-rows': '1', 'wlib-mock-download-demo': '1' })) localStorage.setItem(key, value);
        localStorage.setItem('wlib-mock-games', JSON.stringify(Array.from({ length: 10 }, (_, index) => ({
          id: 71 + index, title: `Row ${String.fromCharCode(65 + index)}`, exe_path: '/g', version: '1', latest_version: '1',
          cover_image_path: index === 2 ? '' : '/__rows/cover.svg', f95_url: `https://f95zone.to/threads/${71 + index}/`,
        }))));
      }, theme);
      await page.goto(new URL('/#/downloads', originalUrl).toString());
      await page.reload();
      await page.getByTestId('section-seeding').waitFor();
      // Row B leaves the library while its downloads stay.
      await page.evaluate(() => {
        localStorage.setItem('wlib-mock-games', JSON.stringify(JSON.parse(localStorage.getItem('wlib-mock-games')).filter(game => game.id !== 72)));
        window.dispatchEvent(new CustomEvent('wlib-refresh-library'));
      });
      await page.waitForFunction(() => [...document.querySelectorAll('[data-testid=download-row]')].filter(row => row.innerText.includes('Row B')).every(row => !row.querySelector('img')));
      const { colors, sections } = await page.evaluate(rowFacts);
      const all = sections.flatMap(section => section.rows);
      check(sections.map(section => section.id).join() === 'needs,downloading,upnext,paused,browser,ready,seeding', `${theme}: sections ${sections.map(section => section.id)}`);
      check(all.every(item => item.width === 112 && item.height === 63), `${theme}: one cover size (${all.map(item => `${item.width}x${item.height}`)})`);
      for (const item of all) {
        const missing = /Row [BC]/.exec(item.text)?.[0];
        check(item.image === !missing && (item.initials !== '') === !!missing, `${theme}: cover or initials in "${item.text.slice(0, 40)}"`);
        check(item.fill === clear && item.sides === '0px0px', `${theme}: row has no box (${item.fill})`);
      }
      const swatches = title => new Set(all.filter(item => item.text.includes(title)).map(item => item.swatch));
      check(swatches('Row B').size === 1 && swatches('Row C').size === 1, `${theme}: a title keeps its colors`);
      for (const section of sections) {
        check(section.rows.every((item, index) => (item.line === clear) === (index === 0)), `${theme}: lines in ${section.id}`);
        check((section.edge === colors.dangerEdge) === (section.id === 'needs'), `${theme}: card edge of ${section.id}`);
      }
      check(sections[0].rows.length >= 2 && sections[0].rows.every(item => item.icon && item.state === colors.danger), `${theme}: rows that need the user have the icon and the danger text`);

      // Dragging in "Up next": the mark lies on the line where the row will land.
      const mark = (from, over) => page.evaluate(({ from, over }) => {
        const rows = [...document.querySelectorAll('[data-testid=section-upnext] [data-testid=download-row]')];
        const transfer = new DataTransfer();
        rows[from].dispatchEvent(new DragEvent('dragstart', { bubbles: true, dataTransfer: transfer }));
        rows[over].dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, dataTransfer: transfer }));
        return new Promise(resolve => requestAnimationFrame(() => {
          const marks = rows.flatMap((item, index) => ['::before', '::after'].filter(part => getComputedStyle(item, part).height === '3px').map(part => `${index}${part}`));
          rows[from].dispatchEvent(new DragEvent('dragend', { bubbles: true, dataTransfer: transfer }));
          resolve(marks.join());
        }));
      }, { from, over });
      check(await mark(1, 0) === '0::before', `${theme}: dragging up marks the line above`);
      check(await mark(0, 1) === '1::after', `${theme}: dragging down marks the line below`);
      check(await mark(0, 0) === '', `${theme}: no mark on the row itself`);
      await page.evaluate(() => localStorage.removeItem('wlib-mock-download-demo'));
    }

    for (const theme of ['light', 'dark']) {
      await page.evaluate(theme => {
        localStorage.setItem('wlib-theme', theme);
        localStorage.setItem('wlib-ui-motion', 'off');
        localStorage.setItem('wlib-mock-platform', 'linux');
        localStorage.setItem('wlib-mock-browser-download-rows', '1');
        const games = ['Waiting fixture', 'The Fall of Grace', 'Expired fixture', 'Ready fixture', 'Picker fixture'];
        localStorage.setItem('wlib-mock-games', JSON.stringify(games.map((title, index) => ({
          id: 71 + index, title, exe_path: '', version: '', latest_version: '', f95_url: `https://f95zone.to/threads/${71 + index}/`,
        }))));
      }, theme);
      await page.goto(new URL('/#/downloads', originalUrl).toString());
      await page.reload();
      const waiting = row('browser', 'Waiting fixture');
      const asking = row('needs', 'The Fall of Grace');
      const expired = row('needs', 'Expired fixture');
      const ready = row('ready', 'Ready fixture');
      await waiting.getByText('Waiting for your browser download', { exact: true }).waitFor();
      await waiting.getByText('Gofile in your browser', { exact: true }).waitFor();
      await asking.getByText('Is TFoG-0.5.zip the download for The Fall of Grace?', { exact: true }).waitFor();
      await expired.getByText('No file found', { exact: true }).waitFor();
      const fileActions = ['Open in browser again', 'Choose file…', 'Choose another', 'Remove'];
      await checkActions(waiting, fileActions);
      await checkActions(expired, fileActions);
      await checkActions(asking, ['Use this file', 'Not this one', ...fileActions]);
      await checkActions(ready, ['Install game', 'Remove']);
      check(await page.getByText('Nothing is downloading.', { exact: true }).isVisible(), `${theme}: no transfers`);
      check(await page.getByTestId('download-forecast').count() === 0, `${theme}: no disk forecast for browser rows`);

      await button(waiting, 'Choose another').click();
      let picker = page.getByRole('dialog', { name: 'Download game', exact: true });
      await picker.getByRole('radio', { name: /^Gofile/ }).waitFor();
      await button(picker, 'Close').first().click();
      await button(expired, 'Open in browser again').click();
      await row('browser', 'Expired fixture').waitFor();
      await button(asking, 'Not this one').click();
      await row('browser', 'The Fall of Grace').waitFor();
      await button(waiting, 'Choose file…').click();
      await row('ready', 'Waiting fixture').waitFor();
      await button(ready, 'Install game').click();
      const install = page.getByRole('dialog').filter({ has: page.getByLabel('Archive or game file') });
      await install.getByLabel('Delete archive after install').waitFor();
      check((await install.getByLabel('Archive or game file').inputValue()).endsWith('/Ready-3.0.zip'), `${theme}: install opens the archive`);
      check(await install.getByLabel('Version', { exact: true }).inputValue() === '3.0', `${theme}: install uses the row version`);
      check(await install.getByLabel('Archive password (optional)').inputValue() === 'fixture-password', `${theme}: install uses the row password`);
      check(!(await install.getByLabel('Delete archive after install').isChecked()), `${theme}: delete archive is off`);
      await button(install, 'Close').first().click();
      await button(ready, 'Remove').click();
      await ready.waitFor({ state: 'detached' });

      await page.getByRole('link', { name: /^Library/ }).click();
      await page.getByText('Picker fixture', { exact: true }).first().click();
      await page.getByRole('button', { name: 'Download game', exact: true }).first().click();
      picker = page.getByRole('dialog', { name: 'Download game', exact: true });
      await picker.getByRole('radio', { name: /^Gofile/ }).click();
      await button(picker, 'Open in browser').click();
      await picker.waitFor({ state: 'detached' });
      await page.getByText(/wLib will look for the archive for Picker fixture/).waitFor();
      await button(page, 'Open Downloads').click();
      await row('browser', 'Picker fixture').waitFor();

      // "Choose another" on a waiting row, then another browser mirror: the new row replaces it.
      await button(row('browser', 'Picker fixture'), 'Choose another').click();
      picker = page.getByRole('dialog', { name: 'Download game', exact: true });
      await picker.getByRole('radio', { name: /^Gofile/ }).click();
      await button(picker, 'Open in browser').click();
      await acceptUnknownVersion();
      await picker.waitFor({ state: 'detached' });
      await row('browser', 'Picker fixture').waitFor();
      check(await page.getByTestId('download-row').filter({ hasText: 'Picker fixture' }).count() === 1, `${theme}: Choose another replaces the browser row`);
    }
    return 'Browser download sections, actions, and picker close passed in light and dark themes.';
  } finally {
    await page.unroute(coverRoute);
    await page.evaluate(items => {
      for (const [key, value] of items) {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
      }
    }, original);
    await page.goto(originalUrl);
  }
}
