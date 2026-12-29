<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import {computed, ref, useId, useTemplateRef, watch} from 'vue';
import {IconAlertTriangle, IconCheck, IconChevronRight, IconCircleCheck, IconCopy, IconDeviceFloppy, IconDownload, IconExternalLink, IconInfoCircle, IconLoader2, IconPuzzle, IconRefresh, IconSend, IconSettings, IconX} from '@tabler/icons-vue';
import {useRouter} from 'vue-router';
import {api, type DownloadErrorHint, type DownloadRanking, type DownloadReview, type DownloadSite, type DownloadSiteOption, type GameChangelogView, type RpdlSearchResponse, type RpdlTorrent, type UpdateBuild, type UpdateMirror} from '../../services/api';
import {useUpdateDownloads} from '../../composables/useUpdateDownloads';
import { formatFixed, t } from '../../i18n';
import {DOWNLOAD_SITE_NAMES, downloadFailureMessage, inAppMirror, needsExtensionSwitch, orderBuilds, pickerBuilds, pickerTargetVersion, pickerTitle, pickerVersionLine, preselect, selectableBuild, settlePickerStart, siteUnavailable, suitable, visibleArchivePassword, type HostPlatform} from '../../utils/updateDownloads';
import UpdateBuildGroup from '../downloads/UpdateBuildGroup.vue';
import GameChangelogText from '../GameChangelogText.vue';
import {IDLE_ROW, INSTALL_FIRST_NOTE, settleExtraStart, type ExtraRowStatus} from '../../utils/additionalFiles';
import {isInstalled} from '../../utils/libraryGames';
import {updateModsNote} from '../../utils/gameUpdateStatus';
import {loadPlatformCapabilities} from '../../utils/platformCapabilities';
import {formatSize, formatUploadDate, keepTorrentChoice, RPDL_SETTINGS_ROUTE, rpdlCanChoose, rpdlMarks, rpdlNote, rpdlOpenByDefault, rpdlPreselected, rpdlPrimaryAction, rpdlPrimaryLabel, rpdlSummary, torrentSentMessage} from '../../utils/torrentDownloads';
import {addedNotice, FAILURE_ACTION_LABELS} from '../../utils/downloadQueue';
import {SITE_SETTINGS_ROUTE} from '../../utils/extensionSiteSettings';
import {reviewChip, reviewConfirmation} from '../../utils/downloadPolicy';
import {notify} from '../../utils/toast';
import {confirmAction} from '../../utils/confirm';
import {isLocalOnly} from '../../utils/networkPolicy';
import {copyText} from '../../utils/copyText';
import {useModalKeyboard} from '../../utils/modalKeyboard';
import {onRadioGroupKeydown, radioTabStop} from '../../utils/radioGroup';

const downloads = useUpdateDownloads();
const router = useRouter();
const game = downloads.selectedGame;
// "Get mod from thread": only mods and extras, nothing preselected, no RPDL.
const modMode = computed(() => downloads.pickerMode.value === 'mod');
const builds = ref<UpdateBuild[]>([]);
const chosenBuild = ref<UpdateBuild | null>(null);
const chosenMirror = ref<UpdateMirror | null>(null);
const version = ref('');
const archivePassword = ref('');
const passwordCopied = ref(false);
const changelog = ref<GameChangelogView | null>(null);
const changelogOpen = ref(false);
function onChangelogToggle(event: Event) {
  const details = event.target;
  if (details instanceof HTMLDetailsElement) changelogOpen.value = details.open;
}
const changelogInstalled = computed(() => (game.value && !wishlisted.value ? (game.value.version || '') : ''));
const changelogLatest = computed(() => version.value || updateVersion.value);
let passwordCopyTimer: ReturnType<typeof setTimeout> | null = null;
const sites = ref<DownloadSiteOption[]>([]);
const activeSite = ref<DownloadSite | ''>('');
// The shared ranking (picker and Download selected) and the shown site's review.
const ranking = ref<DownloadRanking | null>(null);
const review = ref<DownloadReview | null>(null);
const siteNames = DOWNLOAD_SITE_NAMES;
const error = ref('');
const errorHint = ref<DownloadErrorHint>('');
const showError = (message: string, hint: DownloadErrorHint = '') => { error.value = message; errorHint.value = hint; };
const loading = ref(false);
const rpdl = ref<RpdlSearchResponse | null>(null);
const rpdlLoading = ref(false);
const rpdlError = ref('');
const RPDL_LOCAL_ONLY_NOTE = t('downloads.picker.local_only_is_on_choose');
const chosenTorrent = ref<RpdlTorrent | null>(null);
// Set once the user picks something, so a late RPDL answer never changes the choice.
let userChose = false;
let rpdlGeneration = 0;
const busy = ref(false);
// Device-local torrent export settings, read each time the dialog opens.
const watchFolder = ref('');
const exportWarningAccepted = ref(false);
const exporting = ref(false);
const exportNotice = ref('');
const exportError = ref('');
const sentMessage = ref('');
const primaryAction = computed(()=>chosenTorrent.value ? rpdlPrimaryAction(watchFolder.value) : 'download');
const platform = ref<HostPlatform>('linux');
const modal = useTemplateRef<HTMLElement>("modal");
// The mods that are on: installing the update turns them off (docs/game-mods.md).
const modsNote = ref('');
async function loadModsNote() {
  const gameId = game.value?.id;
  modsNote.value = '';
  if (gameId === undefined || modMode.value || wishlisted.value) return;
  const result = await api.getGameMods(gameId).catch(() => null);
  if (game.value?.id === gameId) modsNote.value = updateModsNote(result?.mods?.filter(mod => mod.enabled).length ?? 0);
}
let generation = 0;
// One number per opened picker; a download start answers only the picker that sent it.
let pickerSession = 0;
const wishlisted = computed(() => !!game.value && !isInstalled(game.value));
const updateVersion = computed(() => game.value ? pickerTargetVersion(game.value) : '');
// "Installed 1.0 → 2.0" under the title; the loaded thread's version once known.
const versionLine = computed(() => game.value ? pickerVersionLine(game.value, version.value) : null);
const title = computed(() => pickerTitle(downloads.pickerMode.value, wishlisted.value, versionLine.value));
const canSelect = (build: UpdateBuild) => modMode.value || selectableBuild(build, wishlisted.value);
const rpdlNoteText = computed(() => rpdlNote(rpdl.value));
// Signed out, the torrents show as information only; the file-host choice stays.
const torrentsChoosable = computed(() => rpdlCanChoose(rpdl.value));
const ordered = computed(()=>orderBuilds(pickerBuilds(builds.value, downloads.pickerMode.value), platform.value, {mode: downloads.pickerMode.value, installed: !wishlisted.value}));
const listedCount = computed(()=>ordered.value.suitable.length + ordered.value.other.length + ordered.value.variants.length + ordered.value.old.length + ordered.value.extras.length);
// A wishlisted game cannot take mods: its thread's extras are not listed, one line says why.
const extrasNeedInstall = computed(() => !modMode.value && wishlisted.value && builds.value.some(build => build.kind === 'extra'));
// "Additional files": each row's own download state, by build.
const extraStatus = ref<Record<string, ExtraRowStatus>>({});
const buildKey = (build: UpdateBuild) => `${build.section}\u0000${build.label}\u0000${build.platform}`;
const setExtraStatus = (build: UpdateBuild, status: ExtraRowStatus) => { extraStatus.value = {...extraStatus.value, [buildKey(build)]: status}; };
// The RPDL section starts closed and opens by itself only when RPDL is the best
// source (utils/torrentDownloads.ts rpdlOpenByDefault). It never closes by
// itself, so the layout does not jump under the user; after the user opens or
// closes it, their choice stays for this picker.
const rpdlOpen = ref(false);
let rpdlUserToggled = false;
const rpdlAutoOpen = computed(() => rpdlOpenByDefault({
  response: rpdl.value,
  torrentChosen: !!chosenTorrent.value,
  linksSettled: !loading.value,
  inAppBuild: !!preselect(builds.value, platform.value),
  wishlisted: wishlisted.value,
}));
watch(rpdlAutoOpen, open => { if (open && !rpdlUserToggled) rpdlOpen.value = true; });
function onRpdlToggle(event: Event) {
  const details = event.target;
  if (!(details instanceof HTMLDetailsElement) || details.open === rpdlOpen.value) return;
  rpdlUserToggled = true;
  rpdlOpen.value = details.open;
}
const rpdlSummaryInfo = computed(() => rpdlSummary(rpdl.value, {loading: rpdlLoading.value, error: rpdlError.value, chosen: !!chosenTorrent.value, localOnly: rpdlError.value === RPDL_LOCAL_ONLY_NOTE}));
const onlySuitablePatches = computed(() => !modMode.value && wishlisted.value && ordered.value.suitable.length > 0
  && ordered.value.suitable.every(build => !canSelect(build)));
