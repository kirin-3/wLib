// SPDX-License-Identifier: GPL-3.0-or-later
import type { GameRecord } from '../services/api.ts';
import {
  gameOwnership,
  hasAvailableUpdate,
  hasNewSinceFinished,
  hasUnplayedUpdate,
  isInstalled,
  matchesEngineFilter,
  matchesMinRatingFilter,
  matchesSourceFilter,
  matchesTagFilter,
  tagFilterLabel,
  matchesThreadStateFilter,
  OWNERSHIP_LABELS,
  type GameOwnership,
  type SourceMatch,
  type TagMatch,
} from './libraryGames.ts';

export type { SourceMatch, TagMatch } from './libraryGames.ts';
import {
  SOURCE_ISSUE_FILTER_LABELS,
  THREAD_STATE_FILTER_LABELS,
  type FilterCollection,
  type FilterInstallState,
  type FilterMinRating,
  type FilterOwnership,
  type SourceIssueFilter,
  type ThreadStateFilter,
} from './libraryViewState.ts';
import { normalizePlayStatus } from './playStatus.ts';
import { matchesSeriesFilter, seriesFilterLabel } from './series.ts';

export interface LibraryFilterSet {
  filterCollection: FilterCollection;
  filterStatuses: string[];
  filterOwnership: FilterOwnership;
  filterInstallState: FilterInstallState;
  filterMinRating: FilterMinRating;
  filterThreadStates: ThreadStateFilter[];
  filterSourceIssues: SourceIssueFilter[];
  filterSources: string[];
  filterEngines: string[];
  filterTags: string[];
  filterExcludedSources: string[];
  filterExcludedEngines: string[];
  filterExcludedTags: string[];
  filterSeries: string[];
  filterExcludedSeries: string[];
  filterTagMatch: TagMatch;
  filterSourceMatch: SourceMatch;
}

export function emptyFilterSet(): LibraryFilterSet {
  return {
    filterCollection: 'All',
    filterStatuses: [],
    filterOwnership: '',
    filterInstallState: '',
    filterMinRating: '',
    filterThreadStates: [],
    filterSourceIssues: [],
    filterSources: [],
    filterEngines: [],
    filterTags: [],
    filterExcludedSources: [],
    filterExcludedEngines: [],
    filterExcludedTags: [],
    filterSeries: [],
    filterExcludedSeries: [],
    filterTagMatch: 'all',
    filterSourceMatch: 'any',
  };
}

export type FilterableGame = Pick<
  GameRecord,
  | 'exe_path'
  | 'ownership'
  | 'is_favorite'
  | 'version'
  | 'latest_version'
  | 'skipped_version'
  | 'last_played_version'
  | 'finished_version'
  | 'synced_version'
  | 'last_played'
  | 'play_status'
  | 'update_checks_off'
  | 'status'
  | 'f95_url'
  | 'lc_url'
  | 'links'
  | 'source_issues'
  | 'thread_completed'
  | 'thread_onhold'
  | 'thread_abandoned'
  | 'rating'
  | 'rating_count'
  | 'engine'
  | 'tags'
  | 'developer'
  | 'language'
  | 'series'
>;

export function filterSetHasRules(set: LibraryFilterSet): boolean {
  return (
    set.filterCollection !== 'All' ||
    set.filterStatuses.length > 0 ||
    set.filterOwnership !== '' ||
    set.filterInstallState !== '' ||
    set.filterMinRating !== '' ||
    set.filterThreadStates.length > 0 ||
    set.filterSourceIssues.length > 0 ||
    set.filterSources.length > 0 ||
    set.filterEngines.length > 0 ||
    set.filterTags.length > 0 ||
    set.filterExcludedSources.length > 0 ||
    set.filterExcludedEngines.length > 0 ||
    set.filterExcludedTags.length > 0 ||
    set.filterSeries.length > 0 ||
    set.filterExcludedSeries.length > 0
  );
}

