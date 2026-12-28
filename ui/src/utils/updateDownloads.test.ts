// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {DOWNLOAD_SITE_NAMES,inAppMirror,isModBuild,pickerBuilds,mirrorSubtitle,pickerVersionLine,pickerTitle,orderBuilds,preselect,settlePickerStart,downloadFailureMessage,needsExtensionSwitch,bulkDownloadDecision,pickerTargetVersion,platformLabel,selectableBuild,siteUnavailable,visibleArchivePassword} from './updateDownloads.ts';
import type {UpdateBuild} from '../services/api.ts';
const build = (platform: string, kind = 'full'): UpdateBuild => ({label:platform,section:'',platform,kind,mirrors:[{link_id:platform,host:'mega',label:'MEGA',part:'',split:false,in_app:true}]});
test('prefers native full builds and separates unsuitable platforms',()=>{
  const builds = [build('windows'),build('linux'),build('mac'),build('android')];
  assert.equal(preselect(builds,'linux')?.build.platform,'linux');
  assert.deepEqual(orderBuilds(builds,'linux').other.map(x=>x.platform),['mac','android']);
  assert.equal(preselect([build('linux','patch')],'linux'),null);
});
test('failure causes give a next step',()=>{
  for (const error of ['removed','quota','challenge','network error','file invalid','sign in','extension','permission']) assert.ok(downloadFailureMessage(error).length > error.length);
});
test('failure messages pick the most specific next step',()=>{
  assert.match(downloadFailureMessage('Enable Buzzheavier downloads in the wLib extension settings'),/Turn on Buzzheavier/);
  assert.match(downloadFailureMessage('unsupported host; open in browser'),/Open in browser/);
  assert.match(downloadFailureMessage('Open a browser with the wLib extension'),/Open a browser with the wLib extension and retry/);
});
test('the guide is offered for Buzzheavier and LewdCorner download switches', () => {
  assert.equal(needsExtensionSwitch('', 'permission'), true);
  assert.equal(needsExtensionSwitch('Permission denied'), true);
  assert.equal(needsExtensionSwitch('Enable Buzzheavier downloads in the wLib extension settings'), true);
  assert.equal(needsExtensionSwitch('Turn on LewdCorner downloads in the wLib extension settings'), true);
  assert.equal(needsExtensionSwitch('The file was removed', 'removed'), false);
  assert.equal(needsExtensionSwitch('Buzzheavier downloads quota reached'), false);
  assert.equal(needsExtensionSwitch('Sign in to LewdCorner to use LewdCorner downloads'), false);
});
test('bulk download starts the preselected build',()=>{
  const decision = bulkDownloadDecision({success:true,builds:[build('windows'),build('linux')]},'linux');
  assert.equal(decision.kind,'start');
  assert.equal(decision.kind === 'start' && decision.build.platform,'linux');
});
test('bulk download asks for a choice and names the reason',()=>{
  const reason = (links: Parameters<typeof bulkDownloadDecision>[0]) => {
    const decision = bulkDownloadDecision(links,'linux');
    return decision.kind === 'needs-choice' ? decision.reason : '';
  };
  assert.match(reason({success:true,builds:[build('linux','patch')]}),/Only patch builds/);
  assert.match(reason({success:true,builds:[]}),/No builds/);
  assert.match(reason({success:true,builds:[build('mac')]}),/No build for this platform/);
  const browserOnly: UpdateBuild = {...build('linux'),mirrors:[{link_id:'x',host:'gofile',label:'GoFile',part:'',split:false,in_app:false}]};
  assert.match(reason({success:true,builds:[browserOnly]}),/in-app mirror/);
  assert.match(reason({success:false,error:'Thread not found'}),/Links did not load: Thread not found/);
});

test('first installs can choose full builds but cannot select patches', () => {
  const patches = [build('linux', 'patch'), build('windows', 'patch')];
  assert.ok(selectableBuild(build('linux'), true));
  assert.ok(patches.every(patch => selectableBuild(patch, false)));
  assert.ok(patches.every(patch => !selectableBuild(patch, true)));
  assert.equal(preselect(patches, 'linux'), null);
});

