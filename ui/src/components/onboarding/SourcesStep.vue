<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Information sources: the catalog, all eight sites with Find LewdCorner
     threads, the device override and Local only, the same settings as
     Settings → Sources. Each switch saves at once; Next and Skip wait for
     the saves (utils/onboarding.ts trackSave). -->
<script setup lang="ts">
import { computed } from "vue";
import { IconCheck, IconMinus, IconShieldCheck, IconWorld } from "@tabler/icons-vue";
import { api, type SettingsPayload } from "../../services/api";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { repeatChange } from "../../utils/saveError";
import { useOnboarding } from "../../composables/useOnboarding";
import { setNetworkPolicy } from "../../composables/useSitesOff";
import { t } from "../../i18n";
import { confirmAction } from "../../utils/confirm";
import { PROVIDER_ORDER } from "../../utils/gameSources";
import { F95_OFF_CONFIRM, siteSwitches, withSiteOn } from "../../utils/sourceSites";
import {
  CATALOG_SENDS,
  catalogStepCopy,
  lcThreadsState,
  sitesScope,
} from "../../utils/onboarding";
import SettingRow from "../settings/SettingRow.vue";
import SettingsScopeMark from "../settings/SettingsScopeMark.vue";
import StepShell from "./StepShell.vue";

const onboarding = useOnboarding();

const sites = computed(() => siteSwitches(onboarding.providers.value));
const scope = computed(() => sitesScope(onboarding.overrideEnabled.value));
const effectiveOff = computed(() => onboarding.effectiveSitesOff());
const lcThreads = computed(() =>
  lcThreadsState(!effectiveOff.value.includes("lc"), onboarding.catalogEnabled.value),
);
const catalogCopy = computed(() =>
  catalogStepCopy(onboarding.catalogEnabled.value, onboarding.catalogInstalled.value),
);

const syncUiPolicy = () => {
  setNetworkPolicy({ sitesOff: onboarding.effectiveSitesOff(), localOnly: onboarding.localOnly.value });
};

const save = async (payload: SettingsPayload, fallback: string): Promise<void> => {
  const result = await api.saveSettings(payload);
  if (!result?.success) throw new Error(result?.error || fallback);
};

// One save status per control, so "Saved" shows next to the switch that changed.
const catalogStatus = useSaveStatus();
const lcStatus = useSaveStatus();
const overrideStatus = useSaveStatus();
const localOnlyStatus = useSaveStatus();
const siteStatus: Record<string, ReturnType<typeof useSaveStatus>> = Object.fromEntries(
  PROVIDER_ORDER.map((id) => [id, useSaveStatus()]),
);
const siteStatusOf = (id: string) => siteStatus[id] ?? siteStatus.f95!;
// Run one switch change: save, then apply it, or put the switch back.
const change = (label: string, run: () => Promise<boolean>): Promise<boolean> =>
  onboarding.trackSave(label, run);

const onCatalog = (event: Event) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  const again = repeatChange(event, onCatalog);
  return change(t("setup.sources.game_catalog"), async () => {
    const ok = await catalogStatus.run(() => save({ catalog_enabled: next }, t("setup.sources.could_not_save_the_catalog")), again);
    if (ok) {
      onboarding.catalogEnabled.value = next;
      // Turning the catalog off deletes the local copy.
      if (!next) onboarding.catalogInstalled.value = false;
    } else {
      input.checked = onboarding.catalogEnabled.value;
    }
    return ok;
  });
};

const siteOn = (id: string) => !effectiveOff.value.includes(id);

const onSite = async (site: string, label: string, event: Event, confirmed = false) => {
  const input = event.target as HTMLInputElement;
  const on = input.checked;
  if (!on && !confirmed && site === "f95" && !(await confirmAction({ ...F95_OFF_CONFIRM }))) {
    input.checked = true;
    return;
  }
  const again = repeatChange(event, (e) => onSite(site, label, e, true));
  const device = onboarding.overrideEnabled.value;
  await change(device ? t("setup.sources.on_this_device", { label }) : label, async () => {
    const list = device ? onboarding.sitesOffOverride : onboarding.sitesOff;
    const next = withSiteOn(list.value, site, on);
    const ok = await siteStatusOf(site).run(() =>
      save(device ? { sources_off_override: next } : { sources_off: next }, t("setup.sources.could_not_save_the_site")),
      again,
    );
    if (ok) {
      list.value = next;
      syncUiPolicy();
    } else {
      input.checked = siteOn(site);
    }
    return ok;
  });
};

const onLcThreads = (event: Event) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  const again = repeatChange(event, onLcThreads);
  return change(t("setup.sources.find_lewdcorner_threads"), async () => {
    const ok = await lcStatus.run(() => save({ lc_enabled: next }, t("setup.sources.could_not_save_the_lewdcorner")), again);
    if (ok) onboarding.lcEnabled.value = next;
    else input.checked = onboarding.lcEnabled.value;
    return ok;
  });
};

