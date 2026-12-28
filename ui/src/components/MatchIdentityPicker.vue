<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed } from "vue";
import { t } from "../i18n";
import type { GameMatchIdentity } from "../services/api";
import { MATCH_SITE_LABELS } from "../utils/gameMatch";

// The identities a match can save. Selected ones are saved; the others stay
// catalog partners (shown, never saved unless the user selects them).
const props = defineProps<{
  identities: readonly GameMatchIdentity[];
  selected: readonly string[];
  /** Sites the game already has: their identities are shown but cannot be chosen. */
  lockedSites?: readonly string[] | undefined;
}>();

const emit = defineEmits<{ toggle: [key: string] }>();

const items = computed(() =>
  props.identities.map((identity) => ({
    ...identity,
    label: `${MATCH_SITE_LABELS[identity.site] ?? identity.site} ${identity.id}`,
    chosen: props.selected.includes(identity.key),
    locked: (props.lockedSites ?? []).includes(identity.site),
  })),
);
</script>

<template>
  <div v-if="items.length" class="identity-picker" role="group" :aria-label="t('add.match.links_to_save')" data-match-identities>
    <button
      v-for="item in items"
      :key="item.key"
      type="button"
      class="identity-chip"
      :class="{ 'is-chosen': item.chosen }"
      :aria-pressed="item.chosen"
      :disabled="item.locked"
      :title="item.locked ? t('add.match.game_already_has_a_link') : item.chosen ? t('add.match.saved_with_the_game') : t('add.match.catalog_partner_not_saved')"
      :data-identity="item.key"
      @click="emit('toggle', item.key)"
    >
      <span class="truncate">{{ item.label }}</span>
      <span class="identity-state">{{ item.locked ? t("add.match.kept") : item.chosen ? t("add.match.save") : t("add.match.partner") }}</span>
    </button>
  </div>
</template>

<style scoped>
.identity-picker {
  display: flex;
  flex-wrap: wrap;
  gap: 0.25rem;
}

.identity-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  max-width: 100%;
  padding: 0.1rem 0.45rem;
  border-radius: var(--radius-md);
  border: 1px dashed var(--border-hover);
  background: transparent;
  color: var(--text-muted);
  font-size: 0.75rem;
}

.identity-chip:hover:not(:disabled) {
  color: var(--text-primary);
  border-color: var(--text-muted);
}

.identity-chip.is-chosen {
  border-style: solid;
  border-color: var(--brand);
  color: var(--text-primary);
  background: var(--bg-surface);
}

.identity-chip:disabled {
  opacity: 0.6;
  cursor: default;
}

.identity-chip:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}

.identity-state {
  font-size: 0.75rem;
  text-transform: lowercase;
  opacity: 0.8;
}
</style>