test('only a first install falls back to the stored version for RPDL', () => {
  const game = { exe_path: '  ', version: ' 0.5 ', latest_version: '' };
  assert.equal(pickerTargetVersion(game), '0.5');
  assert.equal(pickerTargetVersion({ ...game, latest_version: ' 0.9 ' }), '0.9');
  assert.equal(pickerTargetVersion({ ...game, exe_path: 'game.exe' }), '');
  assert.equal(pickerTargetVersion({ ...game, exe_path: 'game.exe', latest_version: '0.9' }), '0.9');
});

test("LewdCorner failures explain the required browser action", () => {
  const check = "Finish the LewdCorner check in your browser";
  assert.equal(downloadFailureMessage(check), check);
  assert.equal(downloadFailureMessage("Resolving the link timed out", "lc"), check);
  assert.equal(downloadFailureMessage("lc_login_required"), "Sign in to LewdCorner in your browser");
  assert.equal(downloadFailureMessage("Sign in to LewdCorner in your browser"), "Sign in to LewdCorner in your browser");
  const permission = "Turn on LewdCorner downloads in the wLib extension settings";
  assert.equal(downloadFailureMessage(permission), permission);
  assert.equal(downloadFailureMessage("lc_plus_required"), "This is an LC Plus thread. Use F95Zone or an LC Plus account.");
});

test('a site the game no longer offers falls back to the default', () => {
  const f95 = [{site: 'f95' as const, version: '1.0', older: false}];
  assert.equal(siteUnavailable('lc', f95), true);
  assert.equal(siteUnavailable('f95', f95), false);
  assert.equal(siteUnavailable('', f95), false);
  assert.equal(siteUnavailable('lc', []), false);
  assert.equal(siteUnavailable('lc', undefined), false);
});

test('old builds are kept apart and never preselected', () => {
  const old = {...build('windows', 'old'), section: 'Old Versions'};
  const builds = [old, build('windows')];
  const ordered = orderBuilds(builds, 'linux');
  assert.deepEqual(ordered.old, [old]);
  assert.ok(!ordered.suitable.includes(old) && !ordered.other.includes(old));
  assert.equal(preselect(builds, 'linux')?.build.kind, 'full');
  assert.equal(preselect([old], 'linux'), null);
});

test('bulk download asks when only older versions were found', () => {
  const decision = bulkDownloadDecision({success: true, builds: [build('windows', 'old'), build('mac')]}, 'linux');
  assert.equal(decision.kind, 'needs-choice');
  assert.equal(decision.kind === 'needs-choice' && decision.reason, 'Only older versions were found');
});

test('ios and android (APK) builds sit under other platforms and are never preselected', () => {
  const apk: UpdateBuild = {...build('android'), label: 'APK'};
  const ios: UpdateBuild = {...build('ios'), label: 'iOS (IPA)'};
  for (const host of ['linux', 'windows'] as const) {
    assert.deepEqual(orderBuilds([build('windows/linux'), apk, ios], host).other, [apk, ios]);
    assert.equal(preselect([apk, ios], host), null);
  }
  assert.equal(platformLabel('ios'), 'iOS');
  assert.equal(platformLabel('android'), 'Android');
  assert.equal(platformLabel('windows/linux'), 'Windows / Linux');
  assert.equal(platformLabel('unknown'), 'Any platform');
  assert.equal(platformLabel('all'), 'All platforms');
});

test('archive password visibility trims whitespace and hides empty values', () => {
  assert.equal(visibleArchivePassword('f95zone'), 'f95zone');
  assert.equal(visibleArchivePassword('  my pass  '), 'my pass');
  assert.equal(visibleArchivePassword(''), '');
  assert.equal(visibleArchivePassword('   '), '');
  assert.equal(visibleArchivePassword(undefined), '');
});