const close = () => { generation++; rpdlGeneration++; pickerSession++; if (passwordCopyTimer) { clearTimeout(passwordCopyTimer); passwordCopyTimer = null; } passwordCopied.value = false; if (game.value) void api.closeUpdateDownloadLinks(game.value.id); downloads.close(); };
const openSiteSettings = () => {
  close();
  void router.push(SITE_SETTINGS_ROUTE);
};
const openRpdlSettings = () => {
  close();
  void router.push(RPDL_SETTINGS_ROUTE);
};
const showExtensionHelp = computed(() => needsExtensionSwitch(errorHint.value));
useModalKeyboard(modal,()=>!!game.value,close);
async function loadLinks(site: DownloadSite | '' = activeSite.value) {
  if (!game.value) return;
  const current = ++generation;
  activeSite.value = site;
  review.value = null;
  loading.value = true; showError(''); version.value = ''; archivePassword.value = ''; passwordCopied.value = false; builds.value = []; extraStatus.value = {};
  changelog.value = null; changelogOpen.value = false;
  chosenBuild.value = null; chosenMirror.value = null;
  // A selected torrent remains selected when changing thread sites.
  userChose = !!chosenTorrent.value;
  try {
    const [response, capabilities] = await Promise.all([
      api.getUpdateDownloadLinks(game.value.id, site), loadPlatformCapabilities(),
    ]);
    if (current !== generation) return;
    if (response.sites) sites.value = response.sites;
    if (response.ranking) ranking.value = response.ranking;
    review.value = response.review ?? null;
    // The asked-for site is gone (LC turned off, or an LC Plus thread): show the default site.
    if (!response.success && !response.site && siteUnavailable(site, response.sites)) { void loadLinks(''); return; }
    if (response.site) activeSite.value = response.site;
    if (!response.success) { showError(response.error || t('downloads.picker.could_not_load_links'), response.error_hint); return; }
    platform.value = capabilities.platform === 'windows' ? 'windows' : 'linux';
    builds.value = response.builds || []; version.value = response.version || '';
    archivePassword.value = visibleArchivePassword(response.archive_password);
    changelog.value = !modMode.value && (activeSite.value === 'f95' || activeSite.value === 'lc')
      ? (response.changelog ?? null)
      : null;
    const choice = modMode.value ? null : preselect(builds.value,platform.value);
    if (!userChose && !chosenTorrent.value) { chosenBuild.value = choice?.build || null; chosenMirror.value = choice?.mirror || null; }
  } catch (e) { if (current === generation) showError(String(e instanceof Error ? e.message : e)); }
  finally {
    if (current === generation) {
      loading.value = false;
      if (wishlisted.value && !modMode.value) preselectTorrent();
    }
  }
}
function openPicker() {
  pickerSession++;
  rpdlOpen.value = false; rpdlUserToggled = false;
  // A start still running for a closed picker does not block this one.
  busy.value = false;
  sites.value = [];
  ranking.value = null; review.value = null;
  chosenTorrent.value = null;
  userChose = false;
  exportNotice.value = ''; exportError.value = ''; sentMessage.value = '';
  void loadModsNote();
  void loadLinks(downloads.initialSite.value);
  if (modMode.value) { rpdl.value = null; return; }
  // Under Local only the thread read asks once; RPDL waits for its own Retry.
  if (isLocalOnly()) { rpdl.value = null; rpdlLoading.value = false; rpdlError.value = RPDL_LOCAL_ONLY_NOTE; }
  else void loadRpdl(false);
  void loadExportSettings();
}
function selectSite(site: DownloadSite) {
  if (site !== activeSite.value) void loadLinks(site);
}
function preselectTorrent() {
  if (userChose || (wishlisted.value && (loading.value || onlySuitablePatches.value))) return;
  const clear = rpdlPreselected(rpdl.value);
  if (clear) { chosenTorrent.value = clear; chosenMirror.value = null; chosenBuild.value = null; }
}
// A new RPDL answer (signed out, failed, or without the picked torrent) can make
// the picked torrent unusable. Drop it and go back to the file-host preselection,
// so the footer always keeps a way to download.
function dropUnusableTorrent() {
  if (!chosenTorrent.value || keepTorrentChoice(rpdl.value, chosenTorrent.value.id)) return;
  chosenTorrent.value = null; exportNotice.value = ''; exportError.value = ''; sentMessage.value = '';
  // While links load, no mirror can be picked yet: let loadLinks preselect one.
  if (loading.value) { userChose = false; return; }
  if (chosenMirror.value) return;
  const choice = preselect(builds.value, platform.value);
  chosenBuild.value = choice?.build || null; chosenMirror.value = choice?.mirror || null;
}
// RPDL loads on its own, so a failure here never hides the thread's builds and the reverse.
async function loadRpdl(refresh: boolean) {
  if (!game.value) return;
  const current = ++rpdlGeneration;
  rpdlLoading.value = true; rpdlError.value = ''; rpdl.value = null;
  try {
    const response = await api.findRpdlTorrents(game.value.id, updateVersion.value, refresh);
    if (current !== rpdlGeneration) return;
    if (!response.success) throw new Error(response.error || t('downloads.picker.could_not_search_rpdl'));
    rpdl.value = response;
    preselectTorrent();
  } catch (e) { if (current === rpdlGeneration) rpdlError.value = String(e instanceof Error ? e.message : e); }
  finally { if (current === rpdlGeneration) { rpdlLoading.value = false; dropUnusableTorrent(); } }
}
async function loadExportSettings() {
  try {
    const settings = await api.getSettings();
    watchFolder.value = settings.torrent_watch_folder || '';
    exportWarningAccepted.value = settings.torrent_export_warning_accepted === true;
  } catch { watchFolder.value = ''; exportWarningAccepted.value = false; }
}
watch(game, current => { if (current) openPicker(); });
function choose(build: UpdateBuild, mirror: UpdateMirror) {
  if (!canSelect(build)) return;
  userChose=true; chosenTorrent.value=null; chosenBuild.value=build; chosenMirror.value=mirror; exportNotice.value=''; exportError.value=''; sentMessage.value='';
}
function chooseTorrent(torrent: RpdlTorrent) { if (!torrentsChoosable.value) return; userChose=true; chosenTorrent.value=torrent; chosenBuild.value=null; chosenMirror.value=null; exportNotice.value=''; exportError.value=''; sentMessage.value=''; }
// The one-time passkey warning. True when the export may run.
async function passkeyWarningAccepted(): Promise<boolean> {
  if (exportWarningAccepted.value) return true;
  const accepted = await confirmAction({
    title: t('downloads.picker.passkey_warning_accepted.title'),
    message: t('downloads.picker.passkey_warning_accepted.message'),
    confirmLabel: t('downloads.picker.passkey_warning_accepted.confirm_button'),
  });
  if (!accepted) return false;
  exportWarningAccepted.value = true;
  try { await api.saveSettings({torrent_export_warning_accepted: true}); } catch { /* The warning shows again next time. */ }
  return true;
}
// Runs one export action for the chosen torrent, after the passkey warning.
async function runExport(action: (torrentId: number) => Promise<void>) {
  const torrent = chosenTorrent.value;
  if (!game.value || !torrent || exporting.value || busy.value) return;
  showError(''); exportError.value = ''; exportNotice.value = ''; sentMessage.value = '';
  if (!(await passkeyWarningAccepted())) return;
  exporting.value = true;
  try { await action(torrent.id); }
  catch (e) { exportError.value = String(e instanceof Error ? e.message : e); }
  finally { exporting.value = false; }
}
const saveTorrentFile = () => runExport(async torrentId => {
  const folder = await api.browseDirectory('');
  if (!folder) return;
  const response = await api.saveRpdlTorrent(torrentId, folder);
  if (!response.success) throw new Error(response.error || t('downloads.picker.could_not_save_the_torrent'));
  exportNotice.value = response.path ? t('downloads.picker.saved_path', { path: response.path }) : t('downloads.picker.saved_torrent');
});
const copyMagnet = () => runExport(async torrentId => {
  const response = await api.getRpdlMagnet(torrentId);
  if (!response.success || !response.magnet) throw new Error(response.error || t('downloads.picker.could_not_get_the_magnet'));
  if (!(await copyText(response.magnet))) throw new Error(t('downloads.picker.could_not_copy_the_magnet'));
  exportNotice.value = t('downloads.picker.magnet_link_copied');
});
const sendToClient = () => runExport(async torrentId => {
  const response = await api.sendRpdlTorrentToWatchFolder(torrentId);
  if (!response.success) throw new Error(response.error || t('downloads.picker.could_not_send_the_torrent'));
  sentMessage.value = torrentSentMessage(response.folder || watchFolder.value);
});
// A build that is not a verified match of the tracked version needs an explicit yes.
async function reviewAccepted(): Promise<boolean> {
  const current = review.value;
  if (modMode.value || chosenTorrent.value || !activeSite.value) return true;
  const reasons = [current?.message];
  if (chosenBuild.value?.kind === "old") reasons.push(t('downloads.picker.this_build_is_listed_under'));
  if (chosenBuild.value && !suitable(chosenBuild.value, platform.value)) reasons.push(t('downloads.picker.this_build_may_be_incompatible'));
  const message = reasons.filter(Boolean).join(" ");
  if (!message) return true;
  const session = pickerSession;
  const mirror = chosenMirror.value;
  return await confirmAction(reviewConfirmation(activeSite.value, message))
    && session === pickerSession && mirror === chosenMirror.value;
}
async function start(inApp = false) {
  if (!game.value || busy.value || exporting.value || !canDownload.value) return;
  if (chosenTorrent.value && !inApp && primaryAction.value === 'send') { await sendToClient(); return; }
  if (!(await reviewAccepted())) return;
  busy.value=true; showError(''); exportError.value=''; exportNotice.value=''; sentMessage.value='';
  const current = game.value;
  const replaces = downloads.replacing.value;
  const session = pickerSession;
  const stillOpen = () => session === pickerSession;
  try {
    const request = chosenTorrent.value
      ? api.startRpdlDownload(current.id,chosenTorrent.value.id,updateVersion.value,replaces)
      : modMode.value
        ? api.startModDownload(current.id,chosenMirror.value!.link_id,replaces)
        : api.startUpdateDownload(current.id,chosenMirror.value!.link_id,replaces);
    await settlePickerStart(request, {
      stillOpen,
      refresh: () => { downloads.refresh(); },
      close,
      notify: () => {
        const settings = downloads.queue.value?.settings;
        const waits = !!settings?.download_pause_while_playing && downloads.runningGames.value.includes(current.id);
        notify(addedNotice(current.title, waits), 'success', '', {label: t('downloads.picker.open_downloads'), run: () => { void router.push('/downloads'); }});
      },
      showError,
    });
  } finally { if (stillOpen()) busy.value=false; }
}
// An additional file starts a mod download; the picker stays open with its choice.
async function startExtra(build: UpdateBuild, mirror: UpdateMirror, browser: boolean) {
  const current = game.value;
  if (!current || (extraStatus.value[buildKey(build)] ?? IDLE_ROW).state === 'busy') return;
  const session = pickerSession;
  setExtraStatus(build, {state: 'busy'});
  const status = await settleExtraStart(browser
    ? api.openModDownloadInBrowser(current.id, mirror.link_id)
    : api.startModDownload(current.id, mirror.link_id));
  if (status.state === 'added') {
    downloads.refresh();
    const message = browser
      ? t('downloads.picker.wlib_will_look', { build: build.label, title: current.title })
      : addedNotice(current.title, !!downloads.queue.value?.settings?.download_pause_while_playing && downloads.runningGames.value.includes(current.id));
    notify(message, 'success', '', {label: t('downloads.picker.open_downloads'), run: () => { void router.push('/downloads'); }});
  }
  if (session === pickerSession) setExtraStatus(build, status);
}
async function openBrowser() {
  const current = game.value;
  const mirror = chosenMirror.value;
  if (!current || busy.value || (!mirror && !onlySuitablePatches.value)) return;
  if (mirror && !(await reviewAccepted())) return;
  const session = pickerSession;
  // Read before the answer: closing the picker resets the mode.
  const forMod = modMode.value;
  const modLabel = chosenBuild.value?.label || '';
  busy.value = true;
  showError('');
  try {
    const response = mirror
      ? forMod
        ? await api.openModDownloadInBrowser(current.id, mirror.link_id, downloads.replacing.value)
        : await api.openUpdateDownloadInBrowser(current.id, mirror.link_id, downloads.replacing.value)
      : await api.openInBrowser((activeSite.value === 'lc' ? current.lc_url : current.f95_url) || '');
    if (response.success && 'job_id' in response && response.job_id) {
      downloads.refresh();
      if (session === pickerSession) close();
      notify(forMod
        ? t('downloads.picker.wlib_will_look', { build: modLabel, title: current.title })
        : t('downloads.picker.wlib_will_look_for_the_archive', { title: current.title }), 'success', '', {
        label: t('downloads.picker.open_downloads'),
        run: () => { void router.push('/downloads'); },
      });
    } else if (!response.success && session === pickerSession) {
      showError(response.error || t('downloads.picker.could_not_open_browser'), response.error_hint);
    }
  } catch (e) {
    if (session === pickerSession) showError(e instanceof Error ? e.message : t('downloads.picker.could_not_open_browser'));
  } finally {
    if (session === pickerSession) busy.value = false;
  }
}
const canDownloadMirror = computed(()=>!!chosenMirror.value && !!chosenBuild.value && canSelect(chosenBuild.value) && suitable(chosenBuild.value,platform.value) && inAppMirror(chosenMirror.value));
const canDownloadTorrent = computed(()=>!!chosenTorrent.value && !!rpdl.value?.signed_in);
const canDownload = computed(()=>canDownloadMirror.value || canDownloadTorrent.value);
// Mirrors and torrents are one single choice. Each build's mirrors are one
// radio group labelled by the build's heading row (UpdateBuildGroup.vue), and
// the RPDL torrents are another; checking a radio in one group unchecks the
// others. Each group is one Tab stop (see utils/radioGroup.ts).
const radioIds = useId();
const buildGroupId = (list: string, index: number) => `${radioIds}-${list}-${index}`;
const torrentTabIndex = (index: number) => {
  const results = rpdl.value?.results ?? [];
  const checked = results.findIndex(torrent => torrent.id === chosenTorrent.value?.id);
  return radioTabStop(checked, results.map(() => !torrentsChoosable.value)) === index ? 0 : -1;
};
async function copyArchivePassword() {
  if (!archivePassword.value) return;
  if (!(await copyText(archivePassword.value))) {
    notify(t('downloads.picker.could_not_copy_the_password'), 'error');
    return;
  }
  passwordCopied.value = true;
  if (passwordCopyTimer) clearTimeout(passwordCopyTimer);
  passwordCopyTimer = setTimeout(() => { passwordCopied.value = false; passwordCopyTimer = null; }, 1800);
}
</script>
<template>
  <div v-if="game" class="picker-layer fixed inset-0 z-[100] flex items-center justify-center p-4">
    <div class="absolute inset-0 bg-black/85" @click="close"></div>
    <section
      ref="modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="download-title"
      tabindex="-1"
      class="modal-content w-full max-w-2xl rounded-2xl relative overflow-hidden flex flex-col max-h-[min(calc(var(--app-vh)*0.9),100%)] outline-none"
    >
      <header class="px-6 py-5 flex items-start justify-between gap-4" style="border-bottom: 1px solid var(--border)">
        <div class="min-w-0">
          <h3 id="download-title" class="ui-dialog-title ui-dialog-title--large" style="color: var(--text-primary)">{{ title }}</h3>
          <p class="text-sm mt-1 truncate" style="color: var(--text-secondary)">{{ game.title }}</p>
          <p v-if="versionLine" class="text-xs mt-1 version-line" data-testid="picker-version">
            <span>{{ versionLine.label }}</span>
            <span class="font-mono">
              <template v-if="versionLine.from">
                <span class="whitespace-nowrap">{{ versionLine.from }}<span class="mx-1" aria-hidden="true">→</span><span class="sr-only">{{ t("downloads.picker.to") }}{{ " " }}</span></span>
                <span class="version-new font-semibold">{{ versionLine.to }}</span>
              </template>
              <span v-else class="version-only">{{ versionLine.to }}</span>
            </span>
          </p>
          <p v-if="modsNote" class="text-xs mt-1" style="color: var(--text-secondary)" data-testid="picker-mods-note">{{ modsNote }}</p>
        </div>
        <button type="button" @click="close" :aria-label="t('common.button.close')" :title="t('downloads.picker.close_esc')" data-toast-ceiling class="close-btn ui-icon-btn shrink-0 -mr-2 -mt-1 rounded-lg">
          <IconX class="w-5 h-5" aria-hidden="true" />
        </button>
      </header>

      <div class="p-6 space-y-5 overflow-y-auto flex-1 min-h-0">
        <!-- Toggle buttons, not radios or tabs: a site button reloads that thread's
             links (an action), and the RPDL list below does not change with it. -->
        <div v-if="sites.length > 1" class="flex flex-wrap gap-2" role="group" :aria-label="t('downloads.picker.download_site')">
          <button
            v-for="option in sites"
            :key="option.site"
            type="button"
            class="mirror site-option"
            :class="{ selected: activeSite === option.site }"
            :aria-pressed="activeSite === option.site"
            :disabled="busy || exporting"
            @click="selectSite(option.site)"
          >
            <span>{{ siteNames[option.site] }}</span>
            <span class="chip font-mono">{{ option.version || t("downloads.picker.unknown") }}</span>
            <span v-if="reviewChip(option)" class="chip chip-warn" :title="option.review_message || undefined">{{ reviewChip(option) }}</span>
          </button>
        </div>
        <!-- Why this site: shown for the recommended site only. Another site's own note is its review. -->
        <div v-if="!modMode && ranking && activeSite === ranking.recommended && (ranking.reason || ranking.fallback)" class="text-xs space-y-1" style="color: var(--text-secondary)" data-testid="picker-ranking">
          <p v-if="ranking.reason">{{ ranking.reason }}</p>
          <p v-if="ranking.fallback" class="flex items-start gap-1.5" data-testid="picker-fallback">
            <IconInfoCircle class="w-3.5 h-3.5 shrink-0 mt-px" aria-hidden="true" />
            <span>{{ ranking.fallback }}</span>
          </p>
        </div>
        <div v-if="!modMode && review && !loading" class="callout callout-warn" role="note" data-testid="picker-review">
          <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <p>{{ t("downloads.picker.check_it_before_you_download", { message: review.message }) }}</p>
        </div>
        <div v-if="loading" class="flex items-center gap-3 py-8 justify-center text-sm" style="color: var(--text-muted)">
          <IconLoader2 class="w-5 h-5 animate-spin" aria-hidden="true" />
          {{ t("downloads.picker.loading_download_links") }}
        </div>

        <div v-else-if="error && !builds.length" class="callout callout-danger">
          <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <div class="flex-1 min-w-0">
            <p>{{ downloadFailureMessage(error, errorHint, activeSite || undefined) }}</p>
            <div class="flex flex-wrap gap-2 mt-3">
              <button v-if="showExtensionHelp" type="button" class="ui-card-btn modal-btn" @click="openSiteSettings">
                <IconPuzzle class="w-4 h-4" aria-hidden="true" />{{ FAILURE_ACTION_LABELS.extension }}
              </button>
              <button type="button" class="ui-card-btn modal-btn" @click="loadLinks()"><IconRefresh class="w-4 h-4" aria-hidden="true" />{{ t("common.button.retry") }}</button>
            </div>
          </div>
        </div>

        <template v-else>
          <div v-if="archivePassword" class="flex items-center gap-2 flex-wrap text-sm" data-testid="archive-password-row">
            <span style="color: var(--text-secondary)">{{ t("downloads.picker.archive_password") }}</span>
            <code class="font-mono px-2 py-0.5 rounded-sm select-all break-all" style="background: var(--bg-overlay); color: var(--text-primary)">{{ archivePassword }}</code>
            <button type="button" class="ui-card-btn modal-btn modal-btn-quiet modal-btn-small shrink-0" @click="copyArchivePassword">
              <IconCheck v-if="passwordCopied" class="w-4 h-4" aria-hidden="true" />
              <IconCopy v-else class="w-4 h-4" aria-hidden="true" />
              {{ passwordCopied ? t("downloads.picker.copied") : t("common.button.copy") }}
            </button>
          </div>
          <p v-if="modMode && !listedCount" class="text-sm py-6 text-center" style="color: var(--text-muted)" data-testid="no-mod-builds">{{ t("downloads.picker.this_thread_lists_no_mods") }}</p>
          <p v-else-if="!builds.length" class="text-sm py-6 text-center" style="color: var(--text-muted)">{{ t("downloads.picker.no_download_links_found") }}</p>

          <UpdateBuildGroup
            v-for="(build, buildIndex) in ordered.suitable"
            :key="build.label + build.section"
            :build="build"
            :group-id="buildGroupId('suitable', buildIndex)"
            :selectable="canSelect(build)"
            :chosen-link-id="chosenMirror?.link_id ?? null"
            :platform="platform"
            @choose="choose(build, $event)"
          />

          <details v-if="ordered.other.length" class="other">
            <summary class="flex items-center gap-1.5 text-sm cursor-pointer select-none" style="color: var(--text-secondary)">
              <IconChevronRight class="chevron w-4 h-4" aria-hidden="true" />
              {{ t("downloads.picker.other_platforms", { number: formatFixed(ordered.other.length) }) }}
            </summary>
            <div class="space-y-4 mt-3">
              <UpdateBuildGroup
                v-for="(build, buildIndex) in ordered.other"
                :key="build.label + build.section"
                :build="build"
                :group-id="buildGroupId('other', buildIndex)"
                :selectable="canSelect(build)"
                :chosen-link-id="chosenMirror?.link_id ?? null"
                :platform="platform"
                @choose="choose(build, $event)"
              />
            </div>
          </details>

          <details v-if="ordered.variants.length" class="other" data-testid="other-builds">
            <summary class="flex items-center gap-1.5 text-sm cursor-pointer select-none" style="color: var(--text-secondary)">
              <IconChevronRight class="chevron w-4 h-4" aria-hidden="true" />
              {{ t("downloads.picker.other_builds_and_episodes", { number: formatFixed(ordered.variants.length) }) }}
            </summary>
            <div class="space-y-4 mt-3">
              <UpdateBuildGroup
                v-for="(build, buildIndex) in ordered.variants"
                :key="build.label + build.section"
                :build="build"
                :group-id="buildGroupId('variants', buildIndex)"
                :selectable="canSelect(build)"
                :chosen-link-id="chosenMirror?.link_id ?? null"
                :platform="platform"
                @choose="choose(build, $event)"
              />
            </div>
          </details>

          <details v-if="ordered.old.length" class="other" data-testid="older-versions">
            <summary class="flex items-center gap-1.5 text-sm cursor-pointer select-none" style="color: var(--text-secondary)">
              <IconChevronRight class="chevron w-4 h-4" aria-hidden="true" />
              {{ t("downloads.picker.older_versions", { number: formatFixed(ordered.old.length) }) }}
            </summary>
            <div class="space-y-4 mt-3">
              <UpdateBuildGroup
                v-for="(build, buildIndex) in ordered.old"
                :key="build.label + build.section"
                :build="build"
                :group-id="buildGroupId('old', buildIndex)"
                :selectable="canSelect(build)"
                :chosen-link-id="chosenMirror?.link_id ?? null"
                :platform="platform"
                @choose="choose(build, $event)"
              />
            </div>
          </details>

          <details v-if="ordered.extras.length" class="other" data-testid="additional-files">
            <summary class="flex items-center gap-1.5 text-sm cursor-pointer select-none" style="color: var(--text-secondary)">
              <IconChevronRight class="chevron w-4 h-4" aria-hidden="true" />
              {{ t("downloads.picker.additional_files", { number: formatFixed(ordered.extras.length) }) }}
            </summary>
            <div class="space-y-4 mt-3">
              <UpdateBuildGroup
                v-for="(build, buildIndex) in ordered.extras"
                :key="build.label + build.section"
                :build="build"
                :group-id="buildGroupId('extras', buildIndex)"
                :selectable="true"
                :chosen-link-id="null"
                :platform="platform"
                extra
                :extra-status="extraStatus[buildKey(build)]"
                @download="startExtra(build, $event, false)"
                @browser="startExtra(build, $event, true)"
              />
            </div>
          </details>
          <p v-else-if="extrasNeedInstall" class="text-sm" style="color: var(--text-muted)" data-testid="extras-install-first">{{ INSTALL_FIRST_NOTE }}</p>

          <details
            v-if="!modMode && changelog"
            class="other"
            :open="changelogOpen"
            data-testid="picker-changelog"
            @toggle="onChangelogToggle"
          >
            <summary class="flex items-center gap-1.5 text-sm cursor-pointer select-none" style="color: var(--text-secondary)">
              <IconChevronRight class="chevron w-4 h-4" aria-hidden="true" />
              <span>{{ t("downloads.picker.changelog") }}</span>
            </summary>
            <div v-if="changelogOpen" class="mt-3">
              <GameChangelogText
                :changelog="changelog"
                :installed="changelogInstalled"
                :latest="changelogLatest"
                compact
              />
            </div>
          </details>

          <div v-if="chosenBuild?.kind === 'old'" class="callout callout-warn" data-testid="older-version-note">
            <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <p>{{ t("downloads.picker.older_than_current", { version: version || t("downloads.picker.unknown") }) }}</p>
          </div>
          <div v-if="chosenBuild?.kind === 'patch' && modMode" class="callout callout-warn" data-testid="mod-patch-note">
            <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <p>{{ t("downloads.picker.patch_can_also") }}</p>
          </div>
          <div v-else-if="chosenBuild?.kind === 'patch'" class="callout callout-warn">
            <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <p>{{ t("downloads.picker.this_patch_updates_an_existing") }}</p>
          </div>
          <div v-if="chosenMirror?.host === 'buzzheavier'" class="callout">
            <IconInfoCircle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <div class="flex-1 min-w-0">
              <p>{{ t("downloads.picker.enable_buzzheavier_downloads") }}</p>
              <button type="button" class="ui-card-btn modal-btn mt-2" @click="openSiteSettings">
                <IconPuzzle class="w-4 h-4" aria-hidden="true" />{{ FAILURE_ACTION_LABELS.extension }}
              </button>
            </div>
          </div>
          <div v-if="error" role="alert" class="callout callout-danger">
            <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <div class="flex-1 min-w-0">
              <p>{{ downloadFailureMessage(error, errorHint, activeSite || undefined) }}</p>
              <button v-if="showExtensionHelp" type="button" class="ui-card-btn modal-btn mt-2" @click="openSiteSettings">
                <IconPuzzle class="w-4 h-4" aria-hidden="true" />{{ FAILURE_ACTION_LABELS.extension }}
              </button>
            </div>
          </div>

        </template>

        <!-- Closed unless RPDL is the best source (see rpdlAutoOpen). The summary
             keeps the count and state visible while it is closed. -->
        <details v-if="!modMode" class="other" :open="rpdlOpen" data-testid="rpdl-section" @toggle="onRpdlToggle">
          <summary class="flex items-center gap-1.5 text-sm cursor-pointer select-none" style="color: var(--text-secondary)">
            <IconChevronRight class="chevron w-4 h-4" aria-hidden="true" />
            <span>{{ rpdlSummaryInfo.count ? t("downloads.picker.rpdl_torrents_count", { number: rpdlSummaryInfo.count }) : t("downloads.picker.rpdl_torrents") }}</span>
            <span v-if="rpdlSummaryInfo.state" class="summary-state" :class="`summary-${rpdlSummaryInfo.tone}`" data-testid="rpdl-summary-state">{{ rpdlSummaryInfo.state }}</span>
          </summary>
          <div class="space-y-2 mt-3">
            <!-- Names the torrent radio group without the count and state. -->
            <span id="rpdl-heading" hidden>{{ t("downloads.picker.rpdl_torrents") }}</span>
            <div v-if="rpdlLoading" class="flex items-center gap-2 text-sm py-2" style="color: var(--text-muted)">
              <IconLoader2 class="w-4 h-4 animate-spin" aria-hidden="true" />{{ t("downloads.picker.searching_rpdl") }}
            </div>
            <div v-else-if="rpdlError" class="callout" :class="rpdlError === RPDL_LOCAL_ONLY_NOTE ? 'callout-warn' : 'callout-danger'" :role="rpdlError === RPDL_LOCAL_ONLY_NOTE ? 'status' : 'alert'">
              <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <div class="flex-1 min-w-0">
                <p>{{ rpdlError }}</p>
                <button type="button" class="ui-card-btn modal-btn mt-3" @click="loadRpdl(true)"><IconRefresh class="w-4 h-4" aria-hidden="true" />{{ rpdlError === RPDL_LOCAL_ONLY_NOTE ? t("downloads.picker.search_rpdl") : t("common.button.retry") }}</button>
              </div>
            </div>
            <p v-else-if="!rpdl?.results?.length" class="text-sm" style="color: var(--text-muted)">{{ t("downloads.picker.no_matching_torrents_on_rpdl") }}</p>
            <template v-else>
              <div v-if="!torrentsChoosable" id="rpdl-sign-in-note" class="callout items-center justify-between gap-3 flex-wrap" data-testid="rpdl-sign-in">
                <div class="flex items-start gap-2 min-w-0">
                  <IconInfoCircle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                  <p>{{ rpdlNoteText }}</p>
                </div>
                <button type="button" class="ui-card-btn modal-btn shrink-0" @click="openRpdlSettings"><IconSettings class="w-4 h-4" aria-hidden="true" />{{ t("downloads.picker.open_rpdl_settings") }}</button>
              </div>
              <div class="torrent-list" role="radiogroup" aria-labelledby="rpdl-heading" :aria-disabled="!torrentsChoosable || undefined" @keydown="onRadioGroupKeydown">
                <button
                  v-for="(torrent, torrentIndex) in rpdl.results"
                  :key="torrent.id"
                  type="button"
                  class="mirror torrent"
                  :class="{ selected: chosenTorrent?.id === torrent.id }"
                  :disabled="!torrentsChoosable"
                  role="radio"
                  :aria-checked="chosenTorrent?.id === torrent.id"
                  :tabindex="torrentTabIndex(torrentIndex)"
                  :aria-describedby="torrentsChoosable ? undefined : 'rpdl-sign-in-note'"
                  @click="chooseTorrent(torrent)"
                >
                  <span class="min-w-0 flex-1 text-left">
                    <span class="block text-sm font-medium truncate" :title="torrent.title">{{ torrent.title }}</span>
                    <span class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs" style="color: var(--text-muted)">
                      <span>{{ formatSize(torrent.size) }}</span>
                      <span>{{ t("downloads.picker.seeders", { seeders: torrent.seeders }) }}</span>
                      <span>{{ t("downloads.picker.leechers", { leechers: torrent.leechers }) }}</span>
                      <span v-if="formatUploadDate(torrent.date)">{{ formatUploadDate(torrent.date) }}</span>
                      <span v-for="mark in rpdlMarks(torrent)" :key="mark.text" class="chip" :class="mark.tone === 'warn' ? 'chip-warn' : 'chip-good'">{{ mark.text }}</span>
                    </span>
                  </span>
                  <span class="radio" aria-hidden="true"><IconCheck v-if="chosenTorrent?.id === torrent.id" class="w-3 h-3" stroke-width="3" /></span>
                </button>
              </div>
              <div v-if="canDownloadTorrent" class="flex flex-wrap items-center gap-2" data-testid="rpdl-export-actions">
                <button type="button" class="ui-card-btn modal-btn" :disabled="exporting || busy" @click="saveTorrentFile"><IconDeviceFloppy class="w-4 h-4" aria-hidden="true" />{{ t("downloads.picker.save_torrent") }}</button>
                <button type="button" class="ui-card-btn modal-btn" :disabled="exporting || busy" @click="copyMagnet"><IconCopy class="w-4 h-4" aria-hidden="true" />{{ t("downloads.picker.copy_magnet") }}</button>
                <IconLoader2 v-if="exporting" class="w-4 h-4 animate-spin" style="color: var(--text-muted)" aria-hidden="true" />
                <p v-if="exportNotice" class="text-xs min-w-0 break-all" style="color: var(--text-secondary)" role="status">{{ exportNotice }}</p>
              </div>
              <div v-if="exportError" class="callout callout-danger" role="alert">
                <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                <p class="break-words min-w-0">{{ exportError }}</p>
              </div>
              <div v-if="sentMessage" class="callout callout-success" role="status">
                <IconCircleCheck class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
                <p class="break-words min-w-0">{{ sentMessage }}</p>
              </div>
            </template>
            <button v-if="!rpdlLoading && !rpdlError" type="button" class="search-again" @click="loadRpdl(true)"><IconRefresh class="w-3.5 h-3.5" aria-hidden="true" />{{ t("downloads.picker.search_rpdl_again") }}</button>
          </div>
        </details>

      </div>

      <footer data-toast-floor class="picker-footer" data-testid="update-download-footer" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
        <button
          type="button"
          class="ui-card-btn modal-btn modal-btn-quiet"
          :class="{ 'footer-wide': loading || !(chosenMirror || onlySuitablePatches) }"
          @click="close"
        >{{ t("common.button.close") }}</button>
        <template v-if="!loading">
          <button v-if="chosenMirror || onlySuitablePatches" type="button" class="ui-card-btn modal-btn" :disabled="busy || exporting" @click="openBrowser"><IconExternalLink class="w-4 h-4 shrink-0" aria-hidden="true" />{{ t("downloads.picker.open_in_browser") }}</button>
          <button
            v-if="canDownloadTorrent && primaryAction === 'send'"
            type="button"
            class="ui-card-btn ui-card-btn--link link-btn footer-wide"
            :disabled="busy || exporting"
            @click="start(true)"
          >{{ t("downloads.picker.download_in_wlib_instead") }}</button>
          <button
            v-if="canDownload || onlySuitablePatches"
            :disabled="!canDownload || busy || exporting"
            @click="start()"
            type="button"
            class="ui-card-btn modal-btn modal-btn-primary footer-wide"
            :class="modMode ? 'ui-card-btn--primary modal-btn-glow' : 'ui-card-btn--play'"
          >
            <IconLoader2 v-if="busy || (exporting && primaryAction === 'send')" class="w-4 h-4 animate-spin" aria-hidden="true" />
            <IconSend v-else-if="primaryAction === 'send'" class="w-4 h-4" aria-hidden="true" />
            <IconDownload v-else class="w-4 h-4" aria-hidden="true" />
            {{ rpdlPrimaryLabel(primaryAction) }}
          </button>
        </template>
      </footer>
    </section>
  </div>
