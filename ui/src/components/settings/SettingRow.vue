<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- One Settings row: a label, help text, the control and a save status.
     "inline" puts the control on the right of the text; "stacked" puts it under
     the text (paths, lists), with optional header actions on the right.
     The status slot keeps its width, so "Saving…" and "Saved" never move the
     control. A save error shows as a line under the control, with "Try again",
     and marks the field as invalid. The root is the row itself, so settings
     search can tag and hide it like any other row.
     The row links its help (and the save error) to the control with control-id;
     a row without one makes a named group of its controls and describes that. -->
<script setup lang="ts">
import { computed, inject, onMounted, onUpdated, useAttrs, useId, useSlots, useTemplateRef, watch } from "vue";
import { IconCheck } from "@tabler/icons-vue";
import type { FieldSaveState } from "../../composables/useFieldAutosave";
import type { SaveRetry } from "../../composables/useSaveStatus";
import { t } from "../../i18n";
import { editIdList, splitHelp } from "../../utils/helpText";
import { rowScopeMark } from "../../utils/settingsScope";
import { settingsGroupTitle, settingsVisibleRows } from "../../utils/settingsVisibility";
import SaveErrorLine from "../SaveErrorLine.vue";
import SettingsScopeMark from "./SettingsScopeMark.vue";

const props = withDefaults(defineProps<{
  label?: string;
  help?: string;
  /** The id of the control. The label then becomes a <label for>; without it the label is a heading. */
  controlId?: string;
  labelId?: string;
  /** Only to point at the help from somewhere else: the row links its own control. */
  helpId?: string;
  layout?: "inline" | "stacked";
  /** Set (also to "idle") to show the save status for this row. */
  saveState?: FieldSaveState;
  saveError?: string;
  /** Repeats the failed save ("Try again"); from useSaveStatus or useFieldAutosave. */
  saveRetry?: SaveRetry | undefined;
}>(), {
  label: "",
  help: "",
  layout: "inline",
  saveError: "",
});

const hasStatus = computed(() => props.saveState !== undefined);
// Section titles are h3 and group titles h4, so a row title is one level under its parent.
const headingTag = inject(settingsGroupTitle, null) ? "h5" : "h4";
// Only on the Settings page, and only when the row differs from its group or section.
const attrs = useAttrs();
const onSettingsPage = !!inject(settingsVisibleRows, null);
const scope = computed(() => (onSettingsPage ? rowScopeMark(String(attrs["data-settings-row"] ?? "")) : null));

const slots = useSlots();
const uid = useId();
const ids = computed(() => {
  const base = props.controlId ?? uid;
  return { label: props.labelId ?? `${base}-label`, help: props.helpId ?? `${base}-help`, error: `${base}-save-error` }; // i18n-ignore: ids of elements
});
// Long help: the control is described by the main sentences, the rest is only on the page.
const helpParts = computed(() => splitHelp(props.help));

/** The controls of a row without control-id: one group with the row's name and help. */
const group = computed(() => (props.controlId || !(props.help || slots.help) ? {}
  : { role: "group", "aria-labelledby": ids.value.label, "aria-describedby": ids.value.help }));

// A failed save that runs again keeps its line, so "Try again" keeps the focus.
const failing = computed(() => props.saveState === "error" || (props.saveState === "saving" && !!props.saveError));
// The control comes from a slot, so the row marks it: the field that was used last, else the row's own control.
const FIELDS = "input, select, textarea";
const row = useTemplateRef<HTMLElement>("row");
let lastField: HTMLElement | null = null;
let marked: HTMLElement | null = null;
let failed: HTMLElement | null = null;
const rememberField = (event: FocusEvent) => {
  if (event.target instanceof HTMLElement && event.target.matches(FIELDS)) lastField = event.target;
};
const setIds = (field: HTMLElement, add: string[], remove: string[]) => {
  const old = field.getAttribute("aria-describedby");
  const list = editIdList(old, add, remove);
  if (list && list !== old) field.setAttribute("aria-describedby", list);
  else if (!list && old !== null) field.removeAttribute("aria-describedby");
};
watch(failing, (value) => {
  if (value) {
    const field = lastField?.isConnected ? lastField
      : (props.controlId ? document.getElementById(props.controlId) : null) ?? row.value?.querySelector<HTMLElement>(FIELDS);
    if (!field) return;
    failed = field;
    setIds(field, [ids.value.error], []);
    // A row that binds aria-invalid itself keeps its own mark.
    if (field.getAttribute("aria-invalid") === "true") return;
    field.setAttribute("aria-invalid", "true");
    marked = field;
  } else {
    if (failed) setIds(failed, [], [ids.value.error]);
    marked?.removeAttribute("aria-invalid");
    failed = marked = null;
  }
}, { flush: "post", immediate: true });

