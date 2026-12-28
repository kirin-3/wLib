<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// One thread build in the download picker: its heading row and its mirrors as
// one radio group, labelled by the heading row (see utils/radioGroup.ts). The
// picker owns the single choice across all groups; this only shows it.
// With `extra`, the build is an additional file: each mirror has its own
// action button instead of a radio, and the picker's choice is not touched.
// The card, radio and chip styles come from UpdateDownloadModal.vue.
import {computed} from 'vue';
import {IconCheck, IconDownload, IconExternalLink, IconLoader2} from '@tabler/icons-vue';
import { t } from '../../i18n';
import type {UpdateBuild, UpdateMirror} from '../../services/api';
import {mirrorSubtitle, platformLabel, type HostPlatform} from '../../utils/updateDownloads';
import {extraMirrorAction, extraRowNote, IDLE_ROW, type ExtraRowStatus} from '../../utils/additionalFiles';
import {onRadioGroupKeydown, radioTabStop} from '../../utils/radioGroup';

const props = defineProps<{
  build: UpdateBuild;
  /** Id of the heading row, which names the radio group. Unique in the picker. */
  groupId: string;
  /** False for a build this game cannot use (a patch for a wishlisted game). */
  selectable: boolean;
  chosenLinkId: string | null;
  platform: HostPlatform;
  /** An additional file: per-mirror Download or Open in browser buttons. */
  extra?: boolean | undefined;
  extraStatus?: ExtraRowStatus | undefined;
}>();
const emit = defineEmits<{ choose: [mirror: UpdateMirror]; download: [mirror: UpdateMirror]; browser: [mirror: UpdateMirror] }>();

// "Old versions · v0.5"; one name when the section and label are the same.
const title = computed(() => {
  const {section, label} = props.build;
  return section && section !== label ? `${section} · ${label}` : label || section;
});
// The platform chip only when the build's label does not already say it.
const showPlatform = computed(() =>
  platformLabel(props.build.platform).replace(/\s/g, '').toLowerCase() !== props.build.label.replace(/\s/g, '').toLowerCase());
const tabStop = computed(() => radioTabStop(
  props.build.mirrors.findIndex(mirror => mirror.link_id === props.chosenLinkId),
  props.build.mirrors.map(() => !props.selectable),
));
const status = computed(() => props.extraStatus ?? IDLE_ROW);
const note = computed(() => extraRowNote(status.value));
</script>

<template>
  <div class="space-y-2" :data-build-kind="build.kind">
    <div :id="groupId" class="flex items-center gap-2 flex-wrap">
      <span class="text-sm font-semibold" style="color: var(--text-primary)">{{ title }}</span>
      <span v-if="showPlatform" class="chip">{{ platformLabel(build.platform) }}</span>
      <span v-if="build.kind === 'patch'" class="chip chip-warn">{{ t("downloads.picker.patch") }}</span>
      <span v-if="build.kind === 'compressed'" class="chip" data-testid="compressed-chip">{{ t("downloads.picker.compressed") }}</span>
      <span v-if="build.kind === 'old'" class="chip chip-warn">{{ t("downloads.picker.older_version") }}</span>
      <span v-if="!selectable" class="text-xs" style="color: var(--text-secondary)">{{ t("downloads.picker.needs_an_installed_copy") }}</span>
    </div>
    <p v-if="build.kind === 'compressed'" class="text-xs" style="color: var(--text-muted)" data-testid="compressed-hint">
      {{ t("downloads.picker.smaller_download_of_the_same") }}
    </p>
    <div v-if="extra" class="mirror-grid extra-grid" role="group" :aria-labelledby="groupId">
      <div v-for="mirror in build.mirrors" :key="mirror.link_id" class="mirror extra-mirror">
        <span class="min-w-0 flex-1 text-left">
          <span class="block text-sm font-medium truncate">{{ mirror.label || mirror.host }}</span>
          <span class="block text-xs truncate" style="color: var(--text-muted)">{{ mirrorSubtitle(mirror, build, platform) }}</span>
        </span>
        <button
          v-if="extraMirrorAction(mirror, build, platform) === 'download'"
          type="button"
          class="ui-card-btn extra-btn"
          :disabled="status.state === 'busy'"
          :aria-label="t('downloads.picker.download', { build: build.label, host: mirror.label || mirror.host })"
          data-testid="extra-download"
          @click="emit('download', mirror)"
        >
          <IconLoader2 v-if="status.state === 'busy'" class="w-4 h-4 animate-spin" aria-hidden="true" />
          <IconDownload v-else class="w-4 h-4" aria-hidden="true" />{{ t("common.button.download") }}
        </button>
        <button
          v-else
          type="button"
          class="ui-card-btn extra-btn"
          :disabled="status.state === 'busy'"
          :aria-label="t('downloads.picker.open_from_in_the_browser', { build: build.label, host: mirror.label || mirror.host })"
          data-testid="extra-browser"
          @click="emit('browser', mirror)"
        >
          <IconExternalLink class="w-4 h-4" aria-hidden="true" />{{ t("downloads.picker.open_in_browser") }}
        </button>
      </div>
    </div>
    <div v-else class="mirror-grid" role="radiogroup" :aria-labelledby="groupId" :aria-disabled="!selectable || undefined" @keydown="onRadioGroupKeydown">
      <button
        v-for="(mirror, index) in build.mirrors"
        :key="mirror.link_id"
        type="button"
        class="mirror"
        :class="{ selected: chosenLinkId === mirror.link_id }"
        :disabled="!selectable"
        role="radio"
        :aria-checked="chosenLinkId === mirror.link_id"
        :tabindex="tabStop === index ? 0 : -1"
        @click="emit('choose', mirror)"
      >
        <span class="min-w-0 flex-1 text-left">
          <span class="block text-sm font-medium truncate">{{ mirror.label || mirror.host }}</span>
          <span class="block text-xs truncate" style="color: var(--text-muted)">{{ mirrorSubtitle(mirror, build, platform) }}</span>
        </span>
        <span class="radio" aria-hidden="true"><IconCheck v-if="chosenLinkId === mirror.link_id" class="w-3 h-3" stroke-width="3" /></span>
      </button>
    </div>
    <p
      v-if="extra && note"
      class="text-xs"
      :style="{ color: status.state === 'failed' ? 'var(--danger-text)' : 'var(--success-text, var(--text-secondary))' }"
      :role="status.state === 'failed' ? 'alert' : 'status'"
      data-testid="extra-note"
    >{{ note }}</p>
  </div>
</template>

<style scoped>
.mirror-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(10.5rem, 1fr));
  gap: 0.5rem;
}
.extra-grid { grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr)); }
.extra-btn {
  gap: 0.35rem;
  padding: 0.25rem 0.6rem;
  font-size: 0.8125rem;
  line-height: 1rem;
  white-space: nowrap;
}
</style>
