// SPDX-License-Identifier: GPL-3.0-or-later
const {readFileSync} = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const assert = require('node:assert/strict');

test('optional sites register, inject into existing tabs, and unregister on permission changes', async () => {
    const granted = new Set(), registered = new Map(), injections = [], listeners = {added:[],removed:[]};
    const contains = ({origins}, callback) => {const allowed = origins.every(origin=>granted.has(origin)); return callback ? callback(allowed) : Promise.resolve(allowed);};
    const context = vm.createContext({console,AbortController,setTimeout,clearTimeout,URL,chrome:{
        runtime:{onMessage:{addListener(){}},onStartup:{addListener(){}},onInstalled:{addListener(){}}},
        permissions:{contains,onAdded:{addListener(fn){listeners.added.push(fn);}},onRemoved:{addListener(fn){listeners.removed.push(fn);}}},
        tabs:{query:async()=>[{id:10}]},
        scripting:{getRegisteredContentScripts:async()=>[...registered.values()],registerContentScripts:async scripts=>scripts.forEach(script=>registered.set(script.id,script)),unregisterContentScripts:async({ids})=>ids.forEach(id=>registered.delete(id)),insertCSS:async()=>{},executeScript:async options=>injections.push(options)},
    }});
    vm.runInContext(readFileSync(path.join(__dirname,'../extension/background.js'),'utf8'),context);
    await vm.runInContext('siteRegistrationQueue',context);
    assert.equal(registered.size,0);
    granted.add('https://www.dlsite.com/*');
    listeners.added.forEach(fn=>fn());
    await vm.runInContext('siteRegistrationQueue',context);
    assert.deepEqual([...registered.keys()],['wlib-dlsite']);
    assert.equal(injections[0].files.at(-1),'sites/dlsite.js');
    assert.deepEqual(Array.from(injections[0].files),['store-links.js','page-settings.js','widget-placement.js','widget-recheck.js','site-widget.js','sites/dlsite.js']);
    registered.get('wlib-dlsite').js = ['store-links.js','widget-placement.js','site-widget.js','sites/dlsite.js'];
    listeners.added.forEach(fn=>fn());
    await vm.runInContext('siteRegistrationQueue',context);
    assert.deepEqual(Array.from(registered.get('wlib-dlsite').js),['store-links.js','page-settings.js','widget-placement.js','widget-recheck.js','site-widget.js','sites/dlsite.js']);
    const current = registered.get('wlib-dlsite');
    current.js = current.js.map(file=>`moz-extension://uuid/${file}`);
    listeners.added.forEach(fn=>fn());
    await vm.runInContext('siteRegistrationQueue',context);
    assert.equal(registered.get('wlib-dlsite'),current);
    assert.equal(registered.has('wlib-lewdcorner'),false);
    granted.add('https://lewdcorner.com/*');
    listeners.added.forEach(fn=>fn());
    await vm.runInContext('siteRegistrationQueue',context);
    assert.deepEqual(Array.from(registered.get('wlib-lewdcorner').matches),['https://lewdcorner.com/*']);
    const lewdcorner = ['store-links.js','page-settings.js','widget-placement.js','widget-recheck.js','site-widget.js','page-marks.js','sites/lewdcorner.js'];
    assert.deepEqual(Array.from(registered.get('wlib-lewdcorner').js),lewdcorner);
    // The registration of extension 1.3 is replaced after the update.
    registered.get('wlib-lewdcorner').js = ['store-links.js','widget-placement.js','widget-recheck.js','site-widget.js','sites/lewdcorner.js'];
    listeners.added.forEach(fn=>fn());
    await vm.runInContext('siteRegistrationQueue',context);
    assert.deepEqual(Array.from(registered.get('wlib-lewdcorner').js),lewdcorner);
    for (const origin of ['https://bzzhr.to/*','https://www.bzzhr.to/*','https://buzzheavier.com/*','https://www.buzzheavier.com/*']) granted.add(origin);
    listeners.added.forEach(fn=>fn());
    await vm.runInContext('siteRegistrationQueue',context);
    assert.equal([...registered.keys()].filter(id=>id.startsWith('wlib-buzz-resolve-')).length,4);
    granted.clear(); listeners.removed.forEach(fn=>fn());
    await vm.runInContext('siteRegistrationQueue',context);
    assert.equal(registered.size,0);
});