test('a late download answer only changes the picker that started it',async()=>{
  const run = async (response: {success: boolean; error?: string}, stillOpen: boolean) => {
    const events: string[] = [];
    let release: (value: {success: boolean; error?: string}) => void = () => {};
    const request = new Promise<{success: boolean; error?: string}>(resolve => { release = resolve; });
    const settled = settlePickerStart(request, {
      stillOpen: () => stillOpen,
      refresh: () => { events.push('refresh'); },
      close: () => { events.push('close'); },
      notify: () => { events.push('notify'); },
      showError: message => { events.push(`error:${message}`); },
    });
    release(response);
    await settled;
    return events;
  };
  // The picker that started the download is still open.
  assert.deepEqual(await run({success: true}, true), ['refresh','close','notify']);
  assert.deepEqual(await run({success: false, error: 'Already queued'}, true), ['error:Already queued']);
  assert.deepEqual(await run({success: false}, true), ['error:Could not start download']);
  // Game A's picker closed and game B's opened before A's answer came.
  assert.deepEqual(await run({success: true}, false), ['refresh','notify']);
  assert.deepEqual(await run({success: false, error: 'Already queued'}, false), []);
  const thrown = await (async () => {
    const events: string[] = [];
    await settlePickerStart(Promise.reject(new Error('Bridge gone')), {
      stillOpen: () => false, refresh() {}, close() {}, notify() {}, showError: message => { events.push(message); },
    });
    return events;
  })();
  assert.deepEqual(thrown, []);
});

test('the picker header labels the version change',()=>{
  const game = {exe_path:'/g/game.sh',version:'1.0',latest_version:'2.0'};
  assert.deepEqual(pickerVersionLine(game,''),{label:'Installed',from:'1.0',to:'2.0'});
  assert.deepEqual(pickerVersionLine(game,' 2.1 '),{label:'Installed',from:'1.0',to:'2.1'},'the thread version wins once the links load');
  assert.deepEqual(pickerVersionLine({...game,latest_version:'1.0'},''),{label:'Installed',from:'',to:'1.0'});
  assert.deepEqual(pickerVersionLine({...game,version:''},''),{label:'Version',from:'',to:'2.0'});
  const wish = {exe_path:'',version:'0.7',latest_version:''};
  assert.deepEqual(pickerVersionLine(wish,''),{label:'Version',from:'',to:'0.7'},'a wishlisted game has no installed version');
  assert.deepEqual(pickerVersionLine({...wish,latest_version:'0.8'},''),{label:'Version',from:'',to:'0.8'});
  assert.equal(pickerVersionLine({exe_path:'',version:'',latest_version:''},''),null);
});
test('mirror subtitles say where the download runs',()=>{
  const linux = build('linux');
  const mirror = (extra: Partial<UpdateBuild['mirrors'][number]> = {}) => ({link_id:'m',host:'pixeldrain',label:'Pixeldrain',part:'',split:false,in_app:true,...extra});
  assert.equal(mirrorSubtitle(mirror(),linux,'linux'),'In-app download');
  assert.equal(mirrorSubtitle(mirror({host:'gofile',in_app:false}),linux,'linux'),'Browser only');
  assert.equal(mirrorSubtitle(mirror(),build('mac'),'linux'),'Browser only','another platform is browser only');
  assert.equal(mirrorSubtitle(mirror({split:true,part:'2',in_app:false}),build('mac'),'linux'),'Part 2 · browser only');
});
test('mod mode lists extras, patches and builds under an extras heading',()=>{
  const full = {...build('windows'), label: 'Win'};
  const extra = {...build('all','extra'), label: 'Walkthrough'};
  const patch = {...build('unknown','patch'), label: 'Uncensor Patch'};
  const underMods = {...build('unknown'), label: 'Translation', section: 'Mods'};
  const old = {...build('windows','old'), label: 'Old', section: 'Bonus'};
  const builds = [full, extra, patch, underMods, old];
  assert.deepEqual(pickerBuilds(builds,'mod').map(b=>b.label),['Walkthrough','Uncensor Patch','Translation']);
  assert.equal(pickerBuilds(builds,'game').length,5);
  assert.equal(isModBuild({kind:'full',section:'Translations'}),true);
  assert.equal(isModBuild({kind:'full',section:'Downloads'}),false);
});

