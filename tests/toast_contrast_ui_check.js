// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code --filename tests/toast_contrast_ui_check.js.
// Toasts use a solid background without a backdrop filter; every toast type keeps
// its title and message text at 4.5:1 or more in the light and dark themes.
async page => {
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const url = page.url();
  const keys = ['wlib-theme', 'wlib-mock-platform', 'wlib-mock-games'];
  const old = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  const measure = () => page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    const rgba = color => {
      context.clearRect(0, 0, 1, 1);
      context.fillStyle = color;
      context.fillRect(0, 0, 1, 1);
      const [red, green, blue, alpha] = context.getImageData(0, 0, 1, 1).data;
      return [red, green, blue, alpha / 255];
    };
    const luminance = color => color.slice(0, 3)
      .map(channel => channel / 255)
      .map(channel => channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4)
      .reduce((sum, channel, index) => sum + channel * [0.2126, 0.7152, 0.0722][index], 0);
    return [...document.querySelectorAll('.toast')].map(toast => {
      const style = getComputedStyle(toast);
      const background = rgba(style.backgroundColor);
      const behind = luminance(background);
      const texts = [...toast.querySelectorAll('p')].map(element => {
        const foreground = luminance(rgba(getComputedStyle(element).color));
        return Math.round(((Math.max(foreground, behind) + 0.05) / (Math.min(foreground, behind) + 0.05)) * 100) / 100;
      });
      return {
        type: [...toast.classList].find(name => name.startsWith('toast--')) || 'toast--info',
        alpha: background[3],
        backdrop: style.backdropFilter || 'none',
        ratio: Math.min(...texts),
      };
    });
  });
  const failures = [];
  const seen = [];
  try {
    for (const theme of ['light', 'dark']) {
      await page.evaluate(theme => { delete window.pywebview; localStorage.setItem('wlib-theme', theme); localStorage.setItem('wlib-mock-platform', 'linux'); localStorage.setItem('wlib-mock-games', JSON.stringify([1,2,3,4,5,6].map(id => ({ id, title: `Blur fixture ${id}`, exe_path: `/games/${id}/game` })))); }, theme);
      await page.goto(new URL('/#/', url).toString());
      await page.reload();
      await page.locator('.game-card').first().waitFor({ timeout: 10000 });
      await page.evaluate(async () => {
        const { notify } = await import('/src/utils/toast.ts');
        notify('An info message for the contrast check.', 'info', 'Info title');
        notify('A success message for the contrast check.', 'success', 'Success title');
        notify('An error message for the contrast check.', 'error', 'Error title');
      });
      await page.locator('.toast--error').first().waitFor();
      for (const result of await measure()) {
        seen.push(`${theme} ${result.type}`);
        if (result.alpha < 1) failures.push({ theme, ...result, problem: 'background is not opaque' });
        if (result.backdrop !== 'none') failures.push({ theme, ...result, problem: 'backdrop filter' });
        if (result.ratio < 4.5) failures.push({ theme, ...result, problem: 'contrast below 4.5:1' });
      }
    }
    for (const name of ['light toast--info', 'light toast--success', 'light toast--error', 'dark toast--info', 'dark toast--success', 'dark toast--error']) {
      check(seen.includes(name), `Missing ${name} in ${JSON.stringify(seen)}`);
    }
    check(failures.length === 0, JSON.stringify(failures));
    return 'PASS: info, success and error toasts are opaque, use no backdrop filter, and reach 4.5:1 in both themes';
  } finally {
    await page.evaluate(items => { delete window.pywebview; for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, old);
    await page.goto(url);
  }
}
