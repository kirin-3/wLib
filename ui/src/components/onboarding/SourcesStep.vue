<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref } from "vue";
import { IconInfoCircle, IconWorld } from "@tabler/icons-vue";
import { api } from "../../services/api";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useOnboarding } from "../../composables/useOnboarding";
import { loadSitesOff } from "../../composables/useSitesOff";
import { confirmAction } from "../../utils/confirm";
import { PROVIDER_ORDER } from "../../utils/gameSources";
import { F95_OFF_CONFIRM, siteSwitches, withSiteOn } from "../../utils/sourceSites";
import SettingRow from "../settings/SettingRow.vue";
import StepShell from "./StepShell.vue";

const onboarding = useOnboarding();
const sites = computed(() => siteSwitches(onboarding.providers.value));
const lcOn = computed(() => !onboarding.sitesOff.value.includes("lc"));

// One save status per site row, so "Saved" shows on the switch that changed.
const siteStatus: Record<string, ReturnType<typeof useSaveStatus>> = Object.fromEntries(
  PROVIDER_ORDER.map((id) => [id, useSaveStatus()]),
);
const statusOf = (id: string) => siteStatus[id] ?? siteStatus.f95!;
const siteSaving = ref(false);

const onSite = async (site: string, event: Event) => {
  const input = event.target as HTMLInputElement;
  const on = input.checked;
  if (!on && site === "f95" && !(await confirmAction({ ...F95_OFF_CONFIRM }))) {
    input.checked = true;
    return;
  }
  const next = withSiteOn(onboarding.sitesOff.value, site, on);
  siteSaving.value = true;
  const ok = await statusOf(site).run(async () => {
    const result = await api.saveSettings({ sources_off: next });
    if (!result?.success) throw new Error(result?.error || "Could not save the site setting.");
  });
  if (ok) {
    onboarding.setSitesOff(next);
    // The effective choices can differ from the shared setup list.
    await loadSitesOff(true);
  } else {
    input.checked = !on;
  }
  siteSaving.value = false;
};

const lcStatus = useSaveStatus();
const lcSaving = ref(false);
const onLcToggle = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  lcSaving.value = true;
  const ok = await lcStatus.run(async () => {
    const result = await api.saveSettings({ lc_enabled: next });
    if (!result?.success) {
      throw new Error(result?.error || "Could not save the LewdCorner setting.");
    }
  });
  if (ok) {
    onboarding.setLcEnabled(next);
  } else {
    input.checked = !next;
  }
  lcSaving.value = false;
};
</script>

<template>
  <StepShell
    :icon="IconWorld"
    title="Sources"
    lead="Choose the sites wLib reads for versions, details and downloads. You can change this later in Settings → Sources."
  >
    <section class="step-card" aria-label="Sites">
      <SettingRow
        v-for="(site, index) in sites"
        :key="site.id"
        :label="site.label"
        :label-id="`onboarding-site-${site.id}-label`"
        :control-id="`onboarding-site-${site.id}`"
        :help="site.help"
        layout="inline"
        :data-testid="`onboarding-site-${site.id}`"
        :save-state="statusOf(site.id).state.value"
        :save-error="statusOf(site.id).error.value"
      >
        <label class="relative inline-flex items-center cursor-pointer shrink-0">
          <input
            :id="`onboarding-site-${site.id}`"
            type="checkbox"
            role="switch"
            :aria-labelledby="`onboarding-site-${site.id}-label`"
            :checked="!onboarding.sitesOff.value.includes(site.id)"
            :disabled="siteSaving"
            class="sr-only peer"
            :data-controller-primary="index === 0 ? '' : undefined"
            @change="onSite(site.id, $event)"
          />
          <div class="ui-toggle"></div>
        </label>
      </SettingRow>
    </section>

    <section class="step-card">
      <SettingRow
        label="Find LewdCorner threads"
        control-id="onboarding-lc-enabled"
        help-id="onboarding-lc-help"
        :help="lcOn
          ? 'Find LewdCorner threads for your games in the catalog and show the LewdCorner thread field. Games that already have an LC thread use it either way. If you have LC Plus, the paid LewdCorner tier, you can set it up later in Settings → Sources.'
          : 'Turn on LewdCorner above to use this.'"
        layout="inline"
        :save-state="lcStatus.state.value"
        :save-error="lcStatus.error.value"
      >
        <label class="relative inline-flex items-center cursor-pointer shrink-0">
          <input
            id="onboarding-lc-enabled"
            type="checkbox"
            role="switch"
            :checked="onboarding.lcEnabled.value"
            :disabled="lcSaving || !lcOn"
            class="sr-only peer"
            aria-describedby="onboarding-lc-help"
            @change="onLcToggle"
          />
          <div class="ui-toggle"></div>
        </label>
      </SettingRow>
    </section>

    <div
      v-if="!onboarding.catalogEnabled.value && lcOn"
      class="catalog-off-note"
      role="status"
      data-testid="lc-catalog-off-note"
    >
      <IconInfoCircle class="w-4 h-4 shrink-0 mt-0.5 note-icon" aria-hidden="true" />
      <p>
        The game catalog is turned off, so wLib cannot fill in LewdCorner threads
        from the catalog. You can still add LewdCorner threads by hand.
      </p>
    </div>
  </StepShell>
</template>

<style scoped>
.step-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 0.75rem;
  padding: 1rem 1.125rem;
}

.step-card :deep(.setting-row.ui-card-row:first-child) {
  border-top: 0;
  padding-top: 0;
  margin-top: 0;
}

.catalog-off-note {
  display: flex;
  align-items: flex-start;
  gap: 0.625rem;
  padding: 0.875rem 1rem;
  border-radius: 0.75rem;
  background: var(--bg-raised);
  border: 1px solid var(--border-hover);
  font-size: 0.8125rem;
  line-height: 1.5;
  color: var(--text-primary);
}

.note-icon {
  color: var(--brand-text);
}





</style>
