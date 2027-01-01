// SPDX-License-Identifier: GPL-3.0-or-later
import { useLanguage } from '../i18n/index.ts';
import { NO_TAGS_FILTER } from './libraryGames.ts';
import { strict as assert } from 'node:assert';
import { test } from 'node:test';
import {
  activeFilterChips,
  emptyFilterSet,
  filterSetHasRules,
  gameMatchesFilterSet,
  removeFilterValue,
  type FilterableGame,
  type LibraryFilterSet,
} from './libraryFilters.ts';

const baseGame = (overrides: Partial<FilterableGame> = {}): FilterableGame => ({
  exe_path: '/games/alpha/game.sh',
  is_favorite: 0,
  version: '1.0',
  latest_version: '1.0',
  skipped_version: '',
  last_played_version: '1.0',
  finished_version: '',
  last_played: null,
  play_status: 'Playing',
  status: '',
  f95_url: 'https://f95zone.to/threads/alpha.123/',
  lc_url: '',
  links: [],
  thread_completed: 0,
  thread_onhold: 0,
  thread_abandoned: 0,
  rating: '4.6 (200 reviews)',
  rating_count: 200,
  engine: "Ren'Py",
  tags: 'sandbox, romance',
  developer: 'DevA',
  language: 'English',
  ...overrides,
});

const withRules = (overrides: Partial<LibraryFilterSet>): LibraryFilterSet => ({
  ...emptyFilterSet(),
  ...overrides,
});

test('builds named chips for every filter and removes a single value', () => {
  const chips = activeFilterChips({ statuses: ['playing'], ownership: 'owned', install: 'not_installed', sources: ['f95'], engines: ["Ren'Py"], tags: ['sandbox', 'romance'], collection: 'Favorites', statusLabels: { playing: 'Playing' }, sourceLabels: { f95: 'F95Zone' } });
  assert.deepEqual(chips.map(c => c.label), ['Status: Playing', 'Ownership: Owned', 'Install state: Not installed', 'Source: F95Zone', "Engine: Ren'Py", 'Tag: sandbox', 'Tag: romance', 'Quick filter: Favorites']);
  assert.deepEqual(removeFilterValue(['sandbox', 'romance'], 'sandbox'), ['romance']);
  assert.deepEqual(activeFilterChips({ statuses: [], ownership: '', install: '', sources: [], engines: [], tags: [], collection: 'All', statusLabels: {}, sourceLabels: {} }), []);
});

test('a chip whose title is a question in another language has no colon after it', () => {
  useLanguage('tr', { 'library.filter.ownership': 'Sende var mı?' });
  try {
    const [chip] = activeFilterChips({ statuses: [], ownership: 'owned', install: '', sources: [], engines: [], tags: [], collection: 'All', statusLabels: {}, sourceLabels: {} });
    assert.equal(chip?.label, 'Sende var mı? Owned');
  } finally {
    useLanguage('en', {});
  }
});

test('excluded values get "Excluded" chips after their included group', () => {
  const chips = activeFilterChips({
    statuses: [], install: '', sources: ['f95'], engines: ["Ren'Py"], tags: ['3dcg'], collection: 'All',
    excludedSources: ['dlsite'], excludedEngines: ['RPGM'], excludedTags: ['netorare'],
    statusLabels: {}, sourceLabels: { f95: 'F95Zone', dlsite: 'DLsite' },
  });
  assert.deepEqual(chips.map(c => c.label), ['Source: F95Zone', 'Excluded source: DLsite', "Engine: Ren'Py", 'Excluded engine: RPGM', 'Tag: 3dcg', 'Excluded tag: netorare']);
  assert.deepEqual(chips.map(c => c.key), ['source:f95', 'source:not:dlsite', "engine:Ren'Py", 'engine:not:RPGM', 'tag:3dcg', 'tag:not:netorare']);
  assert.deepEqual(chips.map(c => c.excluded), [false, true, false, true, false, true]);
  // Exclusions alone still make chips.
  const only = activeFilterChips({ statuses: [], install: '', sources: [], engines: [], tags: [], collection: 'All', excludedTags: ['netorare'], statusLabels: {}, sourceLabels: {} });
  assert.deepEqual(only.map(c => c.label), ['Excluded tag: netorare']);
});

