// SPDX-License-Identifier: GPL-3.0-or-later
async page => {
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const keys = ['wlib-mock-games','wlib-library-view-state'];
  const previous = await page.evaluate(keys => keys.map(key => [key, localStorage.getItem(key)]), keys);
  try {
    await page.evaluate(() => {
      localStorage.setItem('wlib-mock-games', JSON.stringify([{id:1,title:'Filter fixture',exe_path:'/game',engine:"Ren'Py",play_status:'Playing'}]));
      localStorage.setItem('wlib-library-view-state',JSON.stringify({layoutMode:'grid',sortBy:'rating',filterStatuses:['Playing'],filterEngines:["Ren'Py"],isFiltersCollapsed:true}));
    });
    await page.reload();
    const status = page.getByRole('button',{name:'Remove filter Status: Playing'});
    const engine = page.getByRole('button',{name:"Remove filter Engine: Ren'Py"});
    await status.waitFor(); await engine.waitFor();
    const saveBtn = page.getByRole('button',{name:'Save as smart collection',exact:true});
    await saveBtn.waitFor();
    check(await page.getByRole('button',{name:'Save as preset',exact:true}).count() === 0,'Old Save as preset label is gone');
    // Layout and sort share the View menu.
    await page.getByRole('button',{name:/^View: Grid, sorted by F95 rating/}).click();
    const sortMenu = page.getByRole('menu',{name:'View options'});
    check(await sortMenu.getByRole('menuitemradio',{name:'Grid',exact:true}).getAttribute('aria-checked') === 'true','Grid selected');
    for (const name of ['List','Compact','Banner']) check(await sortMenu.getByRole('menuitemradio',{name,exact:true}).getAttribute('aria-checked') === 'false',`${name} unselected`);
    check(await sortMenu.getByRole('menuitemradio',{name:'F95 rating',exact:true}).getAttribute('aria-checked') === 'true','F95 rating checked');
    check(await sortMenu.getByRole('menuitemradio',{name:'My rating'}).getAttribute('aria-checked') === 'false','My rating listed');
    await page.keyboard.press('Escape'); await sortMenu.waitFor({state:'hidden'});
    await status.click(); check(await engine.isVisible() && await status.count() === 0,'Removing one preserves the other');
    await page.waitForTimeout(500); await page.reload(); await engine.waitFor(); check(await status.count() === 0,'Removal persists');
    await page.getByRole('button',{name:'Clear all',exact:true}).click(); check(await engine.count() === 0,'Clear all removes chips');
    return 'PASS: filter chips, persistence, sort and layout labels';
  } finally {
    await page.evaluate(items => { for (const [key, value] of items) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value); }, previous);
    await page.reload();
  }
}