</template>

<style scoped>
/* The controller hints bar takes the bottom 2.5rem of the window (style.css, .app-shell). */
html[data-input="controller"] .picker-layer,
html.tv-mode .picker-layer {
  padding-bottom: 3.5rem;
}
.site-option {
  gap: 0.5rem;
  width: auto;
}
.modal-content {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}
.close-btn { color: var(--text-muted); }
.close-btn:hover { color: var(--text-primary); background: var(--surface-hover); }

/* "Installed 1.0 → 2.0", as in the Updates rows: the old version muted, the new one in the success colour. */
.version-line {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.4rem;
  min-width: 0;
  color: var(--text-muted);
}
.version-line .font-mono { color: var(--text-secondary); min-width: 0; overflow-wrap: anywhere; }
.version-new { color: var(--success-text); }
.version-only { color: var(--text-primary); }

/* Card, radio and chip styles are :deep so the build groups (UpdateBuildGroup.vue) share them. */
:deep(.chip) {
  padding: 0.05rem 0.45rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  font-weight: 500;
  background: var(--bg-overlay);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}
:deep(.chip-good) {
  background: var(--success-bg, var(--bg-overlay));
  color: var(--success-text, var(--text-secondary));
  border-color: var(--success-border, var(--border));
}
:deep(.chip-warn) {
  background: var(--tag-yellow-bg);
  color: var(--tag-yellow-text);
  border-color: var(--tag-yellow-border);
}