test('thread state chips follow install state and name the state', () => {
  const chips = activeFilterChips({ statuses: [], install: 'installed', threadStates: ['finished', 'onhold'], sources: [], engines: [], tags: [], collection: 'All', statusLabels: {}, sourceLabels: {} });
  assert.deepEqual(chips.map(c => c.label), ['Install state: Installed', 'Thread state: Completed', 'Thread state: On hold']);
  assert.deepEqual(chips.map(c => c.key), ['install:installed', 'thread:finished', 'thread:onhold']);
});

test('rating chip shows adjusted Rating step after install state', () => {
  const chips = activeFilterChips({ statuses: [], install: 'installed', minRating: '4.0', threadStates: ['finished'], sources: [], engines: [], tags: [], collection: 'All', statusLabels: {}, sourceLabels: {} });
  assert.deepEqual(chips.map(c => c.label), ['Install state: Installed', 'Rating (adj.): 4.0+', 'Thread state: Completed']);
  assert.deepEqual(chips.map(c => c.key), ['install:installed', 'rating:4.0', 'thread:finished']);
  assert.equal(chips[1]?.kind, 'rating');
  assert.equal(chips[1]?.value, '4.0');
  assert.equal(chips[1]?.excluded, false);
});

test('empty filter set has no rules and matches every game', () => {
  const empty = emptyFilterSet();
  assert.equal(filterSetHasRules(empty), false);
  assert.equal(gameMatchesFilterSet(baseGame(), empty), true);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '', rating: '', rating_count: null, engine: '', tags: '', f95_url: '' }), empty), true);
});