const onOverride = (event: Event) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  const again = repeatChange(event, onOverride);
  return change(t("setup.sources.use_different_sites"), async () => {
    const ok = await overrideStatus.run(() =>
      save({ sources_override_enabled: next }, t("setup.sources.could_not_save_the_device")),
      again,
    );
    if (ok) {
      onboarding.overrideEnabled.value = next;
      syncUiPolicy();
    } else {
      input.checked = onboarding.overrideEnabled.value;
    }
    return ok;
  });
};

const onLocalOnly = (event: Event) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  const again = repeatChange(event, onLocalOnly);
  return change(t("setup.sources.local_only"), async () => {
    const ok = await localOnlyStatus.run(() => save({ local_only: next }, t("setup.sources.could_not_save_local_only")), again);
    if (ok) {
      onboarding.localOnly.value = next;
      syncUiPolicy();
    } else {
      input.checked = onboarding.localOnly.value;
    }
    return ok;
  });
};

</script>

<template>
  <StepShell
    :icon="IconWorld"
    :title="t('setup.sources.information_sources')"
    :lead="t('setup.sources.choose_where_wlib_gets_game')"
  >
    <!-- Game catalog -->
    <section class="step-card" aria-labelledby="onboarding-catalog-heading" data-testid="onboarding-catalog-section">
      <div class="step-card-head">
        <h3 id="onboarding-catalog-heading" class="step-card-title">{{ t("setup.sources.game_catalog_title") }}</h3>
        <SettingsScopeMark scope="device" data-testid="onboarding-scope-catalog" />
      </div>
      <SettingRow
        :label="t('setup.sources.download_the_game_catalog')"
        label-id="onboarding-catalog-enabled-label"
        control-id="onboarding-catalog-enabled"
        help-id="onboarding-catalog-help"
        :help="catalogCopy.help"
        layout="inline"
        :save-state="catalogStatus.state.value"
        :save-error="catalogStatus.error.value" :save-retry="catalogStatus.retry.value"
      >
        <label class="relative inline-flex items-center cursor-pointer shrink-0">
          <input
            id="onboarding-catalog-enabled"
            type="checkbox"
            role="switch"
            :checked="onboarding.catalogEnabled.value"
            :disabled="onboarding.busy.value || catalogStatus.state.value === 'saving'"
            class="sr-only peer"
            aria-labelledby="onboarding-catalog-enabled-label"
            aria-describedby="onboarding-catalog-help"
            data-controller-primary
            @change="onCatalog"
          />
          <div class="ui-toggle"></div>
        </label>
      </SettingRow>
      <div class="explain-grid">
        <div
          class="explain-card"
          :class="{ 'explain-card--off': catalogCopy.tone === 'muted' }"
          data-testid="catalog-benefits"
          :data-catalog-tone="catalogCopy.tone"
        >
          <p class="explain-heading">{{ catalogCopy.heading }}</p>
          <ul class="explain-list">
            <li v-for="item in catalogCopy.items" :key="item">
              <component
                :is="catalogCopy.tone === 'brand' ? IconCheck : IconMinus"
                class="w-3.5 h-3.5 shrink-0 mt-0.5"
                aria-hidden="true"
              />
              <span>{{ item }}</span>
            </li>
          </ul>
        </div>
        <div class="explain-card">
          <p class="explain-heading">{{ t("setup.sources.what_wlib_sends") }}</p>
          <ul class="explain-list">
            <li v-for="item in CATALOG_SENDS" :key="item">
              <IconShieldCheck class="w-3.5 h-3.5 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{{ item }}</span>
            </li>
          </ul>
        </div>
      </div>
    </section>

    <!-- Sites -->
    <section class="step-card" aria-labelledby="onboarding-sites-heading" data-testid="onboarding-sites-section">
      <div class="step-card-head">
        <h3 id="onboarding-sites-heading" class="step-card-title">{{ t("setup.sources.sites") }}</h3>
        <SettingsScopeMark :scope="scope" data-testid="onboarding-scope-sites" />
      </div>
      <template v-for="site in sites" :key="site.id">
        <SettingRow
          :label="site.label"
          :label-id="`onboarding-site-${site.id}-label`"
          :control-id="`onboarding-site-${site.id}`"
          :help-id="`onboarding-site-${site.id}-help`"
          :help="site.help"
          layout="inline"
          :data-testid="`onboarding-site-${site.id}`"
          :save-state="siteStatusOf(site.id).state.value"
          :save-error="siteStatusOf(site.id).error.value" :save-retry="siteStatusOf(site.id).retry.value"
        >
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              :id="`onboarding-site-${site.id}`"
              type="checkbox"
              role="switch"
              :aria-labelledby="`onboarding-site-${site.id}-label`"
              :aria-describedby="`onboarding-site-${site.id}-help`"
              :checked="siteOn(site.id)"
              :disabled="onboarding.busy.value || overrideStatus.state.value === 'saving' || siteStatusOf(site.id).state.value === 'saving'"
              class="sr-only peer"
              @change="onSite(site.id, site.label, $event)"
            />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>
        <!-- Find LewdCorner threads sits under LewdCorner and depends on it alone. -->
        <SettingRow
          v-if="site.id === 'lc'"
          class="sub-row"
          :label="t('setup.sources.find_lewdcorner_threads')"
          label-id="onboarding-lc-enabled-label"
          control-id="onboarding-lc-enabled"
          help-id="onboarding-lc-help"
          layout="inline"
          data-testid="onboarding-lc-threads"
          :save-state="lcStatus.state.value"
          :save-error="lcStatus.error.value" :save-retry="lcStatus.retry.value"
        >
          <template #help>
            {{ lcThreads.help }}
            <span v-if="onboarding.overrideEnabled.value">{{ t("setup.sources.this_choice_applies_to_all") }}</span>
            <span v-if="lcThreads.catalogNote" class="block mt-1" data-testid="lc-catalog-off-note">{{ lcThreads.catalogNote }}</span>
          </template>
          <label class="relative inline-flex items-center cursor-pointer shrink-0">
            <input
              id="onboarding-lc-enabled"
              type="checkbox"
              role="switch"
              :checked="onboarding.lcEnabled.value"
              :disabled="onboarding.busy.value || lcThreads.disabled || lcStatus.state.value === 'saving'"
              class="sr-only peer"
              aria-labelledby="onboarding-lc-enabled-label"
              aria-describedby="onboarding-lc-help"
              @change="onLcThreads"
            />
            <div class="ui-toggle"></div>
          </label>
        </SettingRow>
      </template>
    </section>

    <!-- This device -->
    <section class="step-card" aria-labelledby="onboarding-device-heading" data-testid="onboarding-device-section">
      <div class="step-card-head">
        <h3 id="onboarding-device-heading" class="step-card-title">{{ t("setup.sources.network") }}</h3>
        <SettingsScopeMark scope="device" data-testid="onboarding-scope-device" />
      </div>
      <SettingRow
        :label="t('setup.sources.use_different_sites')"
        label-id="onboarding-override-label"
        control-id="onboarding-override"
        help-id="onboarding-override-help"
        :help="t('setup.sources.site_switches_above_then_change')"
        layout="inline"
        data-testid="onboarding-override"
        :save-state="overrideStatus.state.value"
        :save-error="overrideStatus.error.value" :save-retry="overrideStatus.retry.value"
      >
        <label class="relative inline-flex items-center cursor-pointer shrink-0">
          <input
            id="onboarding-override"
            type="checkbox"
            role="switch"
            :checked="onboarding.overrideEnabled.value"
            :disabled="onboarding.busy.value || overrideStatus.state.value === 'saving'"
            class="sr-only peer"
            aria-labelledby="onboarding-override-label"
            aria-describedby="onboarding-override-help"
            @change="onOverride"
          />
          <div class="ui-toggle"></div>
        </label>
      </SettingRow>
      <SettingRow
        :label="t('setup.sources.local_only')"
        label-id="onboarding-local-only-label"
        control-id="onboarding-local-only"
        help-id="onboarding-local-only-help"
        :help="t('setup.sources.stop_automatic_game_network_requests')"
        layout="inline"
        data-testid="onboarding-local-only"
        :save-state="localOnlyStatus.state.value"
        :save-error="localOnlyStatus.error.value" :save-retry="localOnlyStatus.retry.value"
      >
        <label class="relative inline-flex items-center cursor-pointer shrink-0">
          <input
            id="onboarding-local-only"
            type="checkbox"
            role="switch"
            :checked="onboarding.localOnly.value"
            :disabled="onboarding.busy.value || localOnlyStatus.state.value === 'saving'"
            class="sr-only peer"
            aria-labelledby="onboarding-local-only-label"
            aria-describedby="onboarding-local-only-help"
            @change="onLocalOnly"
          />
          <div class="ui-toggle"></div>
        </label>
      </SettingRow>
    </section>
  </StepShell>
</template>

<style scoped>
.step-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  padding: 1rem 1.125rem;
}

.step-card-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  margin-bottom: 0.5rem;
}

.step-card-title {
  font-size: 1rem;
  font-weight: 650;
  color: var(--text-primary);
}

.step-card :deep(.setting-row.ui-card-row:first-of-type) {
  border-top: 0;
  padding-top: 0;
  margin-top: 0;
}

.sub-row {
  margin-left: 1.25rem;
}

.explain-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
  margin-top: 0.75rem;
}

@media (max-width: 40rem) {
  .explain-grid {
    grid-template-columns: 1fr;
  }
}

.explain-card {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  padding: 0.75rem 0.875rem;
}

.explain-heading {
  font-size: 0.8125rem;
  font-weight: 650;
  color: var(--text-primary);
  margin-bottom: 0.5rem;
}

.explain-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
}

.explain-list li {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  font-size: 0.8125rem;
  line-height: 1.45;
  color: var(--text-secondary);
}

.explain-card--off .explain-heading {
  color: var(--text-secondary);
}
</style>