export function gameMatchesFilterSet(game: FilterableGame, set: LibraryFilterSet): boolean {
  switch (set.filterCollection) {
    case 'Favorites':
      if (!game.is_favorite) return false;
      break;
    case 'Update checks off':
      if (!game.update_checks_off) return false;
      break;
    case 'Updates available':
      if (!hasAvailableUpdate(game)) return false;
      break;
    case 'Unplayed update':
      if (!hasUnplayedUpdate(game)) return false;
      break;
    case 'New since finished':
      if (!hasNewSinceFinished(game)) return false;
      break;
    case 'Recently played':
      if (!game.last_played) return false;
      break;
    case 'All':
      break;
  }
  if (set.filterThreadStates.length && !matchesThreadStateFilter(game, set.filterThreadStates)) {
    return false;
  }
  if (set.filterSourceIssues.length) {
    const issues = game.source_issues ?? [];
    if (!set.filterSourceIssues.some(issue => issues.includes(issue))) {
      return false;
    }
  }
  if (set.filterStatuses.length) {
    const gameStatus = normalizePlayStatus(game.play_status, game.status).toLowerCase();
    if (!set.filterStatuses.some(status => status.toLowerCase() === gameStatus)) {
      return false;
    }
  }
  if (set.filterOwnership && gameOwnership(game) !== set.filterOwnership) return false;
  if (set.filterInstallState === 'installed' && !isInstalled(game)) return false;
  if (set.filterInstallState === 'not_installed' && isInstalled(game)) return false;
  if (set.filterMinRating && !matchesMinRatingFilter(game, set.filterMinRating)) return false;
  if (!matchesSourceFilter(game, set.filterSources, set.filterExcludedSources, set.filterSourceMatch)) return false;
  if (!matchesEngineFilter(game, set.filterEngines, set.filterExcludedEngines)) return false;
  if (!matchesTagFilter(game, set.filterTags, set.filterExcludedTags, set.filterTagMatch)) return false;
  if (!matchesSeriesFilter(game, set.filterSeries, set.filterExcludedSeries)) return false;
  return true;
}

export type FilterKind = 'status' | 'ownership' | 'install' | 'rating' | 'thread' | 'sourceIssue' | 'source' | 'engine' | 'tag' | 'series' | 'collection';
// `excluded` marks an "Excluded ..." chip, so removing it clears the excluded value.
export interface FilterChip { kind: FilterKind; value: string; label: string; key: string; excluded: boolean }
export interface FilterChipInput {
  statuses: string[]; ownership?: string; install: string; minRating?: string; sources: string[]; engines: string[]; tags: string[]; collection: string;
  threadStates?: ThreadStateFilter[];
  sourceIssues?: SourceIssueFilter[];
  excludedSources?: string[]; excludedEngines?: string[]; excludedTags?: string[];
  series?: string[]; excludedSeries?: string[];
  tagMatch?: TagMatch; sourceMatch?: SourceMatch;
  statusLabels: Record<string, string>; sourceLabels: Record<string, string>;
}
export function activeFilterChips(input: FilterChipInput): FilterChip[] {
  const chips: FilterChip[] = [];
  const add = (kind: FilterKind, title: string, value: string, display = value) =>
    chips.push({ kind, value, label: `${title}: ${display}`, key: `${kind}:${value}`, excluded: false });
  const addNot = (kind: FilterKind, title: string, value: string, display = value) =>
    chips.push({ kind, value, label: `Excluded ${title.toLowerCase()}: ${display}`, key: `${kind}:not:${value}`, excluded: true });
  const sourceTitle = input.sourceMatch === 'any' ? 'Any source' : 'Source';
  const tagTitle = input.tagMatch === 'any' ? 'Any tag' : 'Tag';
  for (const value of input.statuses) add('status', 'Status', value, input.statusLabels[value.toLowerCase()] || value);
  if (input.ownership) {
    const label = OWNERSHIP_LABELS[input.ownership as GameOwnership] || input.ownership;
    add('ownership', 'Ownership', input.ownership, label);
  }
  if (input.install) add('install', 'Install state', input.install, input.install === 'installed' ? 'Installed' : 'Not installed');
  if (input.minRating) add('rating', 'Rating (adj.)', input.minRating, `${input.minRating}+`);
  for (const value of input.threadStates ?? []) add('thread', 'Thread state', value, THREAD_STATE_FILTER_LABELS[value]);
  for (const value of input.sourceIssues ?? []) add('sourceIssue', 'Source issue', value, SOURCE_ISSUE_FILTER_LABELS[value]);
  for (const value of input.sources) add('source', sourceTitle, value, input.sourceLabels[value] || value);
  for (const value of input.excludedSources ?? []) addNot('source', 'Source', value, input.sourceLabels[value] || value);
  for (const value of input.engines) add('engine', 'Engine', value);
  for (const value of input.excludedEngines ?? []) addNot('engine', 'Engine', value);
  for (const value of input.tags) add('tag', tagTitle, value, tagFilterLabel(value));
  for (const value of input.excludedTags ?? []) addNot('tag', 'Tag', value, tagFilterLabel(value));
  for (const value of input.series ?? []) add('series', 'Series', value, seriesFilterLabel(value));
  for (const value of input.excludedSeries ?? []) addNot('series', 'Series', value, seriesFilterLabel(value));
  if (input.collection !== 'All') add('collection', 'Quick filter', input.collection);
  return chips;
}
export function removeFilterValue(values: string[], value: string): string[] {
  return values.filter(entry => entry.toLowerCase() !== value.toLowerCase());
}