test('optional site settings reset a declined request and revoke granted permission', () => {
    const granted = new Set(), inputs = [], callbacks = new Map(), status = {textContent:''};
    const lcDownloads = {checked:false,disabled:true,addEventListener:(_,change)=>callbacks.set('lc-downloads',change)};
    const onRemoved = [];
    for (const site of ['dlsite','vndb','ryuugames','lewdcorner']) inputs.push({dataset:{site},checked:false,disabled:false,addEventListener:(_,callback)=>callbacks.set(site,callback)});
    const permissionName = ({origins, permissions}) => origins?.[0] || permissions[0];
    const permissions = {
        contains:(permission,callback)=>callback(granted.has(permissionName(permission))),
        request:(permission,callback)=>{
            const name = permissionName(permission);
            if (name === 'webRequest') granted.add(name);
            callback(name === 'webRequest');
        },
        remove:(permission,callback)=>{granted.delete(permissionName(permission));callback(true);},
        onAdded:{addListener(){}},
        onRemoved:{addListener(listener){onRemoved.push(listener);}},
    };
    const document = {querySelectorAll:()=>inputs,getElementById:id=>id === 'lc-downloads' ? lcDownloads : status};
    vm.runInNewContext(readFileSync(path.join(__dirname,'../extension/options.js'),'utf8'), {document,chrome:{permissions,runtime:{}}});
    inputs[0].checked=true; callbacks.get('dlsite')();
    assert.equal(inputs[0].checked,false);
    assert.equal(inputs[0].disabled,false);
    granted.add('https://vndb.org/*'); inputs[1].checked=false; callbacks.get('vndb')();
    assert.equal(granted.size,0);
    assert.equal(lcDownloads.disabled,true);
    granted.add('https://lewdcorner.com/*');
    for (const notify of onRemoved) notify();
    assert.equal(lcDownloads.disabled,false);
    lcDownloads.checked=true; callbacks.get('lc-downloads')();
    assert.equal(granted.has('webRequest'),true);
    lcDownloads.checked=false; callbacks.get('lc-downloads')();
    assert.equal(granted.has('webRequest'),false);
    granted.add('webRequest');
    granted.delete('https://lewdcorner.com/*');
    for (const notify of onRemoved) notify();
    assert.equal(lcDownloads.checked,false);
    assert.equal(lcDownloads.disabled,true);
});

test('new sites remain optional and F95 scripts load the shared URL rules first', () => {
    const manifest = JSON.parse(readFileSync(path.join(__dirname,'../extension/manifest.json'),'utf8'));
    assert.ok(manifest.permissions.includes('scripting'));
    assert.equal(manifest.optional_host_permissions.length,9);
    assert.ok(manifest.optional_host_permissions.includes('https://store.steampowered.com/*'));
    assert.ok(manifest.web_accessible_resources[0].matches.includes('https://store.steampowered.com/*'));
    for (const origin of manifest.optional_host_permissions) {
        assert.ok(!manifest.host_permissions.includes(origin));
        assert.ok(!manifest.content_scripts.some(script=>script.matches.includes(origin)));
    }
    const thread = manifest.content_scripts.find(script=>script.js.includes('content.js'));
    assert.deepEqual(thread.matches,['*://f95zone.to/threads/*']);
    assert.deepEqual(thread.js,['store-links.js','page-settings.js','widget-placement.js','widget-recheck.js','content.js']);
    assert.ok(manifest.web_accessible_resources[0].resources.includes('arrow-right.svg'));
});