test("in-app comes from the backend's flag alone", () => {
  const base = {link_id:'m',label:'x',part:'',split:false};
  assert.equal(inAppMirror({...base,host:'pixeldrain',in_app:false}),false,'a host the UI knows is not in-app without the flag');
  assert.equal(inAppMirror({...base,host:'dlsite',in_app:true}),true,'a new in-app host needs no UI list');
  assert.equal(inAppMirror({...base,host:'dlsite',split:true,part:'1',in_app:true}),true,'a split mirror the backend marks in-app');
  const dlsite: UpdateBuild = {label:'Your DLsite purchase',section:'',platform:'windows',kind:'full',mirrors:[{...base,host:'dlsite',in_app:true}]};
  assert.equal(preselect([dlsite],'linux')?.mirror.host,'dlsite');
  const mixed: UpdateBuild = {...dlsite,mirrors:[{...base,link_id:'d',host:'dlsite',in_app:true},{...base,link_id:'p',host:'pixeldrain',in_app:true}]};
  assert.equal(preselect([mixed],'linux')?.mirror.host,'pixeldrain','preferred hosts come first');
});

test("the site switch names every download site", () => {
  assert.deepEqual(Object.values(DOWNLOAD_SITE_NAMES),['F95Zone','LewdCorner','DLsite','Ryuugames']);
});
test('picker title says update only when a newer version is known',()=>{
  assert.equal(pickerTitle('mod',false,null),'Get mod from thread');
  assert.equal(pickerTitle('game',true,{label:'Version',from:'',to:'1.0'}),'Download game');
  assert.equal(pickerTitle('game',false,{label:'Installed',from:'1.0',to:'2.0'}),'Download update');
  assert.equal(pickerTitle('game',false,{label:'Installed',from:'',to:'1.0'}),'Download again');
  assert.equal(pickerTitle('game',false,null),'Download again');
});

const kindBuild = (label: string, platform: string, kind: string, hosts: Array<[string, boolean]> = [['pixeldrain', true]]): UpdateBuild =>
  ({label, section: '', platform, kind, mirrors: hosts.map(([host, inApp]) => ({link_id: `${label}-${host}`, host, label: host, part: '', split: false, in_app: inApp}))});

test('picker groups: suitable, other, variants, old and extras', () => {
  const builds = [
    kindBuild('Compressed', 'windows/linux', 'compressed'),
    kindBuild('Win/Linux', 'windows/linux', 'full'),
    kindBuild('Patch', 'windows/linux', 'patch'),
    kindBuild('Mac', 'mac', 'full'),
    kindBuild('Mac compressed', 'mac', 'compressed'),
    kindBuild('Episode 1', 'windows', 'episode'),
    kindBuild('4K Edition', 'unknown', 'edition'),
    kindBuild('v0.5', 'unknown', 'old'),
    kindBuild('Walkthrough mod', 'unknown', 'extra'),
  ];
  const labels = (list: UpdateBuild[]) => list.map(build => build.label);
  const installed = orderBuilds(builds, 'linux', {installed: true});
  assert.deepEqual(labels(installed.suitable), ['Win/Linux', 'Compressed', 'Patch']);
  assert.deepEqual(labels(installed.other), ['Mac', 'Mac compressed']);
  assert.deepEqual(labels(installed.variants), ['Episode 1', '4K Edition']);
  assert.deepEqual(labels(installed.old), ['v0.5']);
  assert.deepEqual(labels(installed.extras), ['Walkthrough mod']);
  // A wishlisted game lists no extras anywhere.
  const wishlisted = orderBuilds(builds, 'linux', {installed: false});
  assert.deepEqual(wishlisted.extras, []);
  assert.ok(![...wishlisted.suitable, ...wishlisted.other, ...wishlisted.variants].some(build => build.kind === 'extra'));
  // Mod mode lists what pickerBuilds chose, by platform, as before.
  const mod = orderBuilds(pickerBuilds(builds, 'mod'), 'linux', {mode: 'mod', installed: true});
  assert.deepEqual(labels(mod.suitable), ['Patch', 'Walkthrough mod']);
  assert.deepEqual([mod.variants, mod.extras], [[], []]);
});

test('compressed build listed first: the full build is preselected', () => {
  const builds = [kindBuild('Compressed', 'windows/linux', 'compressed'), kindBuild('Win/Linux', 'windows/linux', 'full')];
  assert.equal(preselect(builds, 'linux')?.build.label, 'Win/Linux');
});

