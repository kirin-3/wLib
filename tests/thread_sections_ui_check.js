// SPDX-License-Identifier: GPL-3.0-or-later
// The build picker's groups for a thread with full, compressed, episode,
// edition, old and extra builds ("wlib-mock-thread-sections" = "on").
async page => {
  const check = (value,message) => { if (!value) throw new Error(message); };
  const previousUrl = page.url();
  const keys = ['wlib-mock-games','wlib-theme','wlib-mock-platform','wlib-ui-motion','wlib-mock-thread-sections','wlib-mock-rpdl'];
  const previous = await page.evaluate(keys=>keys.map(key=>[key,localStorage.getItem(key)]),keys);
  const errors = [];
  page.on('pageerror',error=>errors.push(String(error)));
  const setup = async (theme, game) => {
    await page.evaluate(([theme, game])=>{
      delete window.pywebview;
      localStorage.setItem('wlib-theme',theme);
      localStorage.setItem('wlib-mock-platform','linux');
      localStorage.setItem('wlib-ui-motion','off');
      localStorage.setItem('wlib-mock-thread-sections','on');
      localStorage.removeItem('wlib-mock-rpdl');
      localStorage.setItem('wlib-mock-games',JSON.stringify([game]));
    },[theme, game]);
    await page.goto(new URL('/#/',previousUrl).toString());
    await page.reload();
    await page.getByText(game.title).first().click();
  };
  const checked = async (picker, group, mirror) =>
    (await picker.getByRole('radiogroup',{name:new RegExp('^'+group.replace(/[/]/g,'\\/')+'\\b')}).getByRole('radio',{name:new RegExp('^'+mirror)}).getAttribute('aria-checked')) === 'true';
  // Opens a collapsed section from the keyboard, as a controller does.
  const openSection = async (picker, testId) => {
    const section = picker.getByTestId(testId);
    check(!(await section.evaluate(element=>element.open)), `${testId} starts collapsed`);
    await section.locator('summary').focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(id=>document.querySelector(`[data-testid="${id}"]`)?.open === true, testId);
    return section;
  };
  try {
    for (const theme of ['light','dark']) {
      await setup(theme, {id:81,title:'Sections fixture',exe_path:'/fixture/game.sh',version:'1.0',latest_version:'2.0',f95_url:'https://f95zone.to/threads/81/'});
      await page.getByRole('button',{name:'Download update',exact:true}).first().click();
      const picker = page.getByRole('dialog',{name:'Download update'});
      await picker.getByRole('radiogroup',{name:/^Win\/Linux\b/}).waitFor();
      // Suitable builds: the full build first and preselected, then the compressed one.
      check(await checked(picker,'Win/Linux','Pixeldrain'),`${theme}: the full build is preselected`);
      check(!(await checked(picker,'Compressed','Pixeldrain')),`${theme}: the compressed build is not preselected`);
      const headings = await picker.locator('[data-build-kind]').evaluateAll(rows=>rows.filter(row=>!row.closest('details')).map(row=>row.dataset.buildKind));
      check(JSON.stringify(headings)==='["full","compressed"]',`${theme}: full before compressed, got ${headings}`);
      check(await picker.getByTestId('compressed-chip').isVisible(),`${theme}: "Compressed" chip`);
      check(/smaller download of the same version/.test(await picker.getByTestId('compressed-hint').innerText()),`${theme}: compressed hint`);
      // Collapsed sections with counts, in order.
      const summaries = await picker.locator('details > summary').allInnerTexts();
      const order = ['Other builds and episodes (3)','Older versions (2)','Additional files (3)'];
      const found = order.map(text=>summaries.findIndex(summary=>summary.includes(text)));
      check(found.every((index,i)=>index>=0 && (i===0 || index>found[i-1])),`${theme}: sections in order, got ${summaries.join(' | ')}`);
      await openSection(picker,'other-builds');
      for (const name of ['Episode 1 · Win','Episode 2 · Win','4K Edition']) {
        check(await picker.getByTestId('other-builds').getByText(name,{exact:true}).isVisible(),`${theme}: other builds lists ${name}`);
      }
      const old = await openSection(picker,'older-versions');
      for (const name of ['Old versions · v0.5','Old versions · v0.4']) {
        check(await old.getByText(name,{exact:true}).isVisible(),`${theme}: older versions title ${name}`);
      }
      // Additional files: per-row buttons; a download keeps the picker and its choice.
      const extras = await openSection(picker,'additional-files');
      check(await extras.getByTestId('extra-download').count()===2,`${theme}: two in-app extras`);
      check(await extras.getByRole('button',{name:/^Open OST from Gofile in the browser/}).isVisible(),`${theme}: browser-only extra`);
      check(await extras.getByRole('radio').count()===0,`${theme}: extras are not radios`);
      await extras.getByRole('button',{name:'Download Walkthrough mod from Pixeldrain'}).click();
      await extras.getByText('Added to Downloads').waitFor({timeout:8000});
      check(await picker.isVisible(),`${theme}: the picker stays open`);
      check(await checked(picker,'Win/Linux','Pixeldrain'),`${theme}: the game build stays selected`);
      await page.getByRole('button',{name:'Open Downloads'}).first().waitFor({timeout:8000});
      check(await picker.getByRole('button',{name:'Download',exact:true}).isEnabled(),`${theme}: the game download can still start`);
      check(await picker.getByTestId('extras-install-first').count()===0,`${theme}: no install line for an installed game`);
      await picker.getByRole('button',{name:'Close',exact:true}).first().click();

      // A wishlisted game: no Additional files, one line says why.
      await setup(theme, {id:82,title:'Wishlisted sections',exe_path:'',version:'0.7',latest_version:'2.0',f95_url:'https://f95zone.to/threads/82/'});
      await page.getByRole('button',{name:'Download game',exact:true}).first().click();
      const wishPicker = page.getByRole('dialog',{name:'Download game'});
      await wishPicker.getByRole('radiogroup',{name:/^Win\/Linux\b/}).waitFor();
      check(await wishPicker.getByTestId('additional-files').count()===0,`${theme}: wishlisted game hides Additional files`);
      check((await wishPicker.getByTestId('extras-install-first').innerText()).trim()==='Install the game first to add mods.',`${theme}: install line`);
      check(!(await wishPicker.getByText('Walkthrough mod').count()),`${theme}: wishlisted game lists no extras`);
      await wishPicker.getByRole('button',{name:'Close',exact:true}).first().click();
    }
    check(errors.length===0,errors.join('\n'));
    return 'Picker groups, compressed label and hint, preselection, section order and counts, keyboard opening, older-version titles, Additional files downloads that keep the picker open, and the wishlisted install line pass in light and dark themes.';
  } finally {
    await page.evaluate(items=>{delete window.pywebview; for (const [key,value] of items) value===null ? localStorage.removeItem(key) : localStorage.setItem(key,value);},previous);
    await page.goto(previousUrl);
  }
}
