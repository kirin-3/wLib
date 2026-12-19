// SPDX-License-Identifier: GPL-3.0-or-later
import { readFileSync } from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  catalogOptionalBytes,
  catalogOptionalSummary,
  catalogSourceLines,
  catalogSummary,
  formatCatalogTime,
} from './catalog.ts';

test('catalog summary covers off, missing, downloading and installed', () => {
  assert.match(catalogSummary(null), /Loading/);
  assert.match(catalogSummary({ success: true, enabled: false }), /Turned off/);
  assert.match(catalogSummary({ success: true, enabled: true, installed: false }), /Not downloaded/);
  assert.match(catalogSummary({ success: true, enabled: true, installed: false, checking: true }), /Downloading/);
  assert.match(catalogSummary({ success: true, enabled: true, installed: true, built_at: '2026-10-27T05:00:00Z' }), /^Built /);
  assert.equal(catalogSummary({ success: false, error: 'boom' }), 'boom');
});

test('catalog errors use the themed danger colour', () => {
  const component = readFileSync(new URL('../components/CatalogSettings.vue', import.meta.url), 'utf8');
  const alert = component.split('\n').find((line) => line.includes('role="alert"'));
  assert.ok(alert, 'catalog error alert');
  assert.match(alert, /var\(--danger-text\)/);
});

test('source lines keep a fixed order and readable labels', () => {
  const lines = catalogSourceLines({
    success: true,
    sources: {
      vndb: { count: 31902, updated_at: null },
      extra: { count: null, updated_at: null },
      lc: { count: 9445, updated_at: null },
      f95: { count: 27990, updated_at: '2026-10-27T05:00:00Z' },
    },
  });
  assert.deepEqual(lines.map((line) => line.label), ['F95Zone', 'LewdCorner', 'VNDB', 'extra']);
  assert.equal(lines[1].count, (9445).toLocaleString());
  assert.equal(lines[2].updated, 'never');
  assert.equal(lines[3].count, '—');
  assert.equal(formatCatalogTime('not a date'), 'not a date');
});

test('the new catalog sources follow the older ones with their labels', () => {
  const lines = catalogSourceLines({
    success: true,
    sources: {
      animesharing: { count: 1, updated_at: null },
      steam: { count: 2, updated_at: null },
      f95: { count: 3, updated_at: null },
      itch: { count: 4, updated_at: null },
    },
  });
  assert.deepEqual(lines.map((line) => line.label), ['F95Zone', 'Steam', 'itch.io', 'Anime-Sharing']);
});

test('catalogOptionalSummary follows the switch, the package and its binding', () => {
  const base = { success: true, enabled: true, installed: true };
  assert.equal(catalogOptionalSummary(null), '');
  assert.equal(catalogOptionalSummary({ success: false, error: 'x' }), '');
  assert.equal(catalogOptionalSummary({ ...base, enabled: false }), 'Turn on the game catalog to use optional data.');
  assert.equal(catalogOptionalSummary(base), 'Off. wLib downloads no optional data.');
  const on = { enabled: true, packages: {} };
  assert.equal(catalogOptionalSummary({ ...base, optional: on }), 'Not downloaded yet.');
  assert.equal(catalogOptionalSummary({ ...base, checking: true, optional: on }), 'Downloading optional data…');
  const gallery = { size: 3_407_872, rows: 4120, active: true };
  const active = { ...base, optional: { enabled: true, packages: { gallery } } };
  assert.match(catalogOptionalSummary(active), /^Image links for 4[,.\u202f\u00a0]?120 listings, /);
  assert.equal(catalogOptionalBytes(active), 3_407_872);
  const single = { ...base, optional: { enabled: true, packages: { gallery: { ...gallery, rows: 1 } } } };
  assert.match(catalogOptionalSummary(single), /^Image links for 1 listing, /);
  const stale = { ...base, optional: { enabled: true, packages: { gallery: { ...gallery, active: false } } } };
  assert.equal(catalogOptionalSummary(stale), 'Waiting for data that matches the installed catalog.');
  assert.equal(catalogOptionalBytes(null), 0);
  // VNDB release evidence is a second package; both sizes count.
  const releases = { size: 1_048_576, rows: 2, active: true };
  const both = { ...base, optional: { enabled: true, packages: { gallery, releases } } };
  assert.match(catalogOptionalSummary(both), /^Image links for 4[,.\u202f\u00a0]?120 listings; VNDB releases for 2 visual novels, /);
  assert.equal(catalogOptionalBytes(both), 3_407_872 + 1_048_576);
  const onlyReleases = { ...base, optional: { enabled: true, packages: { releases: { ...releases, rows: 1 } } } };
  assert.match(catalogOptionalSummary(onlyReleases), /^VNDB releases for 1 visual novel, /);
});