test('only a compressed build fits: it and its in-app mirror are preselected', () => {
  const builds = [
    kindBuild('Win/Linux', 'windows/linux', 'full', [['gofile', false]]),
    kindBuild('Compressed', 'windows/linux', 'compressed', [['gofile', false], ['mega', true], ['pixeldrain', true]]),
  ];
  const choice = preselect(builds, 'linux');
  assert.equal(choice?.build.label, 'Compressed');
  assert.equal(choice?.mirror.host, 'pixeldrain');
});

test('editions, episodes, extras and old builds are never preselected', () => {
  assert.equal(preselect([kindBuild('Win', 'windows', 'full'), kindBuild('4K Edition', 'windows', 'edition')], 'linux')?.build.label, 'Win');
  for (const kind of ['edition', 'episode', 'extra', 'old', 'patch']) {
    assert.equal(preselect([kindBuild(kind, 'windows', kind)], 'linux'), null, kind);
  }
});

test('bulk download: a compressed-only build is queued, extras never', () => {
  const compressed = bulkDownloadDecision({success: true, builds: [kindBuild('Compressed', 'windows/linux', 'compressed')]}, 'linux');
  assert.equal(compressed.kind === 'start' && compressed.mirror.host, 'pixeldrain');
  const withExtra = bulkDownloadDecision({success: true, builds: [kindBuild('Walkthrough mod', 'unknown', 'extra'), kindBuild('Win', 'windows', 'full')]}, 'linux');
  assert.equal(withExtra.kind === 'start' && withExtra.build.label, 'Win');
  for (const kind of ['edition', 'episode', 'extra']) {
    assert.equal(bulkDownloadDecision({success: true, builds: [kindBuild(kind, 'windows', kind)]}, 'linux').kind, 'needs-choice', kind);
  }
  const browserOnly = bulkDownloadDecision({success: true, builds: [kindBuild('Compressed', 'windows', 'compressed', [['gofile', false]])]}, 'linux');
  assert.equal(browserOnly.kind === 'needs-choice' && browserOnly.reason, 'No full build has an in-app mirror');
});


test('pathless Owned game and installed Wishlist game follow installation for picker labels, versions and patches', () => {
  const ownedPathless = { exe_path: '', ownership: 'owned' as const, version: '0.5', latest_version: '' };
  const wishInstalled = { exe_path: '/games/wish/game.exe', ownership: 'wishlist' as const, version: '0.5', latest_version: '0.8' };
  const patch = kindBuild('Update Only', 'windows/linux', 'patch');

  assert.equal(pickerTargetVersion(ownedPathless), '0.5');
  assert.deepEqual(pickerVersionLine(ownedPathless, '0.9'), { label: 'Version', from: '', to: '0.9' });
  assert.equal(pickerTitle('game', true, pickerVersionLine(ownedPathless, '0.9')), 'Download game');
  assert.equal(selectableBuild(patch, true), false);

  assert.equal(pickerTargetVersion(wishInstalled), '0.8');
  assert.deepEqual(pickerVersionLine(wishInstalled, '0.8'), { label: 'Installed', from: '0.5', to: '0.8' });
  assert.equal(pickerTitle('game', false, pickerVersionLine(wishInstalled, '0.8')), 'Download update');
  assert.equal(selectableBuild(patch, false), true);
});

// --- configure-game-download-sources: review before an uncertain download ---

test('bulk download skips a site that needs review and keeps the reason', async () => {
  const {rankDownloadSites, effectivePolicy} = await import('../services/mock/downloadRanking.ts');
  const forums = [{site: 'f95' as const, version: '1.2', older: false}, {site: 'lc' as const, version: '1.1', older: false}];
  // LC 1.1 is tracked; with LC gone only F95 1.2 is left: a different version.
  const {sites, ranking} = rankDownloadSites({latest_site: 'lc', latest_version: '1.1'}, forums.slice(0, 1), effectivePolicy(null, null));
  const shown = sites.find(site => site.site === ranking.recommended);
  assert.equal(shown?.review, 'different_version');
  const decision = bulkDownloadDecision({success: true, builds: [build('linux')], review: {code: 'different_version', message: shown?.review_message ?? ''}}, 'linux');
  assert.equal(decision.kind, 'needs-choice');
  assert.equal(decision.kind === 'needs-choice' && decision.reason, 'Needs review: F95Zone has 1.2, not the tracked version 1.1.');
  // A verified match still starts at once.
  assert.equal(bulkDownloadDecision({success: true, builds: [build('linux')], review: null}, 'linux').kind, 'start');
});