.torrent-list { display: grid; gap: 0.5rem; }
:deep(.mirror) {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  padding: 0.6rem 0.75rem;
  border-radius: var(--radius-chip);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  color: var(--text-primary);
  transition: border-color var(--motion-fast) ease, background var(--motion-fast) ease, box-shadow var(--motion-fast) ease;
}
:deep(.mirror:disabled) { opacity: 0.6; cursor: not-allowed; }
:deep(.mirror:hover:not(:disabled)) { background: var(--bg-overlay); border-color: var(--border-hover); }
/* Selected: a 2px accent edge and the filled radio. Keyboard focus: a separate
   neutral ring with a gap, so a focused card that is not chosen never looks chosen.
   No accent tint: muted card text keeps 4.5:1 on the raised fill. */
:deep(.mirror.selected),
:deep(.mirror.selected:hover:not(:disabled)) {
  border-color: var(--brand);
  box-shadow: inset 0 0 0 1px var(--brand);
}
/* Neutral like the tag pills' focus ring (style.css), so it never reads as the accent "selected" edge. */
:deep(.mirror:focus-visible) { outline: 2px solid var(--text-primary); outline-offset: 3px; }
:deep(.radio) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.1rem;
  height: 1.1rem;
  flex-shrink: 0;
  border-radius: 9999px;
  border: 1.5px solid var(--border-hover);
}
:deep(.mirror.selected .radio) {
  background: var(--brand);
  border-color: var(--brand);
  color: var(--on-brand);
}