test('LewdCorner thread widget sends the cover and the full-size screenshot URLs', () => {
    // Shaped like a real LC first post: the cover is a full attachment image,
    // each screenshot a /data/attachments/ thumbnail inside a link to the full image.
    const attachment = name => `https://lewdcorner.com/attachments/${name}`;
    const img = (src, href = '', currentSrc = '') => ({src, currentSrc, closest: selector => (selector === 'a[href]' && href ? {href} : null)});
    const images = [
        img(attachment('cover-png.891887/')),
        img('https://lewdcorner.com/data/attachments/888/888308-c9.jpg?hash=a', attachment('shot1-png.891888/')),
        img('https://lewdcorner.com/data/attachments/888/888309-fe.jpg?hash=b', attachment('shot2-png.891889/')),
        img('https://lewdcorner.com/data/attachments/888/888308-c9.jpg?hash=a', attachment('shot1-png.891888/')),
        img('http://insecure.example/a.png'),
        img('https://i.imgur.com/x.png', '', 'https://i.imgur.com/x-current.png'),
        img('https://lewdcorner.com/data/attachments/1/1.jpg', 'https://lewdcorner.com/threads/other.5/'),
    ];
    const text = value => ({textContent: value});
    const heading = {cloneNode: () => ({textContent: 'BreedVille [v0.10.0] [Redsky]', querySelectorAll: () => []}), querySelectorAll: () => []};
    const post = {
        querySelector: selector => (selector.includes('Developer') ? {textContent: 'Redsky'} : selector.includes('version') ? {textContent: 'v0.10.0'} : null),
        querySelectorAll: selector => (selector === '.message-userContent img' ? images : []),
    };
    let shown = null;
    const context = vm.createContext({
        location: {pathname: '/threads/breedville.25000/'},
        document: {
            title: 'BreedVille',
            querySelector: selector => (selector === 'h1.p-title-value' ? heading : selector.startsWith('article.message') ? post : null),
            querySelectorAll: selector => (selector === '.tagList .tagItem' ? [text('3dcg')] : []),
        },
        WLibSiteWidget: {show: (_page, _extra, metadata) => { shown = metadata; }},
        globalThis: {},
    });
    vm.runInContext(readFileSync(path.join(__dirname, '../extension/sites/lewdcorner.js'), 'utf8'), context);
    assert.equal(shown.url, 'https://lewdcorner.com/threads/25000/');
    assert.equal(shown.coverImage, attachment('cover-png.891887/'));
    assert.deepEqual(Array.from(shown.screenshots), [
        attachment('shot1-png.891888/'),
        attachment('shot2-png.891889/'),
        'https://i.imgur.com/x-current.png',
        'https://lewdcorner.com/data/attachments/1/1.jpg',
    ]);
});

test('LewdCorner thread widget sends title prefixes as names with their label link ids beside them', () => {
    const label = (name, href) => ({textContent: name, closest: selector => (selector === 'a.labelLink' && href ? {href} : null)});
    const labels = [
        label('Other', 'https://lewdcorner.com/forums/games.119/?prefix_id=29'),
        label("Ren'Py", 'https://lewdcorner.com/forums/games.119/?prefix_id=9'),
        label('Completed'),
    ];
    const heading = {cloneNode: () => ({textContent: 'Game', querySelectorAll: () => []}), querySelectorAll: selector => (selector === '.label' ? labels : [])};
    let shown = null;
    const context = vm.createContext({
        location: {pathname: '/threads/game.623/'},
        document: {title: 'Game', querySelector: selector => (selector === 'h1.p-title-value' ? heading : null), querySelectorAll: () => []},
        WLibSiteWidget: {show: (_page, _extra, metadata) => { shown = metadata; }},
        globalThis: {},
    });
    vm.runInContext(readFileSync(path.join(__dirname, '../extension/sites/lewdcorner.js'), 'utf8'), context);
    // Plain strings, so an older wLib still reads the names.
    assert.deepEqual(JSON.parse(JSON.stringify(shown.prefixes)), ['Other', "Ren'Py", 'Completed']);
    assert.deepEqual(JSON.parse(JSON.stringify(shown.prefix_ids)), [29, 9, null]);
});

