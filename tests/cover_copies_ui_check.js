// SPDX-License-Identifier: GPL-3.0-or-later
// Small copies of large static covers in the library (smoother-library-scrolling):
// normal cards and the list show the copy and never load the original, also on
// hover; wide cards and screens with a scale of 200 % show the original; a card
// shows its copy again when it gets narrow or its game window was open; a copy
// that arrives replaces the original without a blank moment; a broken copy
// shows the original.
// Run against the Vite mock app:
//   playwright-cli run-code --filename tests/cover_copies_ui_check.js
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const url = page.url();
  const ORIGIN = 'http://covers.invalid';
  const keys = ['wlib-mock-games', 'wlib-mock-settings', 'wlib-library-view-state', 'wlib-cover-animation', 'wlib-theme'];
  const old = await page.evaluate(ks => ks.map(k => localStorage.getItem(k)), keys);
  const oldViewport = page.viewportSize();
  const session = await page.context().newCDPSession(page);

  const pictures = await page.evaluate(async () => {
    const draw = async (width, height, type) => {
      const canvas = new OffscreenCanvas(width, height);
      const context = canvas.getContext('2d');
      context.fillStyle = 'rgb(255, 0, 255)';
      context.fillRect(0, 0, width, height);
      const bytes = new Uint8Array(await (await canvas.convertToBlob({ type })).arrayBuffer());
      return btoa(String.fromCharCode(...bytes));
    };
    return { original: await draw(1920, 1080, 'image/jpeg'), copy: await draw(640, 360, 'image/webp') };
  });
  const bodies = { original: Buffer.from(pictures.original, 'base64'), copy: Buffer.from(pictures.copy, 'base64') };
  let asked = [];
  await page.route(`${ORIGIN}/**`, async route => {
    const [, kind, id] = /invalid\/(\w+)\/(\d+)/.exec(route.request().url()) ?? [];
    asked.push(`${kind}/${id}`);
    if (!bodies[kind]) return route.fulfill({ status: 404, body: '' });
    return route.fulfill({ status: 200, contentType: kind === 'copy' ? 'image/webp' : 'image/jpeg', headers: { 'Access-Control-Allow-Origin': '*' }, body: bodies[kind] });
  });
  const originals = () => asked.filter(name => name.startsWith('original/'));

  const games = (copy = 'copy') => Array.from({ length: 300 }, (_, i) => ({
    id: i + 1, title: `Game ${String(i).padStart(3, '0')}`, exe_path: `/g/${i}/Game.exe`, version: '1.0', latest_version: '1.0', engine: 'Unity', play_status: 'Playing',
    cover_image_path: `${ORIGIN}/original/${i + 1}`, ...(copy ? { cover_card_still_url: `${ORIGIN}/${copy}/${i + 1}` } : {}),
  }));
  const start = async ({ layout = 'grid', size = 2, copy = 'copy', animate = 'hover', theme = 'dark' } = {}) => {
    await page.evaluate(([list, view, animate, theme]) => {
      localStorage.setItem('wlib-mock-settings', JSON.stringify({ collections: [] }));
      localStorage.setItem('wlib-mock-games', JSON.stringify(list));
      localStorage.setItem('wlib-library-view-state', JSON.stringify(view));
      localStorage.setItem('wlib-cover-animation', animate);
      localStorage.setItem('wlib-theme', theme);
    }, [games(copy), { layoutMode: layout, sortBy: 'title', sortDir: 'asc', cardSize: size, filterCollection: 'All', isFiltersCollapsed: true }, animate, theme]);
    await page.goto(new URL('/#/', url).toString());
    asked = [];
    await page.reload();
    await page.waitForFunction(() => {
      const images = [...document.querySelectorAll('[data-game-id] img')].filter(img => img.getBoundingClientRect().top < innerHeight);
      return images.length > 0 && images.every(img => img.complete && img.naturalWidth > 0);
    });
  };
  const size = async (width, height = 1000, scale = 1) => {
    await page.setViewportSize({ width, height });
    await session.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile: false });
  };
  // The first card: its width and whether all shown covers are copies or originals.
  const shown = () => page.evaluate(() => {
    const items = [...document.querySelectorAll('[data-game-id]')];
    const images = items.flatMap(item => [...item.querySelectorAll('img')]);
    return {
      width: Math.round(items[0].getBoundingClientRect().width),
      kinds: [...new Set(images.map(img => new URL(img.src).pathname.split('/')[1]))].join(),
      layers: document.querySelectorAll('.cover-anim').length,
    };
  });
  const waitFor = (kind, message) => page.waitForFunction(kind => {
    // Covers below the screen load later.
    const images = [...document.querySelectorAll('[data-game-id] img')].filter(img => img.getBoundingClientRect().top < innerHeight);
    return images.length > 0 && images.every(img => img.src.includes(`/${kind}/`) && img.complete && img.naturalWidth > 0);
  }, kind, { timeout: 5000 }).catch(() => { throw Error(message); });

  try {
    await size(1600);
    for (const theme of ['dark', 'light']) {
      for (const layout of ['grid', 'compact', 'banner', 'list']) {
        for (const animate of ['hover', 'always', 'never']) {
          if (animate !== 'hover' && layout !== 'grid') continue;
          await start({ layout, animate, theme });
          const state = await shown();
          check(state.kinds === 'copy' && state.layers === 0, `${theme} ${layout} ${animate}: ${JSON.stringify(state)}`);
          await page.locator('[data-game-id="2"]').hover();
          await page.locator('[data-game-id="3"]').focus();
          await page.waitForTimeout(300);
          check(originals().length === 0, `${theme} ${layout} ${animate}: an original was loaded: ${originals()}`);
        }
      }
    }

    // The game window shows the original; its card keeps the copy, also after it was scrolled away.
    await start();
    const card = await shown();
    check(card.width > 200 && card.width < 320, `card of ${card.width} px`);
    await page.locator('[data-game-id="1"]').getByText('Game 000').first().click();
    await page.getByRole('dialog').first().waitFor();
    for (let i = 0; i < 50 && !originals().includes('original/1'); i++) await page.waitForTimeout(50);
    check(originals().includes('original/1'), 'the game window did not load the original');
    await page.keyboard.press('Escape');
    await page.getByRole('dialog').first().waitFor({ state: 'detached', timeout: 8000 });
    await waitFor('copy', 'the card lost its copy');
    const scrollTo = top => page.evaluate(top => {
      let box = document.querySelector('.library-cards').parentElement;
      while (!/(auto|scroll)/.test(getComputedStyle(box).overflowY)) box = box.parentElement;
      box.scrollTop = top;
    }, top);
    await page.evaluate(() => document.activeElement?.blur());
    await scrollTo(100000);
    await page.locator('[data-game-id="1"]').waitFor({ state: 'detached', timeout: 8000 });
    await scrollTo(0);
    await page.locator('[data-game-id="1"]').waitFor();
    await waitFor('copy', 'the card came back with its original');

    // Wide banner cards show originals, and copies again when they get narrow.
    await size(1000);
    await start({ layout: 'banner', size: 4 });
    for (let width = 1000; (await shown()).width < 900; width += 20) { await size(width); await page.waitForTimeout(60); }
    const wide = await shown();
    check(wide.width >= 900 && wide.width < 960, `banner card of ${wide.width} px`);
    await waitFor('original', `a card of ${wide.width} px shows the copy`);
    await size(1600);
    await waitFor('copy', 'a card that got narrow keeps the original');

    // A screen with a scale of 200 %: 500 px are 1000 screen pixels.
    await start({ layout: 'banner', size: 3 });
    check((await shown()).width > 450 && (await shown()).width < 700, `card of ${(await shown()).width} px`);
    await waitFor('copy', 'scale 1');
    await size(1600, 1000, 2);
    await start({ layout: 'banner', size: 3 });
    await waitFor('original', 'scale 2: the card shows the copy');
    await size(1600);

    // Copies arrive while the originals show: no picture may miss a cover.
    await start({ copy: '' });
    await waitFor('original', 'no copies yet');
    await page.waitForTimeout(500);
    const frames = [];
    session.on('Page.screencastFrame', ({ data, sessionId }) => { frames.push(data); session.send('Page.screencastFrameAck', { sessionId }).catch(() => {}); });
    await session.send('Page.startScreencast', { format: 'jpeg', quality: 50, maxWidth: 400, maxHeight: 250, everyNthFrame: 1 });
    await page.waitForTimeout(200);
    await page.evaluate(list => {
      localStorage.setItem('wlib-mock-games', JSON.stringify(list));
      window.dispatchEvent(new Event('wlib-refresh-library'));
    }, games());
    await waitFor('copy', 'the arrived copies do not show');
    await page.waitForTimeout(600);
    await session.send('Page.stopScreencast');
    const shares = await page.evaluate(async list => Promise.all(list.map(async data => {
      const picture = await createImageBitmap(await (await fetch(`data:image/jpeg;base64,${data}`)).blob());
      const context = new OffscreenCanvas(picture.width, picture.height).getContext('2d');
      context.drawImage(picture, 0, 0);
      const pixels = context.getImageData(0, 0, picture.width, picture.height).data;
      let count = 0;
      for (let at = 0; at < pixels.length; at += 4) if (pixels[at] > 150 && pixels[at + 2] > 150 && pixels[at + 1] < 120) count++;
      return count / (pixels.length / 4);
    })), frames);
    check(shares[0] > 0.1, `no covers on the first picture (${shares[0]})`);
    check(Math.min(...shares) > shares[0] * 0.97, `covers were missing while copies arrived: ${shares.map(s => s.toFixed(2))}`);

    // Broken copies: the originals show.
    await start({ copy: 'broken' });
    await waitFor('original', 'a broken copy hides the original');
    return `ok: ${frames.length} pictures while copies arrived`;
  } finally {
    await page.unroute(`${ORIGIN}/**`).catch(() => {});
    await session.send('Emulation.clearDeviceMetricsOverride').catch(() => {});
    await session.detach().catch(() => {});
    if (oldViewport) await page.setViewportSize(oldViewport).catch(() => {});
    await page.evaluate(([ks, values]) => ks.forEach((k, i) => values[i] === null ? localStorage.removeItem(k) : localStorage.setItem(k, values[i])), [keys, old]).catch(() => {});
  }
}