test('older, uncertain and incompatible alternatives each need review', async () => {
  const {reviewOf, reviewChip, reviewConfirmation} = await import('./downloadPolicy.ts');
  const {reviewMessage} = await import('../services/mock/downloadRanking.ts');
  const cases: Array<[string, string, string, boolean, string, string]> = [
    // site, version, tracked site, older, review, chip
    ['f95', '1.0', 'lc', true, 'older_version', 'Older'],
    ['f95', '1.2', 'lc', false, 'different_version', 'Other version'],
    ['f95', '', 'lc', false, 'unknown_version', 'Check version'],
    ['dlsite', '', 'f95', false, 'unknown_version', 'Check version'],
    ['ryuugames', 'V1.2', 'f95', false, 'incomparable', 'Not comparable'],
    ['f95', 'Ep 3', 'lc', false, 'incomparable', 'Not comparable'],
    ['lc', '1.1', 'lc', false, '', ''],
    ['lc', '', 'both', false, 'unknown_version', 'Check version'],
  ];
  for (const [site, version, targetSite, older, review, chip] of cases) {
    const found = reviewOf(site, version, '1.1', targetSite);
    assert.deepEqual(found, {older, review}, `${site} ${version} vs ${targetSite}`);
    assert.equal(reviewChip({...found}), chip);
  }
  assert.equal(reviewChip({review: 'edition_uncertain', older: false}), 'Check edition');
  assert.match(reviewMessage('edition_uncertain', 'dlsite', '', '1.1'), /another edition or language/);
  const confirmation = reviewConfirmation('f95', 'F95Zone has 1.2, not the tracked version 1.1.');
  assert.equal(confirmation.title, 'Download from F95Zone?');
  assert.match(confirmation.message, /does not swap it/);
  // No tracked version: nothing to compare, so nothing needs review.
  assert.deepEqual(reviewOf('dlsite', '', '', ''), {older: false, review: ''});
});

test('a mixed batch queues the safe game and lists the other for review', () => {
  const batch = [
    {id: 1, links: {success: true, builds: [build('linux')], review: null}},
    {id: 2, links: {success: true, builds: [build('linux')], review: {code: 'unknown_version' as const, message: 'Your DLsite purchase gives no version, so it may not be the tracked version 1.2.'}}},
    {id: 3, links: {success: true, builds: [build('windows')], review: null}},
  ];
  const decisions = batch.map(item => [item.id, bulkDownloadDecision(item.links, 'linux')] as const);
  assert.deepEqual(decisions.map(([id, decision]) => [id, decision.kind]), [[1, 'start'], [2, 'needs-choice'], [3, 'start']]);
  const second = decisions[1]?.[1];
  assert.match(second?.kind === 'needs-choice' ? second.reason : '', /^Needs review: Your DLsite purchase gives no version/);
});

test('builds of older parts sit under other builds and are never preselected', () => {
  const part = (name: string, current: boolean, kind: string, inApp: boolean): UpdateBuild =>
    ({...kindBuild(`${name} ${kind}`, 'windows/linux', kind, [['pixeldrain', inApp]]), part: name, part_current: current});
  const builds = [
    part('Part 4', true, 'full', false),
    part('Part 4', true, 'compressed', false),
    part('Part 1', false, 'episode', true),
    part('Part 1', false, 'compressed', true),
  ];
  const ordered = orderBuilds(builds, 'linux', {installed: true});
  assert.deepEqual(ordered.suitable.map(build => build.label), ['Part 4 full', 'Part 4 compressed']);
  assert.deepEqual(ordered.variants.map(build => build.label), ['Part 1 episode', 'Part 1 compressed']);
  assert.equal(preselect(builds, 'linux'), null);
  const decision = bulkDownloadDecision({success: true, builds}, 'linux');
  assert.equal(decision.kind, 'needs-choice');
  // The current part's own compressed build still can be.
  const usable = [part('Part 4', true, 'full', false), part('Part 4', true, 'compressed', true), builds[3]!];
  assert.equal(preselect(usable, 'linux')?.build.label, 'Part 4 compressed');
});