.other summary { list-style: none; }
.other summary::-webkit-details-marker { display: none; }
.other summary:hover { color: var(--text-primary); }
.chevron { transition: transform var(--motion-fast) ease; }
.other[open] > summary .chevron { transform: rotate(90deg); }
/* The RPDL summary's short state ("Sign in needed", "Matches version"). */
.summary-state {
  margin-left: 0.25rem;
  font-size: 0.75rem;
  color: var(--text-muted);
}
.summary-warn { color: var(--warning-text); }
.summary-good { color: var(--success-text, var(--text-secondary)); }
.search-again {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.25rem 0;
  font-size: 0.8125rem;
  color: var(--text-muted);
}
.search-again:hover { color: var(--text-primary); }

.callout {
  display: flex;
  gap: 0.6rem;
  padding: 0.7rem 0.85rem;
  border-radius: var(--radius-chip);
  font-size: 0.875rem;
  background: var(--bg-raised);
  border: 1px solid var(--border);
  color: var(--text-secondary);
}
.callout-warn { color: var(--warning-text); background: var(--tag-yellow-bg); border-color: var(--tag-yellow-border); }
.callout-danger { color: var(--danger-text); background: var(--danger-bg); border-color: var(--danger-border); }
.callout-success { color: var(--success-text, var(--text-secondary)); background: var(--success-bg, var(--bg-raised)); border-color: var(--success-border, var(--border)); }
/* "Download in wLib instead": the shared text action, at the footer's text size. */
.link-btn { font-size: 0.875rem; }

