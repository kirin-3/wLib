<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The last failure of a site, under its switch. When the user can fix it, it is
     a warning with a button that opens the right place; else it is a quiet note. -->
<script setup lang="ts">
import { useRouter } from "vue-router";
import { IconAlertTriangle } from "@tabler/icons-vue";
import { t } from "../../i18n";
import { api } from "../../services/api";
import type { SiteHealthStatusLine } from "../../utils/sourceHealth";
import { errorReason, notifyError } from "../../utils/toast";

const props = defineProps<{ line: SiteHealthStatusLine }>();
const router = useRouter();

const fix = async () => {
  const action = props.line.action;
  if (!action) return;
  if ("route" in action) { void router.push(action.route); return; }
  try {
    const result = await api.openInBrowser(action.url);
    if (result && result.success === false) throw new Error(result.error || t("settings.site_health.could_not_open_the_browser"));
  } catch (error) {
    notifyError(errorReason(error), t("settings.site_health.could_not_open_the_site"));
  }
};
</script>

<template>
  <p class="text-xs flex items-start gap-1.5" :style="{ color: line.action ? 'var(--warning-text)' : 'var(--text-muted)' }">
    <IconAlertTriangle v-if="line.action" class="w-3.5 h-3.5 shrink-0 mt-px" aria-hidden="true" />
    <span class="min-w-0">
      {{ line.message }}
      <span v-if="line.timeLabel" class="tabular-nums">({{ line.timeLabel }})</span>
      <button v-if="line.action" type="button" class="ui-card-btn ui-card-btn--link ui-card-btn--inline ml-1.5" @click="fix">{{ line.action.label }}</button>
    </span>
  </p>
</template>
