// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';
import { sandboxStatusMessage, sandboxSwitchState, sandboxLaunchError, networkSwitchState, networkDefaultSwitchState } from './sandbox.ts';

const ready = { status: 'ready' as const, tool: 'bwrap', path: '/usr/bin/bwrap', version: '0.13', reason: '' };
const missing = { ...ready, status: 'missing' as const, path: '', reason: 'Install bubblewrap.' };
test('pending status keeps the switch editable and hides unavailable settings', () => {
  assert.deepEqual(sandboxSwitchState(null, null), {
    disabled: false,
    needsSettings: false,
    note: 'Checking sandbox tool…',
  });
});
test('resolved status shows storage details or the unavailable note', () => {
  assert.match(sandboxSwitchState(null, ready).note, /separate sandbox storage/);
  for (const status of [missing, { ...missing, status: 'unusable' as const }]) {
    assert.deepEqual(sandboxSwitchState(null, status), {
      disabled: false,
      needsSettings: true,
      note: 'Sandbox tool not installed',
    });
  }
});
test('system browser launches explain why they cannot be sandboxed, whatever the detection status', () => {
  for (const status of [null, ready, missing]) {
    assert.deepEqual(sandboxSwitchState('browser', status), {
      disabled: true,
      needsSettings: false,
      note: 'Games that open in your system browser cannot be sandboxed.',
    });
  }
});
test('sandbox status messages distinguish ready, missing and unusable', () => {
  assert.match(sandboxStatusMessage(ready), /Ready.*\/usr\/bin\/bwrap.*0.13/);
  assert.match(sandboxStatusMessage(missing), /Not installed.*Install bubblewrap/);
  assert.match(sandboxStatusMessage({...missing, status:'unusable', reason:'User namespaces blocked.'}), /Unusable.*namespaces/);
});
test('the system browser is unavailable while missing tools preserve an editable switch', () => {
  assert.equal(sandboxSwitchState('browser', ready).disabled, true);
  assert.equal(sandboxSwitchState(null, missing).disabled, false);
  assert.equal(sandboxSwitchState(null, missing).needsSettings, true);
  assert.equal(sandboxSwitchState(null, ready).needsSettings, false);
});
test('sandbox launch errors link to settings and prefix conflicts keep their explanation', () => {
  for (const code of ['sandbox_missing','sandbox_unusable','network_block_unavailable','network_block_needs_sandbox','proton_missing_offline']) assert.equal(sandboxLaunchError(code,'Unavailable')?.openSettings, true);
  assert.deepEqual(sandboxLaunchError('prefix_in_use','Story is already running.'), {message:'Story is already running.',openSettings:false});
  assert.deepEqual(sandboxLaunchError('rpgmaker_cicpoffs_sandbox','cicpoffs does not work in the sandbox.'), {message:'cicpoffs does not work in the sandbox.',openSettings:false});
  assert.deepEqual(sandboxLaunchError('rpgmaker_mkxpz_sandbox','mkxp-z needs overlay support in the sandbox.'), {message:'mkxp-z needs overlay support in the sandbox.',openSettings:false});
  assert.equal(sandboxLaunchError('other','Failure'), null);
});

test('network switch respects browser games and Windows sandbox', () => {
  assert.equal(networkSwitchState('browser', 'linux', true, false).disabled, true);
  assert.equal(networkSwitchState('browser', 'linux', true, true).disabled, true);
  assert.equal(networkSwitchState(null, 'windows', false, false).disabled, true);
  assert.equal(networkSwitchState(null, 'windows', false, true).disabled, false);
  assert.match(networkSwitchState(null, 'windows', false, true).note, /Run in sandbox/);
  assert.equal(networkSwitchState(null, 'windows', true, false).disabled, false);
  assert.equal(networkSwitchState(null, 'linux', false, false).disabled, false);
});

test('built-in player launches can be sandboxed and blocked from the network', () => {
  assert.equal(sandboxSwitchState('builtin', ready).disabled, false);
  assert.match(sandboxSwitchState('builtin', ready).note, /separate sandbox storage/);
  assert.equal(sandboxSwitchState('builtin', missing).needsSettings, true);
  assert.equal(networkSwitchState('builtin', 'linux', false, false).disabled, false);
  assert.equal(networkSwitchState('builtin', 'windows', false, false).disabled, true);
  assert.equal(networkSwitchState('builtin', 'windows', false, true).disabled, false);
  assert.match(networkSwitchState('browser', 'windows', true, false).note, /system browser/);
});

test('network default switch follows Windows sandbox rule and names Proton on Linux only', () => {
  assert.equal(networkDefaultSwitchState('windows', false, false).disabled, true);
  assert.match(networkDefaultSwitchState('windows', false, false).help, /Sandbox new games/);
  assert.equal(networkDefaultSwitchState('windows', false, true).disabled, false);
  assert.match(networkDefaultSwitchState('windows', false, true).help, /Sandbox new games/);
  assert.equal(networkDefaultSwitchState('windows', true, false).disabled, false);
  assert.doesNotMatch(networkDefaultSwitchState('windows', true, false).help, /Proton/);
  assert.equal(networkDefaultSwitchState('linux', false, false).disabled, false);
  assert.match(networkDefaultSwitchState('linux', false, false).help, /Proton/);
});
