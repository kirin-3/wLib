<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconLink, IconX } from "@tabler/icons-vue";
import type { GameMatchCandidate, GameMatchMode, GameMatchResult, GameRecord } from "../services/api";
import {
  defaultSelection,
  candidateIdentities,
  formatCandidateLabel,
  formatMatchReasons,
  toggleSelection,
} from "../utils/gameMatch";
import { formatMatchEvidence } from "../utils/matchReview";
import { candidateBenefitText, migrationSkip } from "../utils/gameSources";
import MatchIdentityPicker from "./MatchIdentityPicker.vue";
import { useModalKeyboard } from "../utils/modalKeyboard";
import { useSitesOff } from "../composables/useSitesOff";
import { formatFixed, formatList, t, tCountPlain } from "../i18n";

export interface FindLinksReviewEntry {
  game: GameRecord;
  folder: string;
  result: GameMatchResult;
  allowLive?: boolean | undefined;
}

export type FindLinksReviewSelection =
  | {
      game: GameRecord;
      action: "apply";
      key: string;
      mode: GameMatchMode;
      allowLive: boolean;
      /** Identity keys to store; the rest stay catalog partners. */
      selected: string[];
    }
  | {
      game: GameRecord;
      action: "unlink";
      sites: ("f95" | "lc")[];
      allowLive: boolean;
    };

