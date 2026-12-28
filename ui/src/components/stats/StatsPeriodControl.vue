<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Month, Year or All time, and the steps back and forward. -->
<script setup lang="ts">
import { computed, useId } from "vue";
import { IconChevronLeft, IconChevronRight } from "@tabler/icons-vue";
import { t } from "../../i18n";
import type { StatsPeriodKind } from "../../services/api";
import { periodText, steppedPeriod, type ShownPeriod } from "../../utils/playStats";
import { onRadioGroupKeydown } from "../../utils/radioGroup";

const props = defineProps<{ period: ShownPeriod; firstMonth: string; today: string }>();
const emit = defineEmits<{ kind: [kind: StatsPeriodKind]; step: [period: ShownPeriod] }>();

const KINDS: readonly { id: StatsPeriodKind; label: string }[] = [
  { id: "month", label: t("stats.period.month") }, { id: "year", label: t("stats.period.year") }, { id: "all", label: t("stats.period.all") },
];
const textId = useId();
const earlier = computed(() => steppedPeriod(props.period, -1, props.firstMonth, props.today));
const later = computed(() => steppedPeriod(props.period, 1, props.firstMonth, props.today));
const step = (target: ShownPeriod | null) => { if (target) emit("step", target); };
</script>

<template>
  <div class="stats-period" data-testid="stats-period">
    <div class="stats-kinds" role="radiogroup" :aria-label="t('stats.period.label')" @keydown="onRadioGroupKeydown">
      <button
        v-for="kind in KINDS" :key="kind.id" type="button" role="radio" class="stats-kind"
        :data-controller-primary="period.kind === kind.id || undefined"
        :aria-checked="period.kind === kind.id" :tabindex="period.kind === kind.id ? 0 : -1" :data-stats-kind="kind.id"
        @click="emit('kind', kind.id)"
      >{{ kind.label }}</button>
    </div>
    <!-- The buttons stay focusable at the ends (aria-disabled), so a keyboard user keeps the place. -->
    <div v-if="period.kind !== 'all'" class="stats-steps" role="group" :aria-label="period.kind === 'month' ? t('stats.period.choose_month') : t('stats.period.choose_year')">
      <button type="button" class="ui-card-btn stats-step" :aria-label="period.kind === 'month' ? t('stats.period.earlier_month') : t('stats.period.earlier_year')"
        :aria-describedby="textId" :aria-disabled="!earlier || undefined" data-stats-step="-1" @click="step(earlier)">
        <IconChevronLeft class="w-4 h-4" aria-hidden="true" />
      </button>
      <span :id="textId" class="stats-period-text" aria-live="polite" data-testid="stats-period-text">{{ periodText(period) }}</span>
      <button type="button" class="ui-card-btn stats-step" :aria-label="period.kind === 'month' ? t('stats.period.later_month') : t('stats.period.later_year')"
        :aria-describedby="textId" :aria-disabled="!later || undefined" data-stats-step="1" @click="step(later)">
        <IconChevronRight class="w-4 h-4" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.stats-period { display: flex; flex-wrap: wrap; align-items: center; gap: 0.75rem 1.25rem; min-height: 2.5rem; }
.stats-kinds { display: inline-flex; padding: 0.1875rem; gap: 0.125rem; border: 1px solid var(--border); border-radius: var(--radius-chip); background: var(--bg-inset); }
.stats-kind { padding: 0.375rem 0.875rem; border-radius: var(--radius-md); color: var(--text-secondary); font-size: 0.875rem; font-weight: 500; transition: background-color var(--motion-fast) ease, color var(--motion-fast) ease; }
.stats-kind:hover { color: var(--text-primary); }
.stats-kind[aria-checked="true"] { background: var(--segment-selected-bg, var(--bg-surface)); color: var(--segment-selected-text, var(--text-primary)); font-weight: 600; box-shadow: inset 0 0 0 1px var(--segment-selected-border, var(--border-control)); }
.stats-steps { display: inline-flex; align-items: center; gap: 0.5rem; }
.stats-step { padding-inline: 0.5rem; }
/* The longest month name fits, so the buttons do not move from month to month. */
.stats-period-text { min-width: 9.5rem; color: var(--text-primary); font-weight: 600; text-align: center; }
</style>