/* The shared .ui-card-btn set (colours, hover, disabled) at the dialog's text size. */
.modal-btn {
  gap: 0.4rem;
  font-size: 0.875rem;
  line-height: 1.25rem;
  font-weight: 500;
}
.modal-btn-primary { padding-inline: 1.5rem; font-weight: 700; }
/* A mod is no launch action, so it keeps the accent; a game or an update has the Play green. */
.modal-btn-glow { box-shadow: var(--shadow-brand); }
/* Close: the same shape as the other footer buttons, without the fill. */
.modal-btn-quiet { background: transparent; border-color: var(--quiet-button-border, var(--border)); color: var(--text-secondary); }
.modal-btn-quiet:hover:not(:disabled) { background: var(--quiet-button-hover-bg, var(--bg-overlay)); color: var(--button-hover-text, var(--text-primary)); }
.modal-btn-small { padding: 0.25rem 0.6rem; font-size: 0.8125rem; line-height: 1rem; }

/* One row on wide windows. Below 640px: Close and Open in browser share a row,
   the torrent fallback link and the primary button take full rows under them,
   in DOM (and tab) order. Labels never break inside a button. */
.picker-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 0.75rem;
  padding: 1rem 1.5rem;
}
.picker-footer > * { white-space: nowrap; min-height: 2.5rem; }
.picker-footer > .link-btn { min-height: 0; }
@media (max-width: 639px) {
  .picker-footer {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.5rem;
    padding: 0.75rem 1rem;
  }
  .picker-footer > .footer-wide { grid-column: 1 / -1; }
  .picker-footer > .link-btn { justify-self: center; padding: 0.25rem 0; }
  .picker-footer > .modal-btn { padding-inline: 0.75rem; }
}

</style>