const UNLINK_PICK = "__unlink__";
const sitesOff = useSitesOff();

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{
  entries: FindLinksReviewEntry[];
  title?: string | undefined;
  submitLabel?: string | undefined;
  /** Background suggestions: show evidence, Not this game and Keep local only. */
  reviewMode?: boolean | undefined;
  description?: string | undefined;
  cancelLabel?: string | undefined;
}>();
const emit = defineEmits<{
  (event: "apply", selections: FindLinksReviewSelection[]): void;
  (event: "reject", game: GameRecord, key: string): void;
  (event: "exclude", game: GameRecord): void;
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
// Keep large reviews responsive and keep picks across pages.
const pageSize = 50;
const page = ref(0);
const pageCount = computed(() => props.reviewMode ? Math.max(1, Math.ceil(props.entries.length / pageSize)) : 1);
const shownEntries = computed(() => props.reviewMode
  ? props.entries.slice(page.value * pageSize, (page.value + 1) * pageSize)
  : props.entries);
const rowsPanel = useTemplateRef<HTMLElement>("rowsPanel");
watch(page, () => rowsPanel.value?.scrollTo?.(0, 0));
watch(pageCount, count => { page.value = Math.min(page.value, count - 1); });
const picks = ref<Record<number, string>>({});
// Selected identity keys of each game's picked candidate.
const identityPicks = ref<Record<number, string[]>>({});

const entryMode = (entry: FindLinksReviewEntry): GameMatchMode =>
  entry.result.mode === "replace" ? "replace" : "add";

const unlinkSitesFor = (entry: FindLinksReviewEntry): ("f95" | "lc")[] => {
  const removed = (entry.result.removed_sites ?? []).filter(
    (site): site is "f95" | "lc" => site === "f95" || site === "lc",
  );
  if (removed.length) return removed;
  const own: ("f95" | "lc")[] = [];
  if ((entry.game.f95_url || "").trim()) own.push("f95");
  if ((entry.game.lc_url || "").trim()) own.push("lc");
  return own;
};

const canUnlink = (entry: FindLinksReviewEntry): boolean =>
  (entry.allowLive === true || entryMode(entry) === "replace") && unlinkSitesFor(entry).length > 0;

const unlinkSitesLabel = (entry: FindLinksReviewEntry): string =>
  formatList(unlinkSitesFor(entry).map((site) => (site === "f95" ? "F95Zone" : "LewdCorner")));

const rowModeLabel = (entry: FindLinksReviewEntry): string => {
  if (picks.value[entry.game.id] === UNLINK_PICK) return t("add.find_links.unlink");
  return entryMode(entry) === "replace" ? t("add.find_links.replace") : t("add.find_links.add");
};

const skippedVersion = (game: GameRecord, cand: GameMatchCandidate): string =>
  migrationSkip(game, cand, picks.value[game.id] === cand.key
    ? identityPicks.value[game.id] ?? defaultSelection(cand)
    : defaultSelection(cand), sitesOff.value);

const resetPicks = () => {
  const next: Record<number, string> = {};
  for (const entry of props.entries) {
    // A replacement or a useful addition to a linked game starts picked;
    // the user still confirms it with Apply.
    const preselect = entryMode(entry) === "replace"
      || (entry.result.review_required === true && entry.result.match?.useful === true);
    if (
      preselect &&
      entry.result.status === "sure" &&
      entry.result.match &&
      !entry.result.match.conflict
    ) {
      next[entry.game.id] = entry.result.match.key;
    } else {
      next[entry.game.id] = "";
    }
  }
  picks.value = next;
  identityPicks.value = {};
  for (const entry of props.entries) {
    const key = next[entry.game.id];
    const cand = entry.result.candidates.find((c) => c.key === key);
    if (cand) identityPicks.value[entry.game.id] = defaultSelection(cand);
  }
};

const pickedCandidate = (entry: FindLinksReviewEntry): GameMatchCandidate | null =>
  entry.result.candidates.find((c) => c.key === picks.value[entry.game.id]) ?? null;

const toggleIdentity = (entry: FindLinksReviewEntry, key: string) => {
  const cand = pickedCandidate(entry);
  if (!cand) return;
  identityPicks.value = {
    ...identityPicks.value,
    [entry.game.id]: toggleSelection(cand, identityPicks.value[entry.game.id] ?? [], key),
  };
};

/** Sites the game has that a pick in this mode cannot replace. */
const lockedSites = (entry: FindLinksReviewEntry): string[] => {
  const own = [
    ...((entry.game.f95_url || "").trim() ? ["f95"] : []),
    ...((entry.game.lc_url || "").trim() ? ["lc"] : []),
    ...(entry.game.links ?? []).map((link) => link.source),
  ];
  if (entryMode(entry) !== "replace") return own;
  return own.filter((site) => site !== "f95" && site !== "lc");
};

const close = () => {
  isOpen.value = false;
};

useModalKeyboard(dialog, () => isOpen.value, close);

watch(
  () => isOpen.value,
  async (open) => {
    if (!open) return;
    page.value = 0;
    resetPicks();
    await nextTick();
    dialog.value?.focus();
  },
  { immediate: true },
);

// Rows can change while the dialog is open (a review rejection): keep the
// picks that still exist, so other rows keep their choices.
watch(
  () => props.entries,
  () => {
    if (!isOpen.value) return;
    const nextPicks: Record<number, string> = {};
    const nextIdentities: Record<number, string[]> = {};
    for (const entry of props.entries) {
      const id = entry.game.id;
      const pick = picks.value[id] ?? "";
      const stillThere =
        pick === UNLINK_PICK || entry.result.candidates.some((cand) => cand.key === pick && !cand.conflict);
      nextPicks[id] = stillThere ? pick : "";
      const identities = identityPicks.value[id];
      if (stillThere && identities) nextIdentities[id] = identities;
    }
    picks.value = nextPicks;
    identityPicks.value = nextIdentities;
  },
);

const chosenCount = computed(
  () => props.entries.filter(({ game }) =>
    picks.value[game.id] === UNLINK_PICK || Boolean(picks.value[game.id] && identityPicks.value[game.id]?.length),
  ).length,
);

const setPick = (gameId: number, key: string) => {
  picks.value = { ...picks.value, [gameId]: key };
  const entry = props.entries.find((item) => item.game.id === gameId);
  const cand = entry?.result.candidates.find((c) => c.key === key) ?? null;
  identityPicks.value = { ...identityPicks.value, [gameId]: defaultSelection(cand) };
};

const submit = () => {
  const selections: FindLinksReviewSelection[] = [];
  for (const entry of props.entries) {
    const pick = picks.value[entry.game.id] ?? "";
    if (!pick) continue;
    if (pick === UNLINK_PICK) {
      const sites = unlinkSitesFor(entry);
      if (!sites.length) continue;
      selections.push({
        game: entry.game,
        action: "unlink",
        sites,
        allowLive: !!entry.allowLive,
      });
      continue;
    }
    const candidate = entry.result.candidates.find((c) => c.key === pick);
    if (!candidate || candidate.conflict) continue;
    const selected = identityPicks.value[entry.game.id] ?? defaultSelection(candidate);
    if (!selected.length) continue;
    selections.push({
      game: entry.game,
      action: "apply",
      key: pick,
      mode: entryMode(entry),
      allowLive: !!entry.allowLive,
      selected,
    });
  }
  emit("apply", selections);
  close();
};
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="find-links-review-title"
        tabindex="-1"
        class="review-dialog w-full max-w-2xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
      >
        <div
          class="px-6 py-5 flex items-start justify-between gap-4"
          style="border-bottom: 1px solid var(--border)"
        >
          <div class="flex items-start gap-3 min-w-0">
            <span class="review-icon shrink-0" aria-hidden="true">
              <IconLink class="w-5 h-5" />
            </span>
            <div class="min-w-0">
              <h3 id="find-links-review-title" class="ui-dialog-title" style="color: var(--text-primary)">
                {{ title || t("add.find_links.review_source_links") }}
              </h3>
              <p class="mt-1 text-xs" style="color: var(--text-muted)">
                {{
                  description ||
                    t("add.find_links.pick_a_catalog_match")
                }}
              </p>
            </div>
          </div>
          <button
            type="button"
            :aria-label="t('common.button.close')"
            :title="t('add.find_links.close_esc')"
            class="review-close shrink-0 p-1 rounded-lg"
            @click="close"
          >
            <IconX class="w-5 h-5" />
          </button>
        </div>

        <nav v-if="pageCount > 1" :aria-label="t('add.find_links.suggested_matches_pages')" class="flex items-center justify-between gap-2 px-6 pt-3">
          <button type="button" class="ui-card-btn" :disabled="page === 0" @click="page--">{{ t("add.find_links.previous") }}</button>
          <span class="text-sm" aria-live="polite">{{ t("add.find_links.page", { value: page + 1, page_count: formatFixed(pageCount) }) }}</span>
          <button type="button" class="ui-card-btn" :disabled="page + 1 >= pageCount" @click="page++">{{ t("common.button.next") }}</button>
        </nav>
        <div ref="rowsPanel" class="px-6 py-4 overflow-y-auto flex-1 min-h-0 space-y-4">
          <fieldset
            v-for="entry in shownEntries"
            :key="entry.game.id"
            role="radiogroup"
            :aria-label="entry.game.title"
            class="review-group rounded-xl p-4 space-y-2"
            :data-review-game-id="entry.game.id"
            :data-review-mode="rowModeLabel(entry).toLowerCase()"
          >
            <legend class="sr-only">{{ entry.game.title }}</legend>
            <div class="flex items-start justify-between gap-2 min-w-0">
              <div class="min-w-0">
                <div class="text-sm font-semibold truncate" style="color: var(--text-primary)">
                  {{ entry.game.title }}
                </div>
                <div
                  v-if="entry.folder"
                  class="text-xs font-mono truncate"
                  style="color: var(--text-muted)"
                  :title="entry.folder"
                >
                  {{ entry.folder }}
                </div>
              </div>
              <button
                v-if="reviewMode"
                type="button"
                class="review-row-action shrink-0"
                data-review-exclude
                :title="t('add.find_links.do_not_suggest_catalog_matches')"
                @click="emit('exclude', entry.game)"
              >
                {{ t("add.find_links.keep_local_only") }}
              </button>
              <span
                v-else
                class="review-mode-tag shrink-0"
                :class="`review-mode-tag--${rowModeLabel(entry).toLowerCase()}`"
                data-review-mode-tag
              >
                {{ rowModeLabel(entry) }}
              </span>
            </div>

            <p
              v-if="entryMode(entry) === 'replace'"
              class="text-xs"
              style="color: var(--text-muted)"
            >
              {{ t("add.find_links.replacing_or_unlinking_clears_stored") }}
            </p>

            <div class="space-y-1.5 pt-1">
              <label class="review-option">
                <input
                  type="radio"
                  :name="`find-links-${entry.game.id}`"
                  value=""
                  :checked="(picks[entry.game.id] ?? '') === ''"
                  @change="setPick(entry.game.id, '')"
                />
                <span class="text-sm" style="color: var(--text-primary)">{{ t("add.find_links.none_of_these") }}</span>
              </label>

              <p
                v-if="!entry.result.candidates.length"
                class="text-xs pl-6"
                style="color: var(--text-muted)"
              >
                {{ t("add.find_links.no_catalog_matches_found") }}
              </p>

              <div
                v-for="cand in entry.result.candidates"
                :key="cand.key"
                class="flex items-start gap-2"
                :data-review-candidate="cand.key"
              >
              <label
                class="review-option flex-1 min-w-0"
                :class="{ 'review-option--disabled ui-choice-disabled': !!cand.conflict }"
              >
                <input
                  type="radio"
                  :name="`find-links-${entry.game.id}`"
                  :value="cand.key"
                  :disabled="!!cand.conflict"
                  :checked="picks[entry.game.id] === cand.key"
                  @change="setPick(entry.game.id, cand.key)"
                />
                <span class="min-w-0 flex-1">
                  <span class="block text-sm" style="color: var(--text-primary)">
                    {{ formatCandidateLabel(cand, { includeScore: true }) }}
                  </span>
                  <span
                    v-if="(entry.game.version || '').trim() || (cand.version || '').trim()"
                    class="block text-xs review-versions"
                  >
                    {{ t("add.find_links.versions", { installed: (entry.game.version || "").trim() || t("add.find_links.no_version"), catalog: (cand.version || "").trim() || t("add.find_links.unknown_version") }) }}
                    <span
                      v-if="skippedVersion(entry.game, cand)"
                      class="review-version-skip"
                    >
                      {{ t("add.find_links.will_be_skipped", { skipped_version: skippedVersion(entry.game, cand) }) }}
                    </span>
                  </span>
                  <span
                    v-if="reviewMode && formatMatchEvidence(cand.evidence)"
                    class="block text-xs review-versions"
                    data-review-evidence
                  >
                    {{ formatMatchEvidence(cand.evidence) }}
                  </span>
                  <span
                    v-if="candidateBenefitText(cand)"
                    class="block text-xs review-versions"
                    data-review-benefits
                  >
                    {{ candidateBenefitText(cand) }}
                  </span>
                  <span v-if="cand.conflict" class="block text-xs review-conflict">
                    {{ t("add.find_links.already_in_your_library", { title: cand.conflict.title }) }}
                  </span>
                </span>
              </label>
              <button
                v-if="reviewMode"
                type="button"
                class="review-row-action shrink-0 mt-1"
                data-review-reject
                :aria-label="t('add.find_links.not_this_game', { title: cand.title })"
                :title="t('add.find_links.never_suggest_this_catalog_game')"
                @click="emit('reject', entry.game, cand.key)"
              >
                {{ t("add.find_links.not_this_game_button") }}
              </button>
              </div>
              <MatchIdentityPicker
                v-if="pickedCandidate(entry) && !pickedCandidate(entry)!.conflict"
                class="pl-7"
                :identities="candidateIdentities(pickedCandidate(entry)!)"
                :selected="identityPicks[entry.game.id] ?? []"
                :locked-sites="lockedSites(entry)"
                @toggle="toggleIdentity(entry, $event)"
              />
              <p
                v-if="entry.result.status === 'unsure' && entry.result.reasons?.length"
                class="text-xs"
                style="color: var(--text-muted)"
                data-match-reasons
              >
                {{ formatMatchReasons(entry.result.reasons) }}
              </p>

              <label v-if="canUnlink(entry)" class="review-option">
                <input
                  type="radio"
                  :name="`find-links-${entry.game.id}`"
                  :value="UNLINK_PICK"
                  :checked="picks[entry.game.id] === UNLINK_PICK"
                  @change="setPick(entry.game.id, UNLINK_PICK)"
                />
                <span class="min-w-0 flex-1">
                  <span class="block text-sm" style="color: var(--text-primary)">
                    {{ t("add.find_links.unlink_only") }}
                  </span>
                  <span class="block text-xs" style="color: var(--text-muted)">
                    {{ t("add.find_links.remove_the_thread_and_keep", { unlink_sites: unlinkSitesLabel(entry) }) }}
                  </span>
                </span>
              </label>
            </div>
          </fieldset>
        </div>

        <div
          class="px-6 py-4 flex items-center justify-between gap-3"
          style="border-top: 1px solid var(--border); background: var(--bg-inset)"
        >
          <span class="text-xs" style="color: var(--text-muted)">
            {{ reviewMode && chosenCount > 500 ? tCountPlain("add.find_links.too_many_selected", chosenCount) : tCountPlain("add.find_links.selected", chosenCount) }}
          </span>
          <div class="flex items-center gap-3">
            <button
              type="button"
              class="px-4 py-2 rounded-lg text-sm font-medium review-cancel"
              data-review-cancel
              @click="close"
            >
              {{ cancelLabel || t("common.button.cancel") }}
            </button>
            <button
              type="button"
              class="ui-btn-solid px-5 py-2 rounded-lg text-sm font-bold"
              style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)"
              :disabled="reviewMode && (!chosenCount || chosenCount > 500)"
              @click="submit"
            >
              {{ submitLabel || t("add.find_links.apply_selected") }}
            </button>
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.review-dialog {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}

