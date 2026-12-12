// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {extraMirrorAction, extraRowNote, IDLE_ROW, settleExtraStart} from './additionalFiles.ts';
import type {UpdateBuild, UpdateMirror} from '../services/api.ts';

const mirror = (host: string, inApp: boolean, split = false): UpdateMirror =>
  ({link_id: host, host, label: host, part: split ? '1' : '', split, in_app: inApp});
const extra = (platform: string, mirrors: UpdateMirror[]): UpdateBuild =>
  ({label: 'Walkthrough mod', section: '', platform, kind: 'extra', mirrors});

test('in-app mirrors download, others open in the browser', () => {
  const pd = mirror('pixeldrain', true);
  assert.equal(extraMirrorAction(pd, extra('unknown', [pd]), 'linux'), 'download');
  const gofile = mirror('gofile', false);
  assert.equal(extraMirrorAction(gofile, extra('unknown', [gofile]), 'linux'), 'browser');
  const split = mirror('mega', true, true);
  assert.equal(extraMirrorAction(split, extra('unknown', [split]), 'linux'), 'browser');
  // A Mac add-on is not for this computer: the browser only.
  assert.equal(extraMirrorAction(pd, extra('mac', [pd]), 'linux'), 'browser');
});

test('a started extra says it was added; a refusal keeps its reason', async () => {
  const added = await settleExtraStart(Promise.resolve({success: true}));
  assert.deepEqual(added, {state: 'added'});
  assert.equal(extraRowNote(added), 'Added to Downloads');
  const refused = await settleExtraStart(Promise.resolve({success: false, error: 'This mod is already in the downloads'}));
  assert.equal(refused.state, 'failed');
  assert.match(extraRowNote(refused), /This mod is already in the downloads/);
  const thrown = await settleExtraStart(Promise.reject(new Error('network error')));
  assert.equal(thrown.state, 'failed');
  assert.match(extraRowNote(thrown), /network error/);
  assert.equal(extraRowNote(IDLE_ROW), '');
  assert.equal(extraRowNote({state: 'busy'}), '');
});
