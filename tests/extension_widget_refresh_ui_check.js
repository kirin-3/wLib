// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/extension_widget_refresh_ui_check.js.
async mainPage => {
  // The fake clock covers a whole browser context and cannot be removed. In a context of its own it does not
  // reach the checks that run after this one.
  const context = await mainPage.context().browser().newContext();
  const page = await context.newPage();
  const threadUrl = 'https://f95zone.to/threads/widget-refresh-test.123/';
  const storeUrl = 'https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html';
  const routeFixture = route => route.fulfill({
    contentType: 'text/html',
    body: '<!doctype html><h1 class="p-title-value">Widget refresh test [v1.0]</h1>',
  });
  const button = name => page.getByRole('button', {name, exact: true});
  const status = page.locator('.wlib-status');
  const libraryStatus = page.locator('.wlib-library-status-line');
  const waitForText = (locator, text) => locator.getByText(text, {exact: true}).waitFor({timeout: 5000});
  async function mount(url, script) {
    await page.goto(url);
    await page.evaluate(() => {
      const state = window.widgetTest = {
        checks: 0, exists: false, wishlisted: false, duplicate: false, offline: false, addFails: false,
      };
      window.chrome = {runtime: {
        id: 'widget-test',
        getURL: () => 'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg"/>',
        sendMessage({action}, respond) {
          queueMicrotask(() => {
            if (action === 'checkGameInWLib') {
              state.checks++;
              respond(state.offline ? {success: false, error: 'Open wLib and try again.'} : {
                success: true,
                data: {exists: state.exists, wishlisted: state.wishlisted, playStatus: 'Playing'},
              });
            } else if (action === 'wishlistGameInWLib') {
              state.exists = true;
              state.wishlisted = !state.duplicate;
              respond(state.duplicate ? {success: false, error_code: 'duplicate_url'} : {success: true});
            } else if (action === 'addGameToWLib' && state.addFails) {
              respond({success: false, error: 'Could not open Add Game.'});
            } else {
              respond({success: true});
            }
          });
        },
      }};
    });
    await page.addStyleTag({path: 'extension/content.css'});
    for (const file of ['widget-placement.js', 'widget-recheck.js', script]) {
      await page.addScriptTag({path: `extension/${file}`});
    }
    if (script === 'site-widget.js') {
      await page.evaluate(() => window.WLibSiteWidget.show({source: 'dlsite', id: 'RJ01234567'}));
    }
  }
  const focus = () => page.evaluate(() => window.dispatchEvent(new Event('focus')));
  const configure = fields => page.evaluate(fields => Object.assign(window.widgetTest, fields), fields);
  async function checkCount(expected) {
    const actual = await page.evaluate(() => window.widgetTest.checks);
    if (actual !== expected) throw Error(`Expected ${expected} library checks, got ${actual}`);
  }
  async function expectActions() {
    for (const name of ['Add to wLib', 'Wishlist']) {
      await button(name).waitFor({timeout: 5000});
      if (!(await button(name).isEnabled())) throw Error(`${name} should be enabled`);
    }
  }

  try {
    await page.route(threadUrl, routeFixture);
    await page.route(storeUrl, routeFixture);
    await page.clock.install();
    for (const duplicate of [false, true]) {
      await mount(threadUrl, 'content.js');
      await configure({duplicate});
      await button('Wishlist').click();
      await button('Open in wLib').waitFor({timeout: 5000});
      await waitForText(status, duplicate ? 'Already in wLib' : 'Wishlisted');
      await waitForText(libraryStatus, duplicate ? 'Playing' : 'Wishlisted');
      await page.clock.fastForward(5000);
      await button('Open in wLib').waitFor({timeout: 5000});
      await checkCount(2);
    }

    for (const [url, script] of [[threadUrl, 'content.js'], [storeUrl, 'site-widget.js']]) {
      await mount(url, script);
      await button('Add to wLib').click();
      await waitForText(status, 'Finish adding the game in wLib…');
      await expectActions();
      await page.clock.fastForward(65000);
      await checkCount(1);
      await focus();
      await checkCount(2);
      await expectActions();
      await configure({offline: true});
      await focus();
      await checkCount(3);
      await waitForText(status, 'Finish adding the game in wLib…');
      await expectActions();
      await configure({offline: false, exists: true});
      await focus();
      await button('Open in wLib').waitFor({timeout: 5000});
      await waitForText(libraryStatus, 'Playing');
      await focus();
      await checkCount(4);
    }

    await mount(storeUrl, 'site-widget.js');
    await button('Add to wLib').click();
    await waitForText(status, 'Finish adding the game in wLib…');
    await configure({addFails: true});
    await button('Add to wLib').click();
    await button('Retry').click();
    await expectActions();
    await focus();
    await checkCount(2);
    await configure({addFails: false});
    await button('Add to wLib').click();
    await waitForText(status, 'Finish adding the game in wLib…');
    await focus();
    await checkCount(3);
    await button('Wishlist').click();
    await button('Open in wLib').waitFor({timeout: 5000});
    await waitForText(libraryStatus, 'Wishlisted');
    await focus();
    await checkCount(4);
    return 'PASS: F95 and store-site widgets refresh after Wishlist, duplicate and return-after-add';
  } finally {
    await context.close();
  }
}