.review-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.25rem;
  height: 2.25rem;
  border-radius: var(--radius-xl);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  color: var(--brand);
}

.review-close {
  color: var(--text-muted);
}
.review-close:hover {
  color: var(--text-primary);
}
.review-close:focus-visible,
.review-cancel:focus-visible,
.ui-btn-solid:focus-visible,
.review-option input:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.review-group {
  background: var(--bg-raised);
  border: 1px solid var(--border);
}

.review-mode-tag {
  display: inline-flex;
  align-items: center;
  padding: 0.125rem 0.5rem;
  border-radius: var(--radius-full);
  font-size: 0.75rem;
  font-weight: 600;
  line-height: 1.4;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-secondary);
}

.review-mode-tag--replace {
  background: var(--warning-bg, var(--bg-surface));
  color: var(--warning-text, var(--text-primary));
  border-color: var(--warning-border, var(--border));
}

.review-mode-tag--unlink {
  background: var(--danger-bg, var(--bg-surface));
  color: var(--danger-text, var(--text-primary));
  border-color: var(--danger-border, var(--border));
}

.review-option {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.35rem 0.5rem;
  border-radius: var(--radius-lg);
  cursor: pointer;
}
.review-option:hover:not(.review-option--disabled) {
  background: var(--bg-overlay);
}
.review-option input {
  margin-top: 0.2rem;
  flex-shrink: 0;
}

.review-versions {
  color: var(--text-muted);
}

.review-version-skip {
  color: var(--warning-text, var(--text-primary));
  font-weight: 600;
}

.review-conflict {
  color: var(--warning-text, var(--text-muted));
}

.review-cancel {
  box-shadow: inset 0 0 0 var(--button-border-width) var(--quiet-button-border, transparent);
  color: var(--text-secondary);
}

.review-row-action {
  padding: 0.2rem 0.55rem;
  border-radius: var(--radius-lg);
  font-size: 0.75rem;
  font-weight: 600;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-secondary);
}
.review-row-action:hover {
  color: var(--text-primary);
  background: var(--bg-overlay);
}
.review-row-action:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.review-cancel:hover {
  background: var(--quiet-button-hover-bg, transparent);
  box-shadow: inset 0 0 0 var(--button-border-width) var(--button-hover-border, transparent);
  color: var(--button-hover-text, var(--text-primary));
}
</style>
