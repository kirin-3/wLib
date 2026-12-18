<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Information sources: the catalog, all eight sites with Find LewdCorner
     threads, the device override and Local only, the same settings as
     Settings → Sources. Each switch saves at once; Next and Skip wait for
     the saves (utils/onboarding.ts trackSave). -->
<script setup lang="ts">
import { computed } from "vue";
import { IconCheck, IconDevices, IconMinus, IconShieldCheck, IconWorld } from "@tabler/icons-vue";
import { api, type SettingsPayload } from "../../services/api";
import { useSaveStatus } from "../../composables/useSaveStatus";
import { useOnboarding } from "../../composables/useOnboarding";
import { setNetworkPolicy } from "../../composables/useSitesOff";
import { confirmAction } from "../../utils/confirm";
import { PROVIDER_ORDER } from "../../utils/gameSources";
import { F95_OFF_CONFIRM, siteSwitches, withSiteOn } from "../../utils/sourceSites";
import {
  CATALOG_SENDS,
  SCOPE_LABEL,
  catalogStepCopy,
  lcThreadsState,
  sitesScope,
  type SettingScope,
} from "../../utils/onboarding";
import SettingRow from "../settings/SettingRow.vue";
import StepShell from "./StepShell.vue";

const onboarding = useOnboarding();

const sites = computed(() => siteSwitches(onboarding.providers.value));
const scope = computed<SettingScope>(() => sitesScope(onboarding.overrideEnabled.value));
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
  void change("The game catalog", async () => {
    const ok = await catalogStatus.run(() => save({ catalog_enabled: next }, "Could not save the catalog setting."));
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

const onSite = async (site: string, label: string, event: Event) => {
  const input = event.target as HTMLInputElement;
  const on = input.checked;
  if (!on && site === "f95" && !(await confirmAction({ ...F95_OFF_CONFIRM }))) {
    input.checked = true;
    return;
  }
  const device = onboarding.overrideEnabled.value;
  void change(device ? `${label} on this device` : label, async () => {
    const list = device ? onboarding.sitesOffOverride : onboarding.sitesOff;
    const next = withSiteOn(list.value, site, on);
    const ok = await siteStatusOf(site).run(() =>
      save(device ? { sources_off_override: next } : { sources_off: next }, "Could not save the site setting."),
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
  void change("Find LewdCorner threads", async () => {
    const ok = await lcStatus.run(() => save({ lc_enabled: next }, "Could not save the LewdCorner setting."));
    if (ok) onboarding.lcEnabled.value = next;
    else input.checked = onboarding.lcEnabled.value;
    return ok;
  });
};

const onOverride = (event: Event) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  void change("Use different sites on this device", async () => {
    const ok = await overrideStatus.run(() =>
      save({ sources_override_enabled: next }, "Could not save the device sites setting."),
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
  void change("Local only", async () => {
    const ok = await localOnlyStatus.run(() => save({ local_only: next }, "Could not save Local only."));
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
    title="Information sources"
    lead="Choose where wLib gets game details, versions and covers. You can change all of this later in Settings → Sources."
  >
    <!-- Game catalog -->
    <section class="step-card" aria-labelledby="onboarding-catalog-heading" data-testid="onboarding-catalog-section">
      <div class="step-card-head">
        <h3 id="onboarding-catalog-heading" class="step-card-title">Game catalog</h3>
        <span class="scope-chip" data-scope="device" data-testid="onboarding-scope-catalog">
          <IconDevices class="w-3.5 h-3.5" aria-hidden="true" />{{ SCOPE_LABEL.device }}
        </span>
      </div>
      <SettingRow
        label="Download the game catalog"
        label-id="onboarding-catalog-enabled-label"
        control-id="onboarding-catalog-enabled"
        help-id="onboarding-catalog-help"
        :help="catalogCopy.help"
        layout="inline"
        :save-state="catalogStatus.state.value"
        :save-error="catalogStatus.error.value"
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
          <p class="explain-heading">What wLib sends</p>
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
        <h3 id="onboarding-sites-heading" class="step-card-title">Sites</h3>
        <span class="scope-chip" :data-scope="scope" data-testid="onboarding-scope-sites">
          <component :is="scope === 'device' ? IconDevices : IconWorld" class="w-3.5 h-3.5" aria-hidden="true" />
          {{ SCOPE_LABEL[scope] }}
        </span>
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
          :save-error="siteStatusOf(site.id).error.value"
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
          label="Find LewdCorner threads"
          label-id="onboarding-lc-enabled-label"
          control-id="onboarding-lc-enabled"
          help-id="onboarding-lc-help"
          layout="inline"
          data-testid="onboarding-lc-threads"
          :save-state="lcStatus.state.value"
          :save-error="lcStatus.error.value"
        >
          <template #help>
            {{ lcThreads.help }}
            <span v-if="onboarding.overrideEnabled.value">This choice applies to all your devices.</span>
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
        <h3 id="onboarding-device-heading" class="step-card-title">Network on this device</h3>
        <span class="scope-chip" data-scope="device" data-testid="onboarding-scope-device">
          <IconDevices class="w-3.5 h-3.5" aria-hidden="true" />{{ SCOPE_LABEL.device }}
        </span>
      </div>
      <SettingRow
        label="Use different sites on this device"
        label-id="onboarding-override-label"
        control-id="onboarding-override"
        help-id="onboarding-override-help"
        help="The site switches above then apply to this computer alone. Turn this off to use the synced sites again."
        layout="inline"
        data-testid="onboarding-override"
        :save-state="overrideStatus.state.value"
        :save-error="overrideStatus.error.value"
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
        label="Local only"
        label-id="onboarding-local-only-label"
        control-id="onboarding-local-only"
        help-id="onboarding-local-only-help"
        help="Stop automatic game network requests on this device: catalog and update checks, covers and downloads. Local games, imports and launching still work."
        layout="inline"
        data-testid="onboarding-local-only"
        :save-state="localOnlyStatus.state.value"
        :save-error="localOnlyStatus.error.value"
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
  border-radius: 0.75rem;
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
  font-size: 0.9375rem;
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

.scope-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.125rem 0.5rem;
  border-radius: 999px;
  font-size: 0.75rem;
  font-weight: 600;
  border: 1px solid var(--border-hover);
  color: var(--text-secondary);
  background: var(--bg-inset);
}

.scope-chip[data-scope="device"] {
  color: var(--brand-text);
  border-color: color-mix(in srgb, var(--brand) 45%, var(--border));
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
  border-radius: 0.625rem;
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