// The slot may bind its own aria-describedby (an error or a warning), and Vue writes that value again when it
// changes. So the row adds its ids after each render and never removes the ids of others.
const linkHelp = () => {
  const control = props.controlId ? document.getElementById(props.controlId) : null;
  if (!control || !row.value?.contains(control)) return;
  setIds(control, [...(props.help || slots.help ? [ids.value.help] : []), ...(failed === control ? [ids.value.error] : [])], [ids.value.help]);
};
onMounted(linkHelp);
onUpdated(linkHelp);
</script>

<template>
  <div ref="row" class="setting-row ui-card-row" :class="`setting-row--${layout}`" :data-save-state="saveState" @focusin="rememberField">
    <div class="setting-row-head">
      <div class="setting-row-text">
        <div class="setting-row-title">
          <label v-if="controlId" :id="ids.label" :for="controlId" class="setting-row-label"><slot name="label">{{ label }}</slot></label>
          <component :is="headingTag" v-else :id="ids.label" class="setting-row-label"><slot name="label">{{ label }}</slot></component>
          <SettingsScopeMark v-if="scope" :scope="scope" />
        </div>
        <p v-if="$slots.help" :id="ids.help" class="setting-row-help"><slot name="help" /></p>
        <p v-else-if="help" class="setting-row-help"><span :id="ids.help">{{ helpParts[0] }}</span>{{ helpParts[1] }}</p>
      </div>
      <div v-if="hasStatus || layout === 'inline' || $slots.actions" class="setting-row-aside" :class="{ 'setting-row-aside--status': layout === 'stacked' && !$slots.actions }">
        <span v-if="hasStatus" class="save-status save-status-slot" :class="{ 'save-status--saved': saveState === 'saved' }" role="status">
          <span v-if="saveState === 'saving'">{{ t("frame.save.saving") }}</span>
          <span v-else-if="saveState === 'saved'" class="inline-flex items-center gap-1"><IconCheck class="w-3.5 h-3.5" aria-hidden="true" />{{ t("frame.save.saved") }}</span>
        </span>
        <div v-if="layout === 'inline'" class="setting-row-control" v-bind="group"><slot /></div>
        <slot name="actions" />
      </div>
    </div>
    <div v-if="layout === 'stacked' && $slots.default" class="setting-row-body" v-bind="group"><slot /></div>
    <SaveErrorLine v-if="failing" :id="ids.error" class="setting-row-error" :subject="label" :error="saveError" :saving="saveState === 'saving'" :retry="saveRetry" />
    <div v-if="$slots.after" class="setting-row-after"><slot name="after" /></div>
  </div>
</template>

<style scoped>
.setting-row-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  column-gap: 1rem;
  row-gap: 0.75rem;
}
.setting-row--stacked .setting-row-head { align-items: flex-start; }
/* The text takes the free width; the control wraps under it only when less than 16rem is left. */
.setting-row-text { flex: 1 1 16rem; min-width: 0; }
.setting-row-title { display: flex; flex-wrap: wrap; align-items: center; gap: 0.125rem 0.5rem; }
.setting-row-label {
  display: block;
  font-size: 0.875rem;
  line-height: 1.25rem;
  font-weight: 500;
  color: var(--text-primary);
}
.setting-row-help {
  margin-top: 0.25rem;
  font-size: 0.75rem;
  line-height: 1rem;
  color: var(--text-muted);
}
/* The status and the control stay on one line, so an empty status slot never takes a line of its own. The control
   wraps inside its own box. */
.setting-row-aside {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: flex-end;
  gap: 0.75rem;
  margin-left: auto;
}
.setting-row-aside > * { flex-shrink: 0; max-width: 100%; }
.setting-row-aside > .setting-row-control { flex-shrink: 1; }
.setting-row-aside > .save-status-slot:empty { width: 4.25rem; min-width: 0; flex-shrink: 1000; }
/* Only a status, in a stacked row: it stands at the end of the title line, and the help keeps the full width. */
.setting-row-head:has(> .setting-row-aside--status) { position: relative; }
.setting-row-head:has(> .setting-row-aside--status) .setting-row-title { padding-inline-end: 4.75rem; }
.setting-row-aside--status { position: absolute; top: 0.125rem; right: 0; }
.setting-row-control { min-width: 0; display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 0.5rem; }
.setting-row-body { margin-top: 0.75rem; }
.setting-row-body:empty { display: none; }
.setting-row-error { margin-top: 0.5rem; }
.setting-row-after { margin-top: 0.75rem; }
</style>