test('gameMatchesFilterSet evaluates every filter kind and exclusion', () => {
  // Quick filters.
  assert.equal(gameMatchesFilterSet(baseGame({ is_favorite: 1 }), withRules({ filterCollection: 'Favorites' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ is_favorite: 0 }), withRules({ filterCollection: 'Favorites' })), false);
  const off = withRules({ filterCollection: "Update checks off" });
  assert.equal(gameMatchesFilterSet(baseGame(), off), false);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: "", update_checks_off: true }), off), true);
  assert.equal(gameMatchesFilterSet(baseGame({ version: '1.0', latest_version: '2.0' }), withRules({ filterCollection: 'Updates available' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ version: '2.0', latest_version: '2.0' }), withRules({ filterCollection: 'Updates available' })), false);
  assert.equal(gameMatchesFilterSet(baseGame({ version: '2.0', last_played_version: '1.0' }), withRules({ filterCollection: 'Unplayed update' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ version: '2.0', finished_version: '1.0' }), withRules({ filterCollection: 'New since finished' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ last_played: '2026-01-01T00:00:00Z' }), withRules({ filterCollection: 'Recently played' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ last_played: null }), withRules({ filterCollection: 'Recently played' })), false);

  // Thread state.
  assert.equal(gameMatchesFilterSet(baseGame({ thread_completed: 1 }), withRules({ filterThreadStates: ['finished'] })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ thread_completed: 0 }), withRules({ filterThreadStates: ['finished'] })), false);
  assert.equal(gameMatchesFilterSet(baseGame(), withRules({ filterThreadStates: ['ongoing'] })), true);

  // Source issues (any-of matching and combination with source filter).
  const ryuuBetter = baseGame({
    f95_url: '',
    links: [{ source: 'ryuugames', id: '42', url: 'https://www.ryuugames.com/?p=42' }],
    source_issues: ['better_source'],
  });
  const f95Gone = baseGame({ source_issues: ['source_gone'] });
  const ryuuOff = baseGame({
    f95_url: '',
    links: [{ source: 'ryuugames', id: '43', url: 'https://www.ryuugames.com/?p=43' }],
    source_issues: ['source_off'],
  });
  const healthy = baseGame({ source_issues: undefined });
  assert.equal(gameMatchesFilterSet(f95Gone, withRules({ filterSourceIssues: ['source_gone'] })), true);
  assert.equal(gameMatchesFilterSet(healthy, withRules({ filterSourceIssues: ['source_gone'] })), false);
  assert.equal(gameMatchesFilterSet(ryuuBetter, withRules({ filterSourceIssues: ['better_source', 'source_off'] })), true);
  assert.equal(gameMatchesFilterSet(ryuuOff, withRules({ filterSourceIssues: ['better_source', 'source_off'] })), true);
  assert.equal(gameMatchesFilterSet(f95Gone, withRules({ filterSourceIssues: ['better_source', 'source_off'] })), false);
  assert.equal(
    gameMatchesFilterSet(ryuuBetter, withRules({ filterSourceIssues: ['better_source'], filterSources: ['ryuugames'] })),
    true,
  );
  assert.equal(
    gameMatchesFilterSet(ryuuBetter, withRules({ filterSourceIssues: ['better_source'], filterSources: ['f95'] })),
    false,
  );

  // Play status (case-insensitive).
  assert.equal(gameMatchesFilterSet(baseGame({ play_status: 'Playing' }), withRules({ filterStatuses: ['playing'] })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ play_status: 'Completed' }), withRules({ filterStatuses: ['Playing'] })), false);

  // Ownership and install state are independent.
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '/a/b.exe', ownership: 'owned' }), withRules({ filterOwnership: 'owned' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '', ownership: 'owned' }), withRules({ filterOwnership: 'owned', filterInstallState: 'not_installed' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '', ownership: 'wishlist' }), withRules({ filterOwnership: 'wishlist' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '/a/b.exe', ownership: 'wishlist' }), withRules({ filterOwnership: 'wishlist', filterInstallState: 'installed' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '', ownership: 'unknown' }), withRules({ filterOwnership: 'unknown' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '/a/b.exe', ownership: 'owned' }), withRules({ filterInstallState: 'installed' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '', ownership: 'owned' }), withRules({ filterInstallState: 'installed' })), false);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '', ownership: 'owned' }), withRules({ filterInstallState: 'not_installed' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ exe_path: '/a/b.exe', ownership: 'wishlist' }), withRules({ filterInstallState: 'not_installed' })), false);

  // Rating step.
  assert.equal(gameMatchesFilterSet(baseGame({ rating: '4.6', rating_count: 200 }), withRules({ filterMinRating: '4.0' })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ rating: '3.2', rating_count: 200 }), withRules({ filterMinRating: '4.0' })), false);

  // Sources (included and excluded).
  assert.equal(gameMatchesFilterSet(baseGame({ f95_url: 'https://f95zone.to/threads/a.1/' }), withRules({ filterSources: ['f95'] })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ f95_url: 'https://f95zone.to/threads/a.1/' }), withRules({ filterExcludedSources: ['f95'] })), false);

  // Engines (included, excluded, unknown engine matches nothing).
  assert.equal(gameMatchesFilterSet(baseGame({ engine: "Ren'Py" }), withRules({ filterEngines: ["Ren'Py"] })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ engine: "Ren'Py" }), withRules({ filterEngines: ['Wolf RPG'] })), false);
  assert.equal(gameMatchesFilterSet(baseGame({ engine: 'RPGM' }), withRules({ filterExcludedEngines: ['RPGM'] })), false);

  // Tags (included and excluded).
  assert.equal(gameMatchesFilterSet(baseGame({ tags: 'sandbox, romance' }), withRules({ filterTags: ['Sandbox'] })), true);
  assert.equal(gameMatchesFilterSet(baseGame({ tags: 'sandbox, netorare' }), withRules({ filterExcludedTags: ['netorare'] })), false);

  // filterSetHasRules detects any single active rule, including exclusions alone.
  assert.equal(filterSetHasRules(withRules({ filterCollection: 'Favorites' })), true);
  assert.equal(filterSetHasRules(withRules({ filterStatuses: ['Playing'] })), true);
  assert.equal(filterSetHasRules(withRules({ filterOwnership: 'owned' })), true);
  assert.equal(filterSetHasRules(withRules({ filterInstallState: 'installed' })), true);
  assert.equal(filterSetHasRules(withRules({ filterInstallState: 'not_installed' })), true);
  assert.equal(filterSetHasRules(withRules({ filterMinRating: '4.0' })), true);
  assert.equal(filterSetHasRules(withRules({ filterThreadStates: ['finished'] })), true);
  assert.equal(filterSetHasRules(withRules({ filterSourceIssues: ['source_gone'] })), true);
  assert.equal(filterSetHasRules(withRules({ filterSources: ['f95'] })), true);
  assert.equal(filterSetHasRules(withRules({ filterEngines: ["Ren'Py"] })), true);
  assert.equal(filterSetHasRules(withRules({ filterTags: ['sandbox'] })), true);
  assert.equal(filterSetHasRules(withRules({ filterExcludedSources: ['dlsite'] })), true);
  assert.equal(filterSetHasRules(withRules({ filterExcludedEngines: ['RPGM'] })), true);
  assert.equal(filterSetHasRules(withRules({ filterExcludedTags: ['netorare'] })), true);
});

