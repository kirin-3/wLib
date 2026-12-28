<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Game Detail's Series and Position fields. Each saves on blur, like every
// other Game Detail field, and shows its save state next to it.
import { ref, useId, watch } from "vue";
import FieldSaveFeedback from "../FieldSaveFeedback.vue";
import { useFieldAutosave } from "../../composables/useFieldAutosave";
import { t } from "../../i18n";
import { api, type GameRecord } from "../../services/api";
import { SERIES_NAME_MAX, SERIES_ORDER_MAX, seriesNameError, seriesOrderError } from "../../utils/series";

const props = defineProps<{
  game: GameRecord;
  /** Series names in the library, for suggestions. */
  suggestions: readonly string[];
}>();

const id = useId();
const series = ref(props.game.series || "");
const position = ref(props.game.series_order || "");

const saveField = async (field: "series" | "series_order", value: string): Promise<string> => {
  const result = await api.updateGame(props.game.id, { [field]: value.trim() });
  if (!result.success) throw new Error(result.error || t("library.series.could_not_save"));
  return value.trim();
};

const seriesSave = useFieldAutosave({
  value: series,
  validate: (value) => seriesNameError(value) || undefined,
  save: (value) => saveField("series", value),
});
const positionSave = useFieldAutosave({
  value: position,
  validate: (value) => seriesOrderError(value) || undefined,
  save: (value) => saveField("series_order", value),
});

// Another game, or a change from elsewhere (bulk, rename, sync), replaces the
// values unless the user is typing in the field.
const focused = ref<"" | "series" | "position">("");
watch(
  () => [props.game.id, props.game.series || "", props.game.series_order || ""] as const,
  ([, nextSeries, nextPosition], previous) => {
    const otherGame = previous?.[0] !== props.game.id;
    if (otherGame || focused.value !== "series") {
      series.value = nextSeries;
      seriesSave.resetSaved(nextSeries);
    }
    if (otherGame || focused.value !== "position") {
      position.value = nextPosition;
      positionSave.resetSaved(nextPosition);
    }
  },
);
</script>

<template>
  <div class="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_9rem]" data-testid="game-series-fields">
    <div class="min-w-0">
      <label :for="`${id}-series`" class="settings-field-label mb-1">{{ t("library.series.series") }}</label>
      <input
        :id="`${id}-series`"
        v-model="series"
        type="text"
        class="settings-input w-full"
        :maxlength="SERIES_NAME_MAX + 20"
        :list="`${id}-series-names`"
        :placeholder="t('library.series.no_series')"
        autocomplete="off"
        :aria-invalid="seriesSave.state.value === 'error' ? 'true' : undefined"
        @focus="focused = 'series'"
        @blur="focused = ''; void seriesSave.commit()"
        @keydown.enter.prevent="void seriesSave.commit()"
      />
      <datalist :id="`${id}-series-names`">
        <option v-for="name in suggestions" :key="name" :value="name" />
      </datalist>
      <FieldSaveFeedback :state="seriesSave.state.value" :error="seriesSave.error.value" :retry="seriesSave.retry.value" />
    </div>
    <div class="min-w-0">
      <label :for="`${id}-position`" class="settings-field-label mb-1">{{ t("library.series.position") }}</label>
      <input
        :id="`${id}-position`"
        v-model="position"
        type="text"
        class="settings-input w-full"
        :maxlength="SERIES_ORDER_MAX + 10"
        :placeholder="t('library.series.1_2_side_story')"
        autocomplete="off"
        :aria-invalid="positionSave.state.value === 'error' ? 'true' : undefined"
        @focus="focused = 'position'"
        @blur="focused = ''; void positionSave.commit()"
        @keydown.enter.prevent="void positionSave.commit()"
      />
      <FieldSaveFeedback :state="positionSave.state.value" :error="positionSave.error.value" :retry="positionSave.retry.value" />
    </div>
  </div>
</template>