test('widget sizes are fixed px, so the host root font size does not change them', () => {
    const css = readFileSync(path.join(__dirname,'../extension/content.css'),'utf8');
    assert.doesNotMatch(css, /\d(\.\d+)?rem\b/);
    assert.doesNotMatch(css, /\.wlib-site-widget/);
    const widths = [...css.matchAll(/--wlib-widget-width:\s*([^;]+);/g)].map(match=>match[1]);
    assert.ok(widths.length >= 1);
    widths.forEach(width=>assert.match(width, /^min\(185px,/));
});

test('the widget and the settings page have the New style: hard edges, no gradient, no blur, no glow', () => {
    for (const file of ['content.css', 'options.css']) {
        const css = readFileSync(path.join(__dirname,'../extension',file),'utf8').replace(/\/\*[\s\S]*?\*\//g,'');
        assert.doesNotMatch(css, /border-radius:\s*[^0\s]|gradient\(|backdrop-filter|text-shadow:\s*[^n\s]/, file);
        // A ring drawn as an inset shadow marks the user's tag colors.
        for (const [,shadow] of css.matchAll(/box-shadow:\s*([^;]+);/g)) assert.match(shadow, /^(?:none|inset 0 0 0 1px .*)$/, file);
    }
});

test('the logo of the extension is the drawing of the app', () => {
    const app = readFileSync(path.join(__dirname,'../ui/src/components/AppLogo.vue'),'utf8').split('v-else')[0];
    const shapes = svg => [...svg.matchAll(/<path[^>]* d="([^"]+)"/g)].map(match=>match[1]);
    const logo = readFileSync(path.join(__dirname,'../extension/logo.svg'),'utf8');
    assert.ok(shapes(logo).length > 5);
    assert.deepEqual(shapes(logo), shapes(app));
});

test('every file that the manifest and the settings page name is there', () => {
    const folder = path.join(__dirname,'../extension');
    const manifest = JSON.parse(readFileSync(path.join(folder,'manifest.json'),'utf8'));
    const page = readFileSync(path.join(folder,'options.html'),'utf8');
    const files = [...Object.values(manifest.icons), ...Object.values(manifest.action.default_icon), ...manifest.web_accessible_resources[0].resources,
        ...[...page.matchAll(/(?:src|href)="([^"]+)"/g)].map(match=>match[1])];
    for (const file of files) assert.ok(readFileSync(path.join(folder,file)).length, file);
    // A site can only load what the manifest lists.
    const code = ['content.js','site-widget.js','widget-placement.js'].map(file=>readFileSync(path.join(folder,file),'utf8')).join('\n');
    for (const [file] of code.matchAll(/[\w-]+\.(?:svg|png|woff2)/g)) assert.ok(manifest.web_accessible_resources[0].resources.includes(file), file);
});

test('a LewdCorner batch answer without matches is a failed check, not an empty library', async () => {
    let listener, body;
    const context = vm.createContext({console,AbortController,setTimeout,clearTimeout,URL,URLSearchParams,
        chrome:{runtime:{onMessage:{addListener(fn){listener = fn;}}}},
        fetch:async()=>({ok:true,status:200,json:async()=>body}),
    });
    vm.runInContext(readFileSync(path.join(__dirname,'../extension/background.js'),'utf8'),context);
    const ask = () => new Promise(resolve=>listener({action:'checkLewdCornerThreads',threadIds:['25455']},{},resolve));
    const lc = 'https://lewdcorner.com/threads/25455/';
    for (const answer of [
        {exists:false,app_version:'0.0.1'},
        {exists:false,app_version:'0.0.1',error:'wLib could not check the library. Try again.',error_code:'lookup_failed'},
    ]) {
        body = answer;
        const response = await ask();
        assert.equal(response.success,false);
        assert.equal(response.matches,undefined);
    }
    body = {exists:false,app_version:'0.0.1',matches:{[lc]:4}};
    assert.deepEqual(JSON.parse(JSON.stringify(await ask())),{success:true,matches:{[lc]:4}});
});

test('the store widget shows the play status in the words of the app', async () => {
    const makeNode = () => ({
        children:[], dataset:{}, textContent:'', className:'', classList:{add(){},remove(){},toggle(){}},
        append(...nodes){this.children.push(...nodes);}, replaceChildren(...nodes){this.children = nodes;},
        setAttribute(){}, addEventListener(){}, querySelectorAll:()=>[],
    });
    const find = (node, name) => String(node.className).split(' ').includes(name)
        ? node : (node.children || []).map(child=>find(child,name)).find(Boolean);
    const source = readFileSync(path.join(__dirname,'../extension/site-widget.js'),'utf8');
    for (const [answer, text, tone] of [
        [{playStatus:'Completed',playStatusLabel:'Finished'},'Finished','completed'],
        [{playStatus:'Completed'},'Completed','completed'],
        [{playStatus:'Completed',playStatusLabel:'  '},'Completed','completed'],
        [{playStatus:'Completed',playStatusLabel:'Finished',wishlisted:true},'Wishlisted','not-started'],
    ]) {
        const body = makeNode();
        const context = vm.createContext({
            location:{href:'https://vndb.org/v1'},
            document:{title:'Game',body,createElement:makeNode,querySelector:()=>null,getElementById:()=>null},
            chrome:{runtime:{id:'test',lastError:null,getURL:file=>file,sendMessage:(_message,reply)=>reply({success:true,data:{exists:true,...answer}})}},
        });
        vm.runInContext(source,context);
        await vm.runInContext('WLibSiteWidget.show({source:"vndb",id:"v1"})',context);
        await new Promise(resolve=>setImmediate(resolve));
        const value = find(body,'wlib-play-status');
        assert.equal(value?.textContent,text);
        assert.ok(value.className.split(' ').includes(`wlib-play-status--${tone}`),`${text}: ${value.className}`);
    }
});

test('the Steam widget shows only on app pages with the app name, developers and cover', () => {
    const source = readFileSync(path.join(__dirname,'../extension/sites/steam.js'),'utf8');
    const storeLinks = {};
    vm.runInNewContext(readFileSync(path.join(__dirname,'../extension/store-links.js'),'utf8'),{globalThis:storeLinks,URL});
    const run = (href, {name = 'Steam Game', developers = ['Studio','Studio','Second'], image = 'https://cdn/header.jpg'} = {}) => {
        const shown = [];
        const nodes = {
            '#appHubAppName': name === null ? null : {textContent:` ${name} `},
            'meta[property="og:image"]': {content:image},
        };
        const document = {
            querySelector:selector=>nodes[selector] ?? null,
            querySelectorAll:selector=>selector === '#developers_list a' ? developers.map(textContent=>({textContent})) : [],
        };
        vm.runInNewContext(source,{location:{href},document,WLibStoreLinks:storeLinks.WLibStoreLinks,WLibSiteWidget:{show:(...args)=>shown.push(args)}});
        return shown;
    };
    const [[page, extra, metadata]] = run('https://store.steampowered.com/app/339800/Steam_Game/');
    assert.deepEqual({source:page.source,id:page.id},{source:'steam',id:'339800'});
    assert.equal(extra.length,0);
    assert.deepEqual({...metadata},{title:'Steam Game',developer:'Studio, Second',coverImage:'https://cdn/header.jpg'});
    for (const href of [
        'https://store.steampowered.com/agecheck/app/339800/',
        'https://store.steampowered.com/search/?term=game',
        'https://store.steampowered.com/bundle/123/',
        'https://store.steampowered.com/sub/456/',
        'https://store.steampowered.com/',
    ]) assert.equal(run(href).length,0,href);
    // An age gate shown inside an app page has no app name yet.
    assert.equal(run('https://store.steampowered.com/app/339800/',{name:null}).length,0);
});

test('a Steam permission registers the Steam page script', async () => {
    const granted = new Set(['https://store.steampowered.com/*']), registered = new Map();
    const contains = ({origins}, callback) => {const allowed = origins.every(origin=>granted.has(origin)); return callback ? callback(allowed) : Promise.resolve(allowed);};
    const context = vm.createContext({console,AbortController,setTimeout,clearTimeout,URL,chrome:{
        runtime:{onMessage:{addListener(){}},onStartup:{addListener(){}},onInstalled:{addListener(){}}},
        permissions:{contains,onAdded:{addListener(){}},onRemoved:{addListener(){}}},
        tabs:{query:async()=>[]},
        scripting:{getRegisteredContentScripts:async()=>[...registered.values()],registerContentScripts:async scripts=>scripts.forEach(script=>registered.set(script.id,script)),unregisterContentScripts:async({ids})=>ids.forEach(id=>registered.delete(id)),insertCSS:async()=>{},executeScript:async()=>{}},
    }});
    vm.runInContext(readFileSync(path.join(__dirname,'../extension/background.js'),'utf8'),context);
    await new Promise(resolve => setTimeout(resolve, 0)); // the first sync starts a tick later
    await vm.runInContext('siteRegistrationQueue',context);
    assert.deepEqual(Array.from(registered.get('wlib-steam').matches),['https://store.steampowered.com/*']);
    assert.equal(registered.get('wlib-steam').js.at(-1),'sites/steam.js');
});