test('filterTagMatch and filterSourceMatch defaults, rules detection, matching, and chip labels', () => {
  const empty = emptyFilterSet();
  assert.equal(empty.filterTagMatch, 'all');
  assert.equal(empty.filterSourceMatch, 'any');

  // Match choices alone do not count as active rules.
  assert.equal(filterSetHasRules(withRules({ filterTagMatch: 'any' })), false);
  assert.equal(filterSetHasRules(withRules({ filterSourceMatch: 'all' })), false);
  assert.equal(filterSetHasRules(withRules({ filterTagMatch: 'any', filterSourceMatch: 'all' })), false);

  // Tag match passes through to matchesTagFilter.
  const oneTag = baseGame({ tags: '3dcg' });
  const twoTags = baseGame({ tags: '3dcg, sandbox' });
  assert.equal(gameMatchesFilterSet(oneTag, withRules({ filterTags: ['3dcg', 'sandbox'], filterTagMatch: 'all' })), false);
  assert.equal(gameMatchesFilterSet(oneTag, withRules({ filterTags: ['3dcg', 'sandbox'], filterTagMatch: 'any' })), true);
  assert.equal(gameMatchesFilterSet(twoTags, withRules({ filterTags: ['3dcg', 'sandbox'], filterTagMatch: 'all' })), true);

  // Source match passes through to matchesSourceFilter.
  const f95Only = baseGame({ f95_url: 'https://f95zone.to/threads/a.1/', lc_url: '' });
  const f95AndLc = baseGame({ f95_url: 'https://f95zone.to/threads/a.1/', lc_url: 'https://lewdcorner.com/threads/1/' });
  assert.equal(gameMatchesFilterSet(f95Only, withRules({ filterSources: ['f95', 'lc'], filterSourceMatch: 'any' })), true);
  assert.equal(gameMatchesFilterSet(f95Only, withRules({ filterSources: ['f95', 'lc'], filterSourceMatch: 'all' })), false);
  assert.equal(gameMatchesFilterSet(f95AndLc, withRules({ filterSources: ['f95', 'lc'], filterSourceMatch: 'all' })), true);

  // "Any of" labels for included tags and sources; excludes stay "Excluded ...".
  const anyChips = activeFilterChips({
    statuses: [], install: '', sources: ['f95', 'lc'], engines: [], tags: ['3dcg', 'sandbox'], collection: 'All',
    excludedSources: ['dlsite'], excludedTags: ['netorare'],
    tagMatch: 'any', sourceMatch: 'any',
    statusLabels: {}, sourceLabels: { f95: 'F95Zone', lc: 'LewdCorner', dlsite: 'DLsite' },
  });
  assert.deepEqual(anyChips.map(c => c.label), [
    'Any source: F95Zone',
    'Any source: LewdCorner',
    'Excluded source: DLsite',
    'Any tag: 3dcg',
    'Any tag: sandbox',
    'Excluded tag: netorare',
  ]);

  const allChips = activeFilterChips({
    statuses: [], install: '', sources: ['f95'], engines: [], tags: ['3dcg'], collection: 'All',
    tagMatch: 'all', sourceMatch: 'all',
    statusLabels: {}, sourceLabels: { f95: 'F95Zone' },
  });
  assert.deepEqual(allChips.map(c => c.label), ['Source: F95Zone', 'Tag: 3dcg']);
});

test('No tags chips display a label and keep the filter value for removal', () => {
  const input = {
    statuses: [], ownership: '', install: '', sources: [], engines: [],
    tags: [NO_TAGS_FILTER], collection: 'All', statusLabels: {}, sourceLabels: {},
  };
  const [chip] = activeFilterChips(input);
  assert.equal(chip.label, 'Tag: No tags');
  assert.deepEqual(removeFilterValue(input.tags, chip.value), []);
  assert.equal(activeFilterChips({ ...input, tagMatch: 'any' })[0].label, 'Any tag: No tags');
  assert.equal(activeFilterChips({ ...input, tags: [], excludedTags: input.tags })[0].label, 'Excluded tag: No tags');
});
