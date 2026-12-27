// SPDX-License-Identifier: GPL-3.0-or-later
// The extension's settings page, its widget switch and its icons in a real browser, on made-up pages.
// Run with playwright-cli run-code --filename tests/extension_page_marks_ui_check.js.
async mainPage => {
  const context = await mainPage.context().browser().newContext({viewport: {width: 1000, height: 1100}});
  const errors = [];
  const check = (condition, message) => { if (!condition) throw Error(message); };
  const same = (actual, expected, message) => {
    const [a, b] = [actual, expected].map(value => JSON.stringify(value));
    check(a === b, `${message}: expected ${b}, got ${a}`);
  };
  const OPTIONS = 'https://settings.test/options.html';
  const files = ['options.html', 'options.css', 'options.js', 'page-settings.js', 'logo.svg', 'halftone.svg', 'icon-48.png', 'overpass.woff2'];
  // One browser profile: all pages of one origin share the switches, as extension pages do.
  await context.addInitScript(() => {
    const listeners = [];
    const read = () => JSON.parse(localStorage.getItem('switches') || '{}');
    const send = (values, tell = true) => {
      const changes = Object.fromEntries(Object.entries(values).map(([key, newValue]) => [key, {newValue}]));
      localStorage.setItem('switches', JSON.stringify({...read(), ...values}));
      for (const listener of listeners) listener(changes, 'local');
      if (tell) new BroadcastChannel('switches').postMessage(values);
    };
    new BroadcastChannel('switches').onmessage = event => send(event.data, false);
    const wlib = window.wlib = {game: {exists: false}, marks: {}, tags: {colors: {}, hidden: [], hidden_f95_ids: {}}, sent: []};
    window.setSwitches = values => send({pageSettings: {...read().pageSettings, ...values}});
    window.chrome = {
      permissions: {contains: (_what, reply) => reply(false), onAdded: {addListener() {}}, onRemoved: {addListener() {}}},
      storage: {
        local: {get: (key, reply) => setTimeout(() => reply({[key]: read()[key]})), set: (values, done) => { send(values); done?.(); }},
        onChanged: {addListener: listener => listeners.push(listener), removeListener() {}},
      },
      runtime: {
        id: 'test', getURL: () => 'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"/>',
        sendMessage(message, reply) {
          wlib.sent.push(message);
          queueMicrotask(() => reply?.(message.action === 'pairingCode' ? {code: 'ABCD-1234'}
            : message.action === 'getPageMarks' ? {success: true, marks: wlib.marks, tags: wlib.tags}
              : {success: true, data: {playStatus: 'Playing', ...wlib.game}}));
        },
      },
    };
  });
  await context.route('https://settings.test/*', route => {
    const file = new URL(route.request().url()).pathname.slice(1);
    return files.includes(file) ? route.fulfill({path: `extension/${file}`}) : route.fulfill({status: 404, body: ''});
  });
  const newPage = async () => {
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(String(error)));
    return page;
  };

  async function settingsPage() {
    const page = await newPage();
    await page.goto(OPTIONS);
    const box = name => page.getByRole('checkbox', {name, exact: true});
    const names = ['wLib widget', 'Show icons', 'Wishlisted games', 'Games with a play status', 'Other library games', 'Hidden games',
      'Posts', 'Signatures', 'Forum lists and search', 'Latest Updates covers', 'My tag colors', 'Hidden tags in red'];
    for (const name of names) {
      await box(name).waitFor();
      await page.waitForFunction(input => !input.disabled, await box(name).elementHandle());
      check(await box(name).isChecked(), `"${name}" starts off`);
    }
    same(await page.locator('input[data-page-setting]').count(), names.length, 'number of switches');
    await page.getByRole('group', {name: 'Show icons for'}).waitFor();
    await page.getByRole('group', {name: 'Show icons in'}).waitFor();
    await page.getByText('ABCD-1234').waitFor();

    // Keyboard: Tab reaches the switches in order, Space changes them.
    await box('Show icons').focus();
    await page.keyboard.press('Tab');
    check(await box('Wishlisted games').evaluate(input => input === document.activeElement), 'Tab order');
    await page.keyboard.press('Space');
    check(!await box('Wishlisted games').isChecked(), 'Space did not turn the switch off');
    check(await box('Wishlisted games').evaluate(input => getComputedStyle(input).outlineStyle !== 'none'), 'no focus ring');

    // The main switch disables the choices and keeps them. The other sections stay usable.
    await box('Show icons').click();
    for (const name of names.slice(2, 10)) check(await box(name).isDisabled(), `"${name}" is usable without icons`);
    for (const name of ['wLib widget', 'My tag colors', 'Hidden tags in red']) check(await box(name).isEnabled(), `"${name}" is disabled`);
    check(!await box('Wishlisted games').isChecked() && await box('Posts').isChecked(), 'the choices were not kept');

    // Another open settings page follows, and a reload keeps everything.
    const other = await newPage();
    await other.goto(OPTIONS);
    await other.waitForFunction(() => document.querySelector('fieldset').disabled);
    await other.getByRole('checkbox', {name: 'Show icons', exact: true}).click();
    await page.waitForFunction(() => !document.querySelector('fieldset').disabled);
    await other.close();
    await page.reload();
    await page.waitForFunction(() => !document.querySelector('[data-page-setting="iconWishlisted"]').disabled);
    check(!await box('Wishlisted games').isChecked() && await box('Hidden games').isChecked(), 'a reload lost a choice');

    // Both color schemes: every text is readable, and nothing is cut off on a narrow screen.
    for (const colorScheme of ['light', 'dark']) {
      await page.emulateMedia({colorScheme});
      const poor = await page.evaluate(() => {
        const parse = color => { const c = document.createElement('canvas').getContext('2d'); c.fillStyle = color; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3); };
        const light = color => parse(color).map(v => v / 255).map(v => v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
          .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
        const groundOf = node => {
          while (getComputedStyle(node).backgroundColor === 'rgba(0, 0, 0, 0)') node = node.parentElement;
          return light(getComputedStyle(node).backgroundColor);
        };
        document.querySelector('fieldset').disabled = true;
        const bad = [...document.querySelectorAll('h1, h2, p, label, legend')].filter(node => {
          const text = light(getComputedStyle(node).color);
          const ground = groundOf(node);
          return (Math.max(text, ground) + .05) / (Math.min(text, ground) + .05) < 4.5;
        }).map(node => node.textContent.trim());
        document.querySelector('fieldset').disabled = false;
        return bad;
      });
      same(poor, [], `low contrast in ${colorScheme}`);
      await page.screenshot({path: `.playwright-cli/extension-settings-${colorScheme}.png`, fullPage: true});
    }
    await page.setViewportSize({width: 360, height: 700});
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the page scrolls sideways at 360 px');
    await page.close();
  }

  async function widgetSwitch() {
    const shared = ['store-links.js', 'page-settings.js', 'widget-placement.js', 'widget-recheck.js'];
    const sites = [
      ['https://f95zone.to/threads/widget.123/', [...shared, 'content.js']],
      ['https://lewdcorner.com/threads/widget.123/', [...shared, 'site-widget.js', 'page-marks.js', 'sites/lewdcorner.js']],
      ['https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html', [...shared, 'site-widget.js', 'sites/dlsite.js']],
    ];
    for (const [url, scripts] of sites) {
      const page = await newPage();
      await page.route(url, route => route.fulfill({contentType: 'text/html', body: '<!doctype html><h1 class="p-title-value">Widget [v1.0]</h1>'}));
      const mount = async () => {
        await page.addStyleTag({path: 'extension/content.css'});
        for (const file of scripts) await page.addScriptTag({path: `extension/${file}`});
      };
      const add = page.getByRole('button', {name: 'Add to wLib', exact: true});
      const switchTo = widget => page.evaluate(value => window.setSwitches({widget: value}), widget);
      await page.goto(url);
      await mount();
      await add.waitFor({timeout: 5000});
      await switchTo(false);
      await add.waitFor({state: 'detached', timeout: 5000});
      await switchTo(true);
      await add.waitFor({timeout: 5000});
      same(await page.locator('.wlib-add-container').count(), 1, `widgets on ${url}`);
      // Off before the page opens: it never shows, and comes back without a reload.
      await switchTo(false);
      await page.reload();
      await mount();
      await page.waitForTimeout(300);
      same(await page.locator('.wlib-add-container').count(), 0, `widgets while off on ${url}`);
      await switchTo(true);
      await add.waitFor({timeout: 5000});
      await page.close();
    }
  }

  async function iconsOnTheLine() {
    const page = await newPage();
    const url = 'https://f95zone.to/threads/open.1/';
    const link = (id, words) => `<a href="/threads/game.${id}/">${words}</a>`;
    // The text sizes of the two sites, measured on live pages.
    const sizes = {post: 'font:15px/22.5px sans-serif', signature: 'font:12px/18px sans-serif', tight: 'font:15px/1.3 sans-serif', row: 'font:14px/21px sans-serif'};
    await page.route(url, route => route.fulfill({contentType: 'text/html', body: `<!doctype html><style>svg { fill: currentcolor; } div path { fill: #fff; stroke: #fff; }</style><body style="width:600px">
      ${Object.entries(sizes).map(([name, style]) => `<div class="bbWrapper" id="${name}" style="${style}">Before ${link(2, 'One game')} between ${link(3, 'Another game')} after<br>next line ${link(4, 'A third')}</div>`).join('')}
      <div id="plain" class="bbWrapper" style="${sizes.post}">Before ${link(9, 'One game')}<br>next</div>`}));
    await page.goto(url);
    const measure = () => page.evaluate(() => [...document.querySelectorAll('.bbWrapper')].map(node => [node.id, node.getBoundingClientRect().height]));
    const before = await measure();
    await page.evaluate(() => {
      const library = status => ({game_id: 1, wishlisted: false, status, label: status});
      window.wlib.marks = {'f95:2': {library: library('Completed')}, 'f95:3': {library: library('On Hold'), hidden: [{kind: 'tag', label: 'netorare'}]}, 'f95:4': {library: library('')}, 'f95:9': {library: {...library(''), wishlisted: true}}};
    });
    await page.addStyleTag({path: 'extension/content.css'});
    for (const file of ['page-settings.js', 'page-marks.js']) await page.addScriptTag({path: `extension/${file}`});
    await page.locator('#row .wlib-mark').first().waitFor({timeout: 5000});
    same(await page.locator('.wlib-mark').count(), 17, 'icons');
    same(await measure(), before, 'heights of the text with icons');
    const off = await page.evaluate(() => [...document.querySelectorAll('.wlib-mark')].filter(mark => {
      let link = mark.nextElementSibling;
      while (link.matches('.wlib-mark')) link = link.nextElementSibling;
      const [icon, words] = [mark, link].map(node => node.getBoundingClientRect());
      return Math.abs((icon.top + icon.bottom) / 2 - (words.top + words.bottom) / 2) > 2 || icon.width < 12;
    }).length);
    same(off, 0, 'icons off the text line');
    // The sites fill svg and path elements; the icons stay outlines in their own color, only the bookmark is solid.
    const fills = () => page.evaluate(() => [...new Set([...document.querySelectorAll('.wlib-mark svg')].map(svg => `${/wlib-mark--([\w-]+)/.exec(svg.parentNode.className)[1]} ${(style => style.fill === 'none' && style.stroke === style.color)(getComputedStyle(svg.firstElementChild))}`))].sort());
    same(await fills(), ['completed true', 'hidden true', 'library true', 'on-hold true', 'wishlisted false'], 'outline icons');
    await page.close();
  }

  try {
    await settingsPage();
    await widgetSwitch();
    await iconsOnTheLine();
    same(errors, [], 'page errors');
    return 'PASS: settings page, widget switch on F95, LC and DLsite, and icons on the text line';
  } finally {
    await context.close();
  }
}
