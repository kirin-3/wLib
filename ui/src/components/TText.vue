<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- A text from locales/ with emphasis or a link inside. `<time>…</time>` in the text
     shows through the slot "time", which gets what stands between as `text`. The
     translation is cut first and the values go in afterwards, so a value is never read
     as emphasis. Everything is plain text: a part without a slot shows as it is written. -->
<script setup lang="ts">
import { computed } from "vue";
import { fillText, rawText, type TextName, type Values } from "../i18n";

const props = withDefaults(defineProps<{ name: TextName; values?: Values }>(), { values: () => ({}) });
const slots = defineSlots<Record<string, (part: { text: string }) => unknown>>();

const parts = computed(() => {
  const found: { slot: string; text: string }[] = [];
  const text = rawText(props.name);
  const fill = (part: string) => fillText(props.name, part, props.values);
  let end = 0;
  for (const match of text.matchAll(/<([a-z][a-z0-9_]*)>(.*?)<\/\1>/gs)) {
    const [whole, slot = "", inside = ""] = match;
    if (!slots[slot]) continue;
    found.push({ slot: "", text: fill(text.slice(end, match.index)) }, { slot, text: fill(inside) });
    end = match.index + whole.length;
  }
  found.push({ slot: "", text: fill(text.slice(end)) });
  return found;
});
</script>

<template><template v-for="(part, index) in parts" :key="index"><slot v-if="part.slot" :name="part.slot" :text="part.text" /><template v-else>{{ part.text }}</template></template></template>
