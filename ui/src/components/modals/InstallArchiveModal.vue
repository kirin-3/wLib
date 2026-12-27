<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useTemplateRef, watch } from "vue";
import { IconAlertTriangle, IconCheck, IconFolderOpen, IconLoader2, IconX } from "@tabler/icons-vue";
import {
  api,
  type AddedGameFilesResponse,
  type ArchiveInstallResponse,
  type GameRecord,
  type LibraryFolder,
  type InstallDestinationOptions,
  type InstallSourceKind,
  type OldVersionChoice,
  type PartInstallPlan,
  type PruneVersionPreview,
  type SourceHint,
  type UpdateOldVersionSetting,
  type UpdateModMismatch,
} from "../../services/api";
import { notify, notifyError } from "../../utils/toast";
import { formatVersionTag } from "../../utils/updateTrial";
import { addedFilesResultLines, updateModsToast } from "../../utils/addedFiles";
import { updateModLines } from "../../utils/gameMods";
import { useVersionDefault } from "../../composables/useVersionDefault";
import { useOpenGameMods } from "../../composables/useOpenGameMods";
import { useModalKeyboard } from "../../utils/modalKeyboard";
import { SINGLE_FILE_NOTE, choicesAfterInspect, createInstallPreview, deleteSourceLabel, formatInstallError, installVersionDefault, knownInstallVersion, mergeArchiveFields, openInstallArchive, planReasonText, plannedChoice, preselectLibraryFolder, formatLibraryFreeSpace, resolveOldVersionChoice, singleFileWarnings, type InstallArchiveSeed, type InstallChoice } from "../../utils/installArchive";
import { samePart } from "../../utils/gameParts";
import { defaultTargetLabel, formatVersionTargetLabel, getUpdatableLaunchTargets, isInstalled } from "../../utils/libraryGames";
import AddedFilesSection from "../AddedFilesSection.vue";
import PathStatus from "../PathStatus.vue";

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{
  game?: GameRecord | null;
  anotherVersion?: boolean;
  preselectedArchive?: string;
  archivePassword?: string;
  /** The version a queued download fetched; it wins over the game's latest version. */
  downloadVersion?: string;
  /** The part (season, episode) that a queued download names, and whether it has the current release. */
  downloadPart?: string;
  downloadPartCurrent?: boolean;
  seed?: InstallArchiveSeed | undefined;
}>();
const emit = defineEmits<{ installed: [archivePath: string] }>();
const { makeVersionTargetDefault } = useVersionDefault();
const openGameMods = useOpenGameMods();

type Phase = "pick" | "inspecting" | "ready" | "installing" | "done";

const phase = ref<Phase>("pick");
const archive = ref("");
const archivePassword = ref("");
const title = ref("");
const version = ref("");
const installChoice = ref<InstallChoice>("update");
const addingVersion = computed(() => installChoice.value === "version");
const addingPart = computed(() => installChoice.value === "part");
// Another part or version goes into a folder of its own and replaces nothing.
const adding = computed(() => addingPart.value || addingVersion.value);
// The user chose before the first file was read; the plan of that file does not change it.
let choiceEdited = false;
const partPlan = ref<PartInstallPlan | undefined>();
/** The part that the download or the file name names, and whether it is the thread's current one. */
const filePart = ref("");
const filePartCurrent = ref(false);
const fileVersion = ref("");
const partName = ref("");
const installedPartName = ref("");
const makeDefault = ref(false);
const partNameProblem = ref("");
const planReason = computed(() => installChoice.value === "" ? planReasonText(partPlan.value) : "");
const asksInstalledName = computed(() => addingPart.value && partPlan.value?.installed_name_required === true);
const customVersionName = ref<string | null>(null);
const versionName = computed({
  get: () => customVersionName.value ?? (version.value.trim() ? formatVersionTargetLabel(version.value) : ""),
  set: (name: string) => { customVersionName.value = name; },
});
const creator = ref("");
const engine = ref("");
const coverImage = ref("");
const siteTags = ref<string[]>();
const tags = ref<string | string[]>("");
const rating = ref("");
const enginePending = ref(false);
const lookupMessage = ref("");
const lookupLoading = ref(false);
const previewError = ref("");
type DetailField = "title" | "version" | "creator" | "engine";
const edited = new Set<DetailField>();
let lookupRequestId = 0;
let lastLookupUrl = "";
const requestSeed = ref<InstallArchiveSeed | undefined>();
const engineOptions = ["ADRIFT", "Flash", "Godot", "HTML", "Java", "Others", "QSP", "RAGS", "Ren'Py", "RPGM", "Tads", "Unity", "Unreal Engine", "WebGL", "Wolf RPG"];

const f95Url = ref("");
const destination = ref("");
const toolError = ref("");
const oldFolder = ref("");
const removable = ref(false);
const removeReason = ref("");
const canKeepOldVersion = ref(false);
const pruneVersions = ref<PruneVersionPreview[]>([]);
const mismatchedMods = ref<UpdateModMismatch[]>([]);
// Choice when keep is offered (preselected from Settings); checkbox fallback otherwise.
// A folder that cannot be removed stays on disk ("leave") on remove, and disables "try"
// in favor of "keep" when "try" was preselected.
const oldVersionChoice = ref<UpdateOldVersionSetting>("remove");
const removeOld = ref(true);
const prunedTrialVersion = computed(() => pruneVersions.value.find((item) => item.is_update_trial) ?? null);
const currentInstalledLabel = computed(() => formatVersionTag(target.value?.version) || "the installed version");
const effectiveRadioChoice = computed<OldVersionChoice>(() =>
  resolveOldVersionChoice({
    canKeep: true,
    choice: oldVersionChoice.value,
    removable: removable.value,
    removeOld: removeOld.value,
  }),
);
const removeOldChecked = computed(() => removable.value && removeOld.value);
const onRemoveOldChange = (event: Event) => {
  if (event.target instanceof HTMLInputElement) removeOld.value = event.target.checked;
};
const effectiveOldVersion = computed<OldVersionChoice>(() =>
  resolveOldVersionChoice({
    canKeep: canKeepOldVersion.value,
    choice: oldVersionChoice.value,
    removable: removable.value,
    removeOld: removeOld.value,
  }),
);
const deleteArchive = ref(false);
// Set by the preview: a folder from a finished torrent, and whether its torrent still shares the files.
const sourceKind = ref<InstallSourceKind>("archive");
const sourceHints = ref<SourceHint[]>([]);
const fileWarnings = computed(() => singleFileWarnings(sourceHints.value, !target.value));
const torrentSource = ref(false);
const browserFile = ref(false);
const torrentSeeding = ref(false);
const libraryFolder = ref("");
const libraryFolders = ref<LibraryFolder[]>([]);
const folderEdited = ref(false);
const targetId = ref<number | null>(null);
const updatableTargets = computed(() => getUpdatableLaunchTargets(target.value?.launch_targets));
const replacedTarget = computed(() => updatableTargets.value.find((item) => item.id === targetId.value));
// The update replaces a part with another one, which is easy to do by mistake.
const replacedPart = computed(() => {
  if (installChoice.value !== "update" || !filePart.value || isUninstalledTarget.value) return "";
  const name = targetId.value === null
    ? target.value?.default_target_label?.trim() || partPlan.value?.installed_name || ""
    : replacedTarget.value?.label ?? "";
  return name && !samePart(name, filePart.value) ? name : "";
});
const ownTargetsInside = ref<string[]>([]);
const libraryFolderMissing = ref(false);
// The game being updated lies outside every listed library folder.
const outsideLibraryFolders = ref(false);
const suggestedLibraryFolder = ref("");
const addingLibraryFolder = ref(false);
const addLibraryFolderError = ref("");
const inspectError = ref("");
const installError = ref("");
// Launch files in the archive, listed when an update could not pick one.
const launchCandidates = ref<string[]>([]);
const installStage = ref("");
const installDone = ref(0);
const installTotal = ref(0);
const installCancellable = ref(false);
const cancelRequested = ref(false);
// Whole percent of the archive extracted or the file copied, or null while the size is unknown.
const installPercent = computed(() =>
  (installStage.value === "extracting" || (sourceKind.value === "file" && installStage.value === "copying")) && installTotal.value > 0
    ? Math.min(99, Math.floor((installDone.value / installTotal.value) * 100))
    : null,
);
const cancelInstall = async () => {
  if (!installCancellable.value || cancelRequested.value) return;
  cancelRequested.value = true;
  try {
    const res = await api.cancelArchiveInstall();
    if (res?.success === false) {
      cancelRequested.value = false;
      notifyError(res.error || "The install could not be cancelled.");
    }
  } catch (e) {
    cancelRequested.value = false;
    notifyError(e instanceof Error ? e.message : String(e));
  }
};
const result = ref<ArchiveInstallResponse | null>(null);
// Set when an install was added without a launch file and the user picked one.
const chosenExe = ref("");
const choosingExe = ref(false);
const chooseExeError = ref("");
const chooseExecutable = async () => {
  const gameId = result.value?.game_id;
  if (choosingExe.value || typeof gameId !== "number") return;
  choosingExe.value = true;
  chooseExeError.value = "";
  try {
    const path = await api.browseFile(String(result.value?.destination || ""));
    if (!path || result.value?.game_id !== gameId) return;
    const res = await api.updateGame(gameId, { exe_path: path });
    if (res && res.success === false) {
      chooseExeError.value = res.error || "Could not save the executable.";
      return;
    }
    chosenExe.value = path;
  } catch (e) {
    chooseExeError.value = e instanceof Error ? e.message : String(e);
  } finally {
    choosingExe.value = false;
  }
};
const duplicateGameId = ref<number | null>(null);
const inspecting = ref(false);

// The game the form was seeded for. Hosted once in App.vue, a new request can
// change props.game while the dialog is open (or installing); every read below
// goes through this snapshot so the header, inspect and install never mix games.
const target = ref<GameRecord | null>(null);
const seededArchive = ref("");
const seededArchivePassword = ref("");
const seededVersion = ref("");
const seededPart = ref("");
const seededPartCurrent = ref(false);
let seededAnotherVersion = false;
const isUpdate = computed(() => !!target.value);
// An uninstalled game has no installed files: the archive installs it, not an update.
const isUninstalledTarget = computed(() => !!target.value && !isInstalled(target.value));
// The user still has to say what the files are.
const undecided = computed(() => isUpdate.value && !isUninstalledTarget.value && installChoice.value === "");
const selectedFolderUnavailable = computed(() =>
  libraryFolders.value.some((folder) => folder.path === libraryFolder.value && !folder.available),
);
// The backend checks used names; an empty field needs no answer from it.
const partNameError = computed(() => {
  if (!addingPart.value) return "";
  if (!partName.value.trim()) return "Enter a name for the new part.";
  if (asksInstalledName.value && !installedPartName.value.trim()) return "Enter the name of the installed part.";
  return partNameProblem.value;
});
// The install that an update replaces ("" when it replaces none). Its added
// files are looked up apart from the archive, because a slow drive can need long.
const replacedInstall = computed(() =>
  isOpen.value && target.value && !isUninstalledTarget.value && installChoice.value === "update" &&
  (phase.value === "ready" || phase.value === "installing")
    ? `${target.value.id}:${targetId.value ?? ""}`
    : "",
);
const addedFiles = ref<{ install: string; answer: AddedGameFilesResponse } | null>(null);
const keepAddedFiles = ref(true);
let keepChosenFor = "";
/** The answer for the install that is replaced now; null while wLib looks. */
const addedFilesAnswer = computed(() =>
  addedFiles.value?.install === replacedInstall.value ? addedFiles.value.answer : null,
);
const ADDED_FILES_UNKNOWN: AddedGameFilesResponse = {
  success: false, status: "unavailable", timed_out: false, can_keep: true,
  count: 0, size: 0, files: [], changed_count: 0, changed: [], not_kept_count: 0, not_kept: [],
};
watch(replacedInstall, async (install) => {
  addedFiles.value = null;
  const gameId = target.value?.id;
  if (!install || gameId === undefined) return;
  if (install !== keepChosenFor) {
    keepChosenFor = install;
    keepAddedFiles.value = true;
  }
  let answer = ADDED_FILES_UNKNOWN;
  try {
    const result = await api.getAddedGameFiles(gameId, targetId.value);
    if (result.success) answer = result;
  } catch (e) {
    console.error("Failed to look for added files", e);
  }
  // An answer for a target that is not selected any more is dropped.
  if (install === replacedInstall.value) addedFiles.value = { install, answer };
});
const canInstall = computed(
  () =>
    phase.value === "ready" &&
    // The user sees the added files before the update can remove them.
    (!replacedInstall.value || addedFilesAnswer.value !== null) &&
    archive.value.trim() !== "" &&
    title.value.trim() !== "" &&
    !undecided.value &&
    (!addingVersion.value || !!versionName.value.trim()) &&
    (!addingPart.value || (!!partName.value.trim() && !partNameProblem.value)) &&
    (!asksInstalledName.value || !!installedPartName.value.trim()) &&
    (!isUpdate.value || isUninstalledTarget.value || !!destination.value) &&
    !toolError.value &&
    !libraryFolderMissing.value &&
    libraryFolders.value.some((folder) => folder.path === libraryFolder.value && folder.available) &&
    !inspecting.value &&
    !lookupLoading.value,
);

const close = () => {
  if (phase.value === "installing" || inspecting.value) return;
  isOpen.value = false;
};

const modalRef = useTemplateRef<HTMLElement>("modalRef");
useModalKeyboard(modalRef, () => isOpen.value, close);

let inspectRequestId = 0;
// Title and version guessed from the current archive's file name.
let archiveGuess = { title: "", version: "" };
// The source of the last successful inspection; its checkbox choices are kept.
let inspectedArchive = "";
// Inspection protects staged downloads from cleanup while the dialog holds them.
let heldArchive = "";

const releaseHeldArchive = () => {
  const path = heldArchive;
  heldArchive = "";
  if (path) return api.releaseDownloadArchive(path);
};

const reset = () => {
  inspectRequestId++;
  void releaseHeldArchive();
  inspectedArchive = "";
  archiveGuess = { title: "", version: "" };
  lookupRequestId++;
  lastLookupUrl = "";
  preview.cancel();
  edited.clear();
  engine.value = "";
  coverImage.value = "";
  tags.value = "";
  siteTags.value = undefined;
  rating.value = "";
  enginePending.value = false;
  lookupMessage.value = "";
  lookupLoading.value = false;
  previewError.value = "";
  phase.value = "pick";
  archive.value = "";
  archivePassword.value = "";
  title.value = "";
  version.value = "";
  creator.value = "";
  f95Url.value = "";
  destination.value = "";
  installChoice.value = "update";
  choiceEdited = false;
  partPlan.value = undefined;
  filePart.value = "";
  filePartCurrent.value = false;
  fileVersion.value = "";
  partName.value = "";
  installedPartName.value = "";
  makeDefault.value = false;
  partNameProblem.value = "";
  toolError.value = "";
  oldFolder.value = "";
  removable.value = false;
  removeReason.value = "";
  canKeepOldVersion.value = false;
  pruneVersions.value = [];
  mismatchedMods.value = [];
  oldVersionChoice.value = "remove";
  removeOld.value = true;
  deleteArchive.value = false;
  sourceKind.value = "archive";
  sourceHints.value = [];
  torrentSource.value = false;
  browserFile.value = false;
  torrentSeeding.value = false;
  libraryFolder.value = "";
  libraryFolders.value = [];
  folderEdited.value = false;
  targetId.value = null;
  addedFiles.value = null;
  keepAddedFiles.value = true;
  keepChosenFor = "";
  ownTargetsInside.value = [];
  libraryFolderMissing.value = false;
  outsideLibraryFolders.value = false;
  suggestedLibraryFolder.value = "";
  addingLibraryFolder.value = false;
  addLibraryFolderError.value = "";
  inspectError.value = "";
  installError.value = "";
  launchCandidates.value = [];
  installStage.value = "";
  result.value = null;
  chosenExe.value = "";
  choosingExe.value = false;
  chooseExeError.value = "";
  duplicateGameId.value = null;
  inspecting.value = false;
};

const preview = createInstallPreview(
  (options: InstallDestinationOptions) => api.previewInstallDestination(options),
  (info) => {
    destination.value = info.destination;
    enginePending.value = info.engine_pending;
    if (typeof info.can_keep_old_version === "boolean") {
      canKeepOldVersion.value = info.can_keep_old_version;
    }
    if (Array.isArray(info.mismatched_mods)) {
      mismatchedMods.value = info.mismatched_mods;
    }
    partNameProblem.value = info.part_name_problem || "";
    previewError.value = info.error || "";
  },
  () => {
    destination.value = "";
    previewError.value = "Could not preview the destination folder.";
  },
);
const installMode = (): Pick<InstallDestinationOptions, "mode" | "version_name" | "part_name" | "installed_part_name"> => {
  if (addingVersion.value) return { mode: "version", version_name: versionName.value.trim() };
  if (addingPart.value) {
    return {
      mode: "part",
      part_name: partName.value.trim(),
      ...(asksInstalledName.value ? { installed_part_name: installedPartName.value.trim() } : {}),
    };
  }
  return { mode: target.value ? "update" : "new", ...(filePart.value ? { part_name: filePart.value } : {}) };
};

const updatePreview = () => {
  if (!isOpen.value || phase.value === "installing" || phase.value === "done") return;
  // Nothing installs before the new folder and the names were checked.
  if (adding.value) destination.value = "";
  if (installChoice.value === "") {
    preview.cancel();
    destination.value = "";
    return;
  }
  preview.schedule({
    ...installMode(),
    title: title.value,
    version: version.value,
    creator: creator.value,
    engine: engine.value,
    game_id: target.value?.id,
    target_id: targetId.value,
    old_folder: oldFolder.value,
    library_folder: libraryFolder.value,
  });
};
watch([title, version, creator, engine, libraryFolder, installChoice, versionName, partName, installedPartName], updatePreview);

/** The version field follows the part and the choice until the user types a version. */
const applyVersionDefault = () => {
  if (!target.value || edited.has("version")) return;
  const installedVersion = target.value.version?.trim() ?? "";
  const replacedVersion = targetId.value === null ? target.value.default_target_version ?? installedVersion : replacedTarget.value?.version?.trim() ?? "";
  version.value = installVersionDefault({
    choice: installChoice.value,
    part: filePart.value,
    partCurrent: filePartCurrent.value,
    // An ordinary target has no version of its own: its update is the game's update.
    replacesRelease: isUninstalledTarget.value || replacedVersion.trim() === installedVersion || (replacedTarget.value ? !replacedTarget.value.version_kind : false),
    fileVersion: fileVersion.value,
    threadVersion: knownInstallVersion(seededVersion.value, target.value.latest_version),
  });
};
/** Selects the target an update replaces; true when the archive must be inspected again for it. */
const selectTarget = (id: number | null): boolean => {
  if (targetId.value === id) return false;
  targetId.value = id;
  return !!archive.value.trim();
};
const onChoice = () => {
  choiceEdited = true;
  destination.value = "";
  const id = installChoice.value === "update" ? partPlan.value?.target_id ?? null : null;
  if (selectTarget(id)) void inspect();
  else applyVersionDefault();
};
const onTargetChange = () => {
  void inspect();
};

const lookupDetails = async () => {
  const url = f95Url.value.trim();
  // A seed with a title carries the thread's details already. One without (a manual
  // Add game form whose link is not in the catalog) still reads the thread.
  if (isUpdate.value || requestSeed.value?.title.trim() || !url || url === lastLookupUrl || phase.value === "installing") return;
  lastLookupUrl = url;
  const requestId = ++lookupRequestId;
  lookupLoading.value = true;
  lookupMessage.value = "";
  try {
    const info = await api.lookupThreadDetails(url);
    if (requestId !== lookupRequestId || !isOpen.value || f95Url.value.trim() !== url) return;
    if (!info.success) throw new Error(info.error || "Thread unavailable");
    const fields = mergeArchiveFields(
      { title: title.value, version: version.value, creator: creator.value, engine: engine.value },
      { title: info.title || "", version: info.version || "", creator: info.creator || "", engine: info.engine || "" },
      edited,
    );
    title.value = fields.title;
    version.value = fields.version;
    creator.value = fields.creator;
    engine.value = fields.engine;
    coverImage.value = info.cover_image || "";
    tags.value = info.tags || "";
    siteTags.value = undefined;
  } catch (error) {
    if (requestId !== lookupRequestId || !isOpen.value || f95Url.value.trim() !== url) return;
    lookupMessage.value = "Thread details could not be loaded. You can still install using the details above.";
    console.error("Failed to load thread details", error);
  } finally {
    if (requestId === lookupRequestId) lookupLoading.value = false;
  }
};
// Invalidate as soon as the URL is edited, before a new commit starts a lookup.
watch(f95Url, () => {
  lookupRequestId++;
  lookupLoading.value = false;
  lookupMessage.value = "";
  lastLookupUrl = "";
  if (!requestSeed.value && !isUpdate.value) {
    coverImage.value = "";
    tags.value = "";
  }
}, { flush: "sync" });

const loadLibraryFolder = async () => {
  try {
    const [settings, folders] = await Promise.all([api.getSettings(), api.listLibraryFolders()]);
    if (!isOpen.value) return;
    libraryFolders.value = folders;
    if (!libraryFolder.value) libraryFolder.value = settings?.library_folder || "";
    libraryFolderMissing.value = !libraryFolder.value.trim();
  } catch (e) {
    console.error("Failed to load library folder", e);
  }
};

const inspect = async () => {
  const path = archive.value.trim();
  // A newer inspect supersedes any in-flight one via inspectRequestId.
  if (!path) {
    void releaseHeldArchive();
    return;
  }
  const requestId = ++inspectRequestId;
  inspecting.value = true;
  phase.value = "inspecting";
  inspectError.value = "";
  installError.value = "";
  launchCandidates.value = [];
  duplicateGameId.value = null;
  try {
    if (heldArchive && heldArchive !== path) {
      await releaseHeldArchive();
      if (requestId !== inspectRequestId || !isOpen.value) return;
    }
    const info = await api.inspectArchive(path, target.value?.id ?? null, targetId.value, folderEdited.value ? libraryFolder.value : null, seededPart.value || null, seededPart.value ? seededPartCurrent.value : null);
    const staged = info?.downloaded_by_wlib || info?.torrent_source;
    if (requestId !== inspectRequestId || !isOpen.value) {
      if (staged && path !== heldArchive) void api.releaseDownloadArchive(path);
      return;
    }
    // The field was edited without committing; wait for its change event.
    if (archive.value.trim() !== path) {
      if (staged && path !== heldArchive) void api.releaseDownloadArchive(path);
      phase.value = "pick";
      return;
    }
    if (!info?.success) {
      inspectError.value = info?.error || "Could not read the file.";
      phase.value = "pick";
      return;
    }
    if (staged) heldArchive = path;
    sourceKind.value = info.source_kind ?? "archive";
    sourceHints.value = info.source_hints ?? [];
    torrentSource.value = !!info.torrent_source;
    browserFile.value = !!info.browser_file;
    torrentSeeding.value = !!info.torrent_seeding;
    // Defaults apply only to a new source; a re-inspection keeps the user's choices.
    // Torrent files are removed with the torrent, never by the install checkbox.
    const firstFile = inspectedArchive === "";
    const newSource = path !== inspectedArchive;
    const choices = choicesAfterInspect(
      !newSource
        ? {
            removeOld: removeOld.value,
            oldVersionChoice: oldVersionChoice.value,
            deleteArchive: deleteArchive.value,
          }
        : null,
      info.downloaded_by_wlib,
      torrentSource.value,
      info.old_version_default,
      fileWarnings.value.length > 0,
    );
    inspectedArchive = path;
    removeOld.value = choices.removeOld;
    oldVersionChoice.value = choices.oldVersionChoice;
    deleteArchive.value = !browserFile.value && choices.deleteArchive;
    // A guess from a previously picked archive is replaced; thread, seed and typed values are kept.
    const replaceable = (field: "title" | "version", value: string) =>
      !edited.has(field) && (!value.trim() || value === archiveGuess[field]);
    if (replaceable("title", title.value)) title.value = isUpdate.value ? (target.value?.title || info.title || "") : (info.title || "");
    if (newSource) {
      partPlan.value = info.part_plan;
      filePart.value = info.part_name || "";
      filePartCurrent.value = info.part_current === true;
      fileVersion.value = info.file_version ?? info.version ?? "";
      partName.value = info.part_plan?.name || filePart.value;
      installedPartName.value = info.part_plan?.installed_name || "";
      makeDefault.value = info.part_plan?.make_default === true;
      if (target.value && !isUninstalledTarget.value) {
        if (!seededAnotherVersion && !(firstFile && choiceEdited)) installChoice.value = plannedChoice(info.part_plan);
        if (selectTarget(installChoice.value === "update" ? info.part_plan?.target_id ?? null : null)) {
          // The folder, saves and mods of the part that is replaced.
          void inspect();
          return;
        }
      }
    }
    if (target.value) applyVersionDefault();
    else if (replaceable("version", version.value)) version.value = info.version || "";
    archiveGuess = { title: info.title || "", version: info.version || "" };
    if (!engine.value.trim() && !edited.has("engine")) engine.value = info.engine || "";
    if (!creator.value.trim() && !edited.has("creator")) creator.value = isUpdate.value ? (target.value?.developer || info.creator || "") : (info.creator || "");
    libraryFolder.value = preselectLibraryFolder(libraryFolder.value, info.library_folder, folderEdited.value);
    ownTargetsInside.value = info.own_targets_inside || [];
    outsideLibraryFolders.value = !!info.outside_library_folders;
    suggestedLibraryFolder.value = info.suggested_library_folder || "";
    destination.value = info.destination || "";
    enginePending.value = !!info.engine_pending;
    toolError.value = info.tool_error || "";
    oldFolder.value = info.old_folder || "";
    removable.value = !!info.removable;
    removeReason.value = info.remove_reason || "";
    canKeepOldVersion.value = !!info.can_keep_old_version;
    pruneVersions.value = Array.isArray(info.prune_versions) ? info.prune_versions : [];
    mismatchedMods.value = Array.isArray(info.mismatched_mods) ? info.mismatched_mods : [];
    phase.value = "ready";
    updatePreview();
  } catch (e) {
    if (requestId !== inspectRequestId || !isOpen.value) return;
    inspectError.value = e instanceof Error ? e.message : String(e);
    phase.value = "pick";
  } finally {
    if (requestId === inspectRequestId) {
      inspecting.value = false;
    }
  }
};

// The archive belongs to a game already in the library (often a wishlisted
// one): reopen the dialog for that game with the same archive.
const installIntoDuplicate = () => {
  const gameId = duplicateGameId.value;
  const path = archive.value.trim();
  if (gameId === null || phase.value === "installing") return;
  openInstallArchive({
    gameId,
    archivePath: path,
    ...(archivePassword.value ? { archivePassword: archivePassword.value } : {}),
  });
};

const browseArchive = async () => {
  try {
    const path = await api.browseArchiveFile(archive.value, true);
    if (path && isOpen.value) {
      archive.value = path;
      await inspect();
    }
  } catch (e) {
    console.error("Failed to browse archive", e);
  }
};

// Adds a folder to the library folders without changing the default folder,
// selects it, and inspects again so the destination preview follows.
const addLibraryFolder = async (path: string) => {
  if (!path || addingLibraryFolder.value) return;
  addingLibraryFolder.value = true;
  addLibraryFolderError.value = "";
  try {
    const before = libraryFolders.value.map((folder) => folder.path);
    const defaultFolder = libraryFolders.value.find((folder) => folder.is_default)?.path || "";
    const res = await api.saveSettings({
      library_folders: before.includes(path) ? before : [...before, path],
      library_folder: defaultFolder || path,
    });
    if (!isOpen.value) return;
    if (res?.success === false) throw new Error(res.error || "Could not add the library folder");
    const after = await api.listLibraryFolders();
    if (!isOpen.value) return;
    libraryFolders.value = after;
    // The backend may store a canonical spelling of the path.
    libraryFolder.value = after.find((folder) => !before.includes(folder.path))?.path ?? path;
    libraryFolderMissing.value = false;
    folderEdited.value = true;
    await inspect();
  } catch (e) {
    addLibraryFolderError.value = e instanceof Error ? e.message : String(e);
  } finally {
    addingLibraryFolder.value = false;
  }
};

const chooseFolderToAdd = async () => {
  try {
    const path = await api.browseDirectory(suggestedLibraryFolder.value || libraryFolder.value);
    if (path && isOpen.value) await addLibraryFolder(path);
  } catch (e) {
    addLibraryFolderError.value = e instanceof Error ? e.message : String(e);
  }
};

const browseLibraryFolder = async () => {
  try {
    const path = await api.browseDirectory(libraryFolder.value);
    if (!path || !isOpen.value) return;
    const res = await api.saveSettings({ library_folder: path, library_folders: [path] });
    if (!isOpen.value) return;
    if (res?.success === false) throw new Error(res.error || "Could not save library folder");
    libraryFolder.value = path;
    libraryFolders.value = await api.listLibraryFolders();
    libraryFolderMissing.value = false;
    if (archive.value.trim()) await inspect();
  } catch (e) {
    if (isOpen.value) {
      notifyError(e instanceof Error ? e.message : String(e));
    }
  }
};

// Recursive setTimeout so status requests never overlap; bumping pollId cancels the loop.
let pollId = 0;
let pollTimer: ReturnType<typeof setTimeout> | null = null;

const stopPolling = () => {
  pollId++;
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
};

const pollStatus = () => {
  stopPolling();
  const id = pollId;
  const tick = async () => {
    try {
      const status = await api.getArchiveInstallStatus();
      if (id !== pollId || phase.value !== "installing") return;
      if (status?.stage) installStage.value = status.stage;
      installDone.value = status?.done ?? 0;
      installTotal.value = status?.total ?? 0;
      installCancellable.value = Boolean(status?.cancellable);
    } catch (e) {
      console.error("Failed to poll install status", e);
    }
    if (id !== pollId || phase.value !== "installing") return;
    pollTimer = setTimeout(() => {
      pollTimer = null;
      if (id === pollId && phase.value === "installing") void tick();
    }, 500);
  };
  void tick();
};

onBeforeUnmount(() => {
  stopPolling();
  preview.cancel();
  lookupRequestId++;
  inspectRequestId++;
  if (phase.value !== "installing") void releaseHeldArchive();
});

const install = async (exeRelpath = "") => {
  if (!canInstall.value) return;
  preview.cancel();
  lookupRequestId++;
  phase.value = "installing";
  installError.value = "";
  launchCandidates.value = [];
  installStage.value = "starting";
  installDone.value = installTotal.value = 0;
  installCancellable.value = true;
  cancelRequested.value = false;
  duplicateGameId.value = null;
  pollStatus();
  try {
    const res = await api.installArchive({
      ...installMode(),
      ...(filePart.value ? { part_current: filePartCurrent.value } : {}),
      make_default: addingPart.value ? makeDefault.value : undefined,
      expected_destination: adding.value ? destination.value : undefined,
      archive_path: archive.value.trim(),
      game_id: target.value?.id ?? undefined,
      title: title.value.trim(),
      version: version.value.trim(),
      creator: creator.value.trim(),
      engine: engine.value.trim(),
      cover_image: coverImage.value,
      dropped_cover_stage: target.value ? undefined : requestSeed.value?.droppedCoverStage,
      tags: tags.value,
      site_tags: target.value ? undefined : siteTags.value,
      cleared_fields: target.value ? undefined : requestSeed.value?.clearedFields,
      rating: rating.value,
      f95_url: adding.value ? "" : f95Url.value.trim(),
      ownership: target.value ? undefined : requestSeed.value?.ownership,
      collections: target.value ? undefined : requestSeed.value?.collections,
      lc_url: target.value ? undefined : requestSeed.value?.lcUrl,
      lc_dismissed: target.value ? undefined : requestSeed.value?.lcDismissed,
      screenshots: target.value ? undefined : requestSeed.value?.screenshots,
      thread_completed: target.value ? undefined : requestSeed.value?.threadCompleted,
      thread_onhold: target.value ? undefined : requestSeed.value?.threadOnhold,
      thread_abandoned: target.value ? undefined : requestSeed.value?.threadAbandoned,
      thread_states_seen_at: target.value ? undefined : requestSeed.value?.threadStatesSeenAt,
      links: requestSeed.value?.links,
      personal_bookmarks: target.value ? undefined : requestSeed.value?.personalBookmarks,
      library_folder: libraryFolder.value || undefined,
      target_id: targetId.value,
      old_version: adding.value ? "leave" : effectiveOldVersion.value,
      remove_old: !adding.value && effectiveOldVersion.value === "remove",
      keep_added_files: addedFilesAnswer.value?.count && !keepAddedFiles.value ? false : undefined,
      delete_archive: !torrentSource.value && !browserFile.value && deleteArchive.value,
      source_kind: sourceKind.value,
      exe_relpath: exeRelpath || undefined,
      archive_password: sourceKind.value === "archive" && archivePassword.value ? archivePassword.value : undefined,
    });
    if (!res?.success) {
      installError.value = formatInstallError(res);
      launchCandidates.value = Array.isArray(res?.launch_candidates) ? res.launch_candidates : [];
      const payload = res as unknown as Record<string, unknown>;
      duplicateGameId.value =
        typeof payload?.game_id === "number" ? payload.game_id : null;
      phase.value = "ready";
      if (adding.value) updatePreview();
      return;
    }
    if (res.cover_error) notify(`The game was installed without its local cover. ${res.cover_error}`, "error");
    result.value = res;
    phase.value = "done";
    emit("installed", archive.value.trim());
    const installed = res.installed_target;
    if (installed) {
      notify(`Installed ${installed.label} in a separate folder.`, "success", title.value.trim(), {
        label: "Make default",
        run: () => void makeVersionTargetDefault(installed),
      });
    }
    const modsMessage = updateModsToast(res);
    if (modsMessage && typeof res.game_id === "number") {
      const modsGameId = res.game_id;
      notify(modsMessage, "info", title.value.trim(), {
        label: "Review mods",
        run: () => void openGameMods(modsGameId),
      });
    }
  } catch (e) {
    installError.value = e instanceof Error ? e.message : String(e);
    phase.value = "ready";
  } finally {
    stopPolling();
    installStage.value = "";
    installCancellable.value = false;
    cancelRequested.value = false;
  }
};

// Runs the update again with the launch file the user chose from the list.
const installWithExecutable = (relativePath: string) => {
  void install(relativePath);
};

const seedForm = () => {
  reset();
  target.value = props.game ?? null;
  customVersionName.value = null;
  seededAnotherVersion = !!props.anotherVersion;
  installChoice.value = seededAnotherVersion && !!target.value && isInstalled(target.value) ? "version" : "update";
  seededArchive.value = props.preselectedArchive || "";
  seededArchivePassword.value = props.archivePassword || "";
  archivePassword.value = seededArchivePassword.value;
  seededVersion.value = props.downloadVersion || "";
  seededPart.value = props.downloadPart || "";
  seededPartCurrent.value = props.downloadPartCurrent === true;
  requestSeed.value = props.seed;
  if (target.value) {
    title.value = target.value.title || "";
    creator.value = target.value.developer || "";
    engine.value = target.value.engine || "";
    f95Url.value = target.value.f95_url || "";
    // The installed version is never the update's version. A queued download's own
    // version comes first, so a newer version found later does not label these files.
    version.value = seededPart.value && !seededPartCurrent.value ? "" : knownInstallVersion(seededVersion.value, target.value.latest_version);
  }
  else if (requestSeed.value) {
    const values = requestSeed.value;
    title.value = values.title;
    version.value = values.version;
    creator.value = values.creator;
    engine.value = values.engine;
    f95Url.value = values.f95Url;
    coverImage.value = values.coverImage;
    tags.value = values.tags;
    siteTags.value = values.siteTags;
    rating.value = values.rating;
  }
  const requestId = inspectRequestId;
  void loadLibraryFolder().then(() => {
    if (!isOpen.value || requestId !== inspectRequestId) return;
    void lookupDetails();
    if (seededArchive.value) {
      archive.value = seededArchive.value;
      void inspect();
    }
  });
};

const hasPendingRequest = () =>
  (props.game?.id ?? null) !== (target.value?.id ?? null) ||
  (props.preselectedArchive || "") !== seededArchive.value ||
  (props.archivePassword || "") !== seededArchivePassword.value ||
  (props.downloadVersion || "") !== seededVersion.value ||
  (props.downloadPart || "") !== seededPart.value ||
  !!props.anotherVersion !== seededAnotherVersion ||
  props.seed !== requestSeed.value;

// Re-seed when the dialog opens or a new request (another game or archive) lands
// while it is open; a superseded inspection is cheap to cancel. A running install
// owns the form, so the request waits until the install ends (see below).
watch(
  () => [isOpen.value, props.game?.id ?? null, props.preselectedArchive, props.archivePassword, props.downloadVersion, props.downloadPart, props.anotherVersion, props.seed] as const,
  ([open]) => {
    if (!open) {
      stopPolling();
      reset();
      target.value = null;
      seededArchive.value = "";
      seededArchivePassword.value = "";
      seededVersion.value = "";
      seededPart.value = "";
      seededPartCurrent.value = false;
      requestSeed.value = undefined;
      return;
    }
    if (phase.value !== "installing") seedForm();
  },
);

// A dropped archive goes into the open dialog only while it waits for one.
const acceptsDroppedArchive = () => isOpen.value && phase.value === "pick" && !archive.value.trim() && !inspecting.value;
const useDroppedArchive = (path: string) => {
  if (!acceptsDroppedArchive()) return false;
  archive.value = path;
  void inspect();
  return true;
};
defineExpose({ acceptsDroppedArchive, useDroppedArchive });

// A failed install returns the form to "ready"; apply a request that arrived
// meanwhile instead of letting a retry reuse the old game's fields. A finished
// install keeps showing its result for the game it installed.
watch(phase, (next, prev) => {
  if (prev !== "installing" || next !== "ready" || !isOpen.value || !hasPendingRequest()) return;
  if (installError.value) notifyError(`Install for ${target.value?.title || "archive"} failed: ${installError.value}`);
  seedForm();
});
</script>

<template>
  <div v-if="isOpen" class="fixed inset-0 z-50 flex items-center justify-center p-4">
    <div class="absolute inset-0 bg-black/85" @click="close"></div>

    <div
      ref="modalRef"
      role="dialog"
      aria-modal="true"
      aria-labelledby="install-archive-title"
      tabindex="-1"
      class="modal-content w-full max-w-2xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
    >
      <div
        class="px-6 py-5 flex items-center justify-between"
        style="border-bottom: 1px solid var(--border)"
      >
        <div>
          <h3 id="install-archive-title" class="ui-dialog-title ui-dialog-title--large" style="color: var(--text-primary)">
            {{ addingPart ? `Install another part of ${target?.title}` : addingVersion ? `Install another version of ${target?.title}` : isUninstalledTarget ? `Install ${target?.title}` : undecided ? `Install files for ${target?.title}` : isUpdate ? `Install update for ${target?.title}` : "Install from archive" }}
          </h3>
          <p class="text-xs mt-1" style="color: var(--text-muted)">
            {{
              addingPart
                ? "Installs in a separate folder. Your other parts, their saves and mods stay where they are."
                : addingVersion
                ? "Installs in a separate folder. Your default version stays selected, and saves and mods stay where they are."
                : undecided
                ? "Installs the files into your library folder. Choose first whether they replace the installed files."
                : isUninstalledTarget
                ? "Installs the game into your library folder and sets it up on this computer."
                : isUpdate
                ? "Installs the new version into your library folder, carries saves over, and points the game at it."
                : "Installs a downloaded archive (.zip, .7z, .rar or tar) or a single game file, such as an .exe, into your library folder and adds it as a game."
            }}
          </p>
        </div>
        <button
          @click="close"
          aria-label="Close"
          title="Close (Esc)"
          data-toast-ceiling
          class="close-btn shrink-0 ml-4 p-1 rounded-lg"
        >
          <IconX class="w-5 h-5" />
        </button>
      </div>

      <div class="p-6 space-y-4 overflow-y-auto flex-1 min-h-0">
        <div v-if="libraryFolderMissing && !(outsideLibraryFolders && isUpdate)" class="install-warning">
          <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <p class="min-w-0">
            Choose a library folder first. Installs go inside it.
            <button @click="browseLibraryFolder" class="link-btn ml-1 font-semibold">Choose folder</button>
          </p>
        </div>

        <div v-if="libraryFolders.length" class="space-y-2">
          <label for="install-library-folder" class="text-sm">Library folder</label>
          <select v-if="libraryFolders.length > 1" id="install-library-folder" v-model="libraryFolder" @change="folderEdited = true; inspect()" :disabled="phase === 'installing'" class="modal-input w-full text-sm">
            <option v-for="folder in libraryFolders" :key="folder.path" :value="folder.path" :disabled="!folder.available">{{ folder.path }} — {{ formatLibraryFreeSpace(folder.available ? folder.free_bytes : null) }}</option>
          </select>
          <p v-else class="text-sm font-mono break-all">{{ libraryFolders[0]?.path }} — {{ formatLibraryFreeSpace(libraryFolders[0]?.available ? libraryFolders[0]?.free_bytes ?? null : null) }}</p>
          <p v-if="selectedFolderUnavailable" class="text-xs" style="color: var(--warning-text)">This library folder is unavailable. Mount its drive or choose another folder.</p>
        </div>
        <div v-if="outsideLibraryFolders && isUpdate" class="install-warning" data-testid="outside-library-warning">
          <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <div class="min-w-0 space-y-2">
          <p>
            This game is outside your library folders.
            <template v-if="libraryFolderMissing">Add a library folder before you install.</template>
            <template v-else-if="libraryFolder">The install goes to <span class="font-mono break-all">{{ libraryFolder }}</span> instead of next to the current version.</template>
          </p>
          <div class="flex flex-wrap gap-2">
            <button
              v-if="suggestedLibraryFolder"
              type="button"
              class="modal-btn"
              :disabled="addingLibraryFolder || phase === 'installing'"
              @click="addLibraryFolder(suggestedLibraryFolder)"
            >
              Add <span class="font-mono ml-1 break-all">{{ suggestedLibraryFolder }}</span>&nbsp;as a library folder
            </button>
            <button type="button" class="modal-btn" :disabled="addingLibraryFolder || phase === 'installing'" @click="chooseFolderToAdd">
              Choose folder…
            </button>
          </div>
          <p v-if="addLibraryFolderError" style="color: var(--error-text)">{{ addLibraryFolderError }}</p>
          </div>
        </div>
        <fieldset v-if="isUpdate && !isUninstalledTarget && phase !== 'done'" class="flex flex-wrap gap-x-6 gap-y-2 text-sm"
          :aria-describedby="planReason ? 'install-choice-reason' : undefined"
          :disabled="phase === 'installing' || inspecting">
          <legend class="sr-only">Install mode</legend>
          <label class="flex items-center gap-2 cursor-pointer">
            <input v-model="installChoice" type="radio" name="install-mode" value="update" @change="onChoice" />
            Update this game
          </label>
          <label class="flex items-center gap-2 cursor-pointer">
            <input v-model="installChoice" type="radio" name="install-mode" value="part" @change="onChoice" />
            Add as another part
          </label>
          <label class="flex items-center gap-2 cursor-pointer">
            <input v-model="installChoice" type="radio" name="install-mode" value="version" @change="onChoice" />
            Add as another version
          </label>
        </fieldset>
        <div v-if="planReason && phase !== 'done'" id="install-choice-reason" class="install-warning" data-testid="install-choice-reason">
          <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <p class="min-w-0">{{ planReason }}</p>
        </div>
        <div v-if="replacedPart && phase !== 'done'" class="install-warning" data-testid="install-replaces-part">
          <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <p class="min-w-0">This replaces {{ replacedPart }} with {{ filePart }}. To keep both, choose “Add as another part”.</p>
        </div>
        <p v-if="isUninstalledTarget && filePart && phase !== 'done'" class="text-sm" style="color: var(--text-secondary)" data-testid="install-first-part">
          This is {{ filePart }} of the game.{{ filePartCurrent ? "" : " The newest part stays available as an update." }}
        </p>
        <div v-if="installChoice === 'update' && updatableTargets.length" class="space-y-2">
          <label for="install-part" class="text-sm">Part to update</label>
          <select id="install-part" v-model="targetId" @change="onTargetChange" :disabled="phase === 'installing'" class="modal-input w-full text-sm">
            <option :value="null">{{ defaultTargetLabel(target) }}</option>
            <option v-for="part in updatableTargets" :key="part.id" :value="part.id">{{ part.label }}</option>
          </select>
        </div>
        <p v-if="installChoice === 'update' && ownTargetsInside.length" class="text-sm" style="color: var(--warning-text)">The old folder is kept if these targets are not found in the new version: {{ ownTargetsInside.join(', ') }}.</p>

        <div>
        <label for="install-archive-file" class="field-label">Archive or game file</label>
        <div class="flex gap-2">
          <input
            id="install-archive-file"
            v-model="archive"
            type="text"
            placeholder="/path/to/Game-1.0-pc.zip or Game.exe"
            class="modal-input flex-1 text-sm font-mono"
            :disabled="phase === 'installing'"
            @change="inspect"
          />
          <button @click="browseArchive" :disabled="phase === 'installing'" class="modal-btn">
            <IconFolderOpen class="w-4 h-4 mr-1" />
            Browse
          </button>
        </div>
        <PathStatus :path="archive" kind="file" />
        </div>

        <p v-if="inspectError" class="text-sm" style="color: var(--error-text)">{{ inspectError }}</p>
        <template v-if="sourceKind === 'file' && phase !== 'pick' && phase !== 'done'">
          <p class="text-xs" style="color: var(--text-muted)" data-testid="single-file-note">{{ SINGLE_FILE_NOTE }}</p>
          <div v-for="warning in fileWarnings" :key="warning" class="install-warning" role="status" data-testid="single-file-warning">
            <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <p class="min-w-0">{{ warning }}</p>
          </div>
        </template>
        <p v-if="toolError" class="text-sm" style="color: var(--error-text)">{{ toolError }}</p>

        <div v-if="phase !== 'pick'" class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label class="block">
            <span class="field-label">Title</span>
            <input v-model="title" @input="edited.add('title')" type="text" placeholder="Game title" class="modal-input w-full text-sm" :disabled="phase === 'installing'" @keydown.enter="canInstall && install()" />
          </label>
          <label class="block">
            <span class="field-label">Version</span>
            <input v-model="version" @input="edited.add('version')" type="text" placeholder="1.0" class="modal-input w-full text-sm font-mono" :disabled="phase === 'installing'" @keydown.enter="canInstall && install()" />
          </label>
          <label class="block">
            <span class="field-label">Creator</span>
            <input v-model="creator" @input="edited.add('creator')" type="text" placeholder="Developer name" class="modal-input w-full text-sm" :disabled="phase === 'installing'" @keydown.enter="canInstall && install()" />
          </label>
          <label class="block">
            <span class="field-label">Engine</span>
            <input v-model="engine" @input="edited.add('engine')" list="install-engine-options" type="text" placeholder="Ren'Py, RPGM, Unity…" class="modal-input w-full text-sm" :disabled="phase === 'installing'" />
            <datalist id="install-engine-options">
              <option v-for="option in engineOptions" :key="option" :value="option" />
            </datalist>
          </label>
          <div v-if="addingVersion" class="sm:col-span-2">
            <label for="install-version-name" class="field-label">Version name</label>
            <input id="install-version-name" v-model="versionName" class="modal-input w-full text-sm"
              required :aria-invalid="!versionName.trim()" :aria-describedby="versionName.trim() ? undefined : 'version-name-error'"
              :disabled="phase === 'installing' || phase === 'done'" @keydown.enter="canInstall && install()" />
            <p v-if="!versionName.trim()" id="version-name-error" class="text-xs mt-1" style="color: var(--error-text)">
              Enter a version name.
            </p>
          </div>
          <template v-else-if="addingPart">
            <label class="block" :class="{ 'sm:col-span-2': !asksInstalledName }">
              <span class="field-label">Name of this part</span>
              <input id="install-part-name" v-model="partName" type="text" placeholder="Season 2" class="modal-input w-full text-sm"
                required :aria-invalid="!partName.trim() || !!partNameProblem" aria-describedby="part-name-error"
                :disabled="phase === 'installing' || phase === 'done'" @keydown.enter="canInstall && install()" />
            </label>
            <label v-if="asksInstalledName" class="block">
              <span class="field-label">Name of the installed part</span>
              <input id="install-installed-part-name" v-model="installedPartName" type="text" placeholder="Season 1" class="modal-input w-full text-sm"
                required :aria-invalid="!installedPartName.trim()" aria-describedby="part-name-error"
                :disabled="phase === 'installing' || phase === 'done'" @keydown.enter="canInstall && install()" />
            </label>
            <p id="part-name-error" class="text-xs sm:col-span-2" :class="{ 'sr-only': !partNameError }" style="color: var(--error-text)" aria-live="polite">{{ partNameError }}</p>
            <label class="flex items-center gap-2 text-sm sm:col-span-2 cursor-pointer" style="color: var(--text-primary)">
              <input id="install-make-default" v-model="makeDefault" type="checkbox" :disabled="phase === 'installing' || phase === 'done'" />
              Start this part with Play
            </label>
          </template>
          <label v-else class="block sm:col-span-2">
            <span class="field-label">F95Zone thread URL</span>
            <input v-model="f95Url" @change="lookupDetails" type="text" placeholder="https://f95zone.to/threads/…" class="modal-input w-full text-sm font-mono" :disabled="phase === 'installing'" @keydown.enter.prevent="lookupDetails" />
          </label>
          <label v-if="sourceKind === 'archive'" class="block sm:col-span-2" data-testid="archive-password-field">
            <span class="field-label">Archive password (optional)</span>
            <input
              id="install-archive-password"
              v-model="archivePassword"
              type="text"
              autocomplete="off"
              placeholder="Leave empty if the archive has no password"
              class="modal-input w-full text-sm font-mono"
              :disabled="phase === 'installing'"
              @keydown.enter="canInstall && install()"
            />
          </label>
        </div>

        <p v-if="lookupLoading" class="text-xs" style="color: var(--text-muted)">Loading thread details…</p>
        <p v-if="lookupMessage" class="text-xs" style="color: var(--warning-text)">{{ lookupMessage }}</p>
        <p v-if="previewError" class="text-xs" style="color: var(--warning-text)">{{ previewError }}</p>
        <p v-if="enginePending" class="text-xs" style="color: var(--text-muted)">The engine will be detected from the files before choosing the final folder.</p>
        <p v-if="destination" class="text-xs font-mono break-all" style="color: var(--text-muted)">
          Installs to: {{ destination }}
        </p>

        <div v-if="isUpdate && installChoice === 'update' && oldFolder" class="space-y-2">
          <div
            v-if="mismatchedMods.length"
            class="install-warning"
            data-testid="update-mod-mismatches"
          >
            <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <div class="min-w-0 space-y-1">
              <p>
                <template v-if="canKeepOldVersion">
                  {{ mismatchedMods.length === 1
                    ? "This mod is on and was made for another version. To keep playing with it, keep the previous version:"
                    : "These mods are on and were made for another version. To keep playing with them, keep the previous version:" }}
                </template>
                <template v-else>
                  {{ mismatchedMods.length === 1
                    ? "This mod is on and was made for another version:"
                    : "These mods are on and were made for another version:" }}
                </template>
              </p>
              <ul class="list-disc ml-5 space-y-0.5 text-xs">
                <li v-for="mod in mismatchedMods" :key="mod.id">
                  <span class="font-semibold">{{ mod.name }}</span> — made for {{ mod.made_for }}
                </li>
              </ul>
            </div>
          </div>
          <AddedFilesSection
            v-if="replacedInstall"
            v-model:keep="keepAddedFiles"
            :check="addedFilesAnswer"
            :old-version="effectiveOldVersion"
            :can-keep-old-version="canKeepOldVersion"
            :disabled="phase === 'installing'"
          />
          <fieldset
            v-if="canKeepOldVersion"
            class="space-y-2"
            data-testid="old-version-radios"
          >
            <legend class="sr-only">Previous version</legend>
            <label
              class="flex items-start gap-2 text-sm cursor-pointer"
              :class="{ 'ui-choice-disabled': !removable }"
              style="color: var(--text-primary)"
            >
              <input
                type="radio"
                name="install-old-version"
                value="remove"
                data-testid="old-version-remove"
                :checked="effectiveRadioChoice === 'remove'"
                :disabled="!removable || phase === 'installing'"
                class="mt-1"
                @change="oldVersionChoice = 'remove'"
              />
              <span>
                Remove old version
                <span class="block text-xs font-mono break-all" style="color: var(--text-muted)">{{ oldFolder }}</span>
                <span v-if="!removable && removeReason" class="block text-xs" style="color: var(--warning-text)">
                  Kept automatically: {{ removeReason }}
                </span>
              </span>
            </label>
            <label
              class="flex items-start gap-2 text-sm cursor-pointer"
              :class="{ 'ui-choice-disabled': !removable }"
              style="color: var(--text-primary)"
            >
              <input
                type="radio"
                name="install-old-version"
                value="try"
                data-testid="old-version-try"
                :checked="effectiveRadioChoice === 'try'"
                :disabled="!removable || phase === 'installing'"
                class="mt-1"
                @change="oldVersionChoice = 'try'"
              />
              <span>
                Keep until I've tried the new version
                <span class="block text-xs" style="color: var(--text-muted)">
                  Stays as a previous version, and wLib asks after you've tried the new one whether to remove it.
                </span>
                <span v-if="!removable && removeReason" class="block text-xs" style="color: var(--warning-text)">
                  {{ removeReason }}
                </span>
              </span>
            </label>
            <label
              class="flex items-start gap-2 text-sm cursor-pointer"
              style="color: var(--text-primary)"
            >
              <input
                type="radio"
                name="install-old-version"
                value="keep"
                data-testid="old-version-keep"
                :checked="effectiveRadioChoice === 'keep'"
                :disabled="phase === 'installing'"
                class="mt-1"
                @change="oldVersionChoice = 'keep'"
              />
              <span>
                Keep as previous version
                <span class="block text-xs" style="color: var(--text-muted)">
                  Stays in your library as a launchable version target.
                </span>
              </span>
            </label>
            <div
              v-if="(effectiveRadioChoice === 'try' || effectiveRadioChoice === 'keep') && pruneVersions.length"
              class="install-warning"
              data-testid="prune-versions-warning"
            >
              <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <div class="min-w-0 space-y-1">
                <p>
                  Keeping this version goes over your previous versions limit. After the update succeeds, wLib will delete
                  {{ pruneVersions.length === 1 ? "this older kept version and all files inside it, saves included:" : "these older kept versions and all files inside them, saves included:" }}
                </p>
                <ul class="list-disc ml-5 space-y-0.5 text-xs">
                  <li v-for="item in pruneVersions" :key="item.id">
                    <span class="font-semibold">{{ item.label || item.version || "Previous version" }}</span>
                    — <span class="font-mono break-all">{{ item.install_root }}</span>
                  </li>
                </ul>
                <p v-if="prunedTrialVersion" data-testid="prune-trial-note">
                  You haven't confirmed {{ currentInstalledLabel }} yet.
                  <template v-if="removable">Choose <strong>Remove old version</strong> to remove {{ currentInstalledLabel }} and keep {{ prunedTrialVersion.label || prunedTrialVersion.version || "the previous version" }} instead.</template>
                </p>
              </div>
            </div>
          </fieldset>
          <label
            v-else
            class="flex items-start gap-2 text-sm"
            :class="{ 'ui-choice-disabled': !removable }"
            style="color: var(--text-primary)"
            data-testid="old-version-checkbox"
          >
            <input :checked="removeOldChecked" type="checkbox" :disabled="!removable || phase === 'installing'" class="mt-1" @change="onRemoveOldChange" />
            <span>
              Remove old version
              <span class="block text-xs font-mono break-all" style="color: var(--text-muted)">{{ oldFolder }}</span>
              <span v-if="!removable && removeReason" class="block text-xs" style="color: var(--warning-text)">
                Kept automatically: {{ removeReason }}
              </span>
            </span>
          </label>
        </div>

        <p v-if="torrentSource" class="text-xs" style="color: var(--text-muted)">
          <template v-if="torrentSeeding">The downloaded files stay in place and are copied. They are removed when seeding ends.</template>
          <template v-else-if="sourceKind === 'folder'">The downloaded folder is moved into the library when possible, otherwise copied.</template>
          <template v-else>The downloaded files are removed after a successful install.</template>
        </p>
        <label v-else class="flex items-center gap-2 text-sm" style="color: var(--text-primary)">
          <input v-model="deleteArchive" type="checkbox" :disabled="phase === 'installing' || browserFile" />
          {{ deleteSourceLabel(sourceKind) }}
        </label>
        <p v-if="browserFile" class="text-xs" style="color: var(--text-muted)">The file from your browser stays in place.</p>

        <div v-if="phase === 'installing'" class="space-y-2 text-sm" style="color: var(--text-secondary)" role="status" aria-live="polite">
          <div class="flex items-center gap-2">
            <IconLoader2 class="w-4 h-4 animate-spin" aria-hidden="true" />
            <span class="flex-1">
              {{ installStage || "Working…" }}{{ installPercent !== null ? ` ${installPercent}%` : "" }}
            </span>
            <button
              v-if="installCancellable || cancelRequested"
              type="button"
              class="modal-btn"
              :disabled="cancelRequested"
              @click="cancelInstall"
            >
              {{ cancelRequested ? "Cancelling…" : "Cancel install" }}
            </button>
          </div>
          <div
            v-if="installPercent !== null"
            class="install-progress"
            role="progressbar"
            aria-label="Install progress"
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuenow="installPercent"
          >
            <div class="install-progress-bar" :style="{ width: `${installPercent}%` }"></div>
          </div>
        </div>

        <p v-if="installError" class="text-sm" style="color: var(--error-text)">
          {{ installError }}
          <span v-if="launchCandidates.length" class="block mt-2 space-y-1" data-testid="launch-candidates">
            <span class="block text-xs" style="color: var(--text-secondary)">
              Files found in the archive. Nothing was changed yet.
            </span>
            <button
              v-for="candidate in launchCandidates"
              :key="candidate"
              type="button"
              class="modal-btn block w-full text-left font-mono break-all justify-start"
              @click="installWithExecutable(candidate)"
            >
              {{ candidate }}
            </button>
          </span>
          <span v-if="duplicateGameId !== null" class="block mt-2">
            <button type="button" class="modal-btn" @click="installIntoDuplicate">
              Install into that game instead
            </button>
          </span>
        </p>

        <div
          v-if="phase === 'done' && result"
          class="rounded-lg px-4 py-3 text-sm space-y-1"
          style="background: var(--success-bg); color: var(--success-text); border: 1px solid var(--success-border)"
        >
          <p class="font-semibold flex items-center gap-2">
            <IconCheck class="w-4 h-4" />
            Installed to {{ String(result.destination || "") }}
          </p>
          <div v-if="result.needs_executable" class="text-xs space-y-2" style="color: var(--text-primary)">
            <p v-if="chosenExe">Launches <span class="font-mono break-all">{{ chosenExe }}</span>.</p>
            <template v-else>
              <p>The files are in place. Choose the executable inside the installed folder to finish setup.</p>
              <button type="button" class="modal-btn" :disabled="choosingExe" @click="chooseExecutable">
                <IconFolderOpen class="w-4 h-4 mr-1.5" />
                {{ choosingExe ? "Choosing…" : "Choose executable" }}
              </button>
              <p v-if="chooseExeError" style="color: var(--error-text)">{{ chooseExeError }}</p>
            </template>
          </div>
          <p v-for="line in updateModLines(result)" :key="line" class="text-xs" data-install-mods>{{ line }}</p>
          <p v-for="line in addedFilesResultLines(result)" :key="line" class="text-xs" data-testid="added-files-result">{{ line }}</p>
          <p v-if="result.kept_version_target" class="text-xs" data-testid="kept-version-result">
            Previous version kept as {{ result.kept_version_target.label }}.
          </p>
          <div v-if="Array.isArray(result.pruned_versions) && result.pruned_versions.length" class="text-xs" data-testid="pruned-versions-result">
            <p>Removed older kept {{ result.pruned_versions.length === 1 ? "version" : "versions" }}:</p>
            <ul class="list-disc ml-5">
              <li v-for="item in result.pruned_versions" :key="item.id">
                {{ item.label || item.version || "Previous version" }} — <span class="font-mono break-all">{{ item.install_root }}</span>
              </li>
            </ul>
          </div>
          <ul v-if="Array.isArray(result.prune_notes) && result.prune_notes.length" class="text-xs list-disc ml-5" style="color: var(--warning-text)" data-testid="prune-notes-result">
            <li v-for="(note, index) in result.prune_notes" :key="index">{{ note }}</li>
          </ul>
          <p v-if="result.kept_old_folder_reason" class="text-xs">
            Old folder kept: {{ String(result.kept_old_folder_reason) }}
          </p>
          <div v-if="Array.isArray(result.unmoved_targets) && result.unmoved_targets.length" class="text-xs">
            <p>These launch targets were not found in the new version and need attention:</p>
            <ul class="list-disc ml-5">
              <li v-for="(target, index) in result.unmoved_targets" :key="index" class="font-mono">
                {{ String((target as Record<string, unknown>).label || (target as Record<string, unknown>).exe_path) }}
                <span v-if="(target as Record<string, unknown>).backup_folder" class="font-sans">
                  (now points into the kept backup {{ String((target as Record<string, unknown>).backup_folder) }})
                </span>
              </li>
            </ul>
          </div>
        </div>
      </div>

      <div
        data-toast-floor
        class="px-6 py-4 flex justify-end gap-3"
        style="border-top: 1px solid var(--border); background: var(--bg-inset)"
      >
        <button
          v-if="phase !== 'done'"
          @click="close"
          :disabled="phase === 'installing'"
          class="px-5 py-2.5 rounded-lg text-sm font-medium"
          style="color: var(--text-secondary)"
        >
          Cancel
        </button>
        <button
          v-if="phase === 'done'"
          @click="close"
          class="px-6 py-2.5 rounded-lg text-sm font-bold"
          style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)"
        >
          Close
        </button>
        <button
          v-else
          @click="install()"
          :disabled="!canInstall"
          class="ui-btn-solid px-6 py-2.5 rounded-lg text-sm font-bold disabled:cursor-not-allowed"
          style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)"
        >
          {{ phase === "installing" ? "Installing…" : addingPart ? "Install part" : addingVersion ? "Install version" : undecided ? "Install" : isUpdate && !isUninstalledTarget ? "Install update" : "Install game" }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.install-progress { height: 0.375rem; border-radius: var(--radius-full); background: var(--bg-inset); overflow: hidden; }
.install-progress-bar { height: 100%; background: var(--brand); transition: width 0.3s ease; }
.modal-content {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}

.modal-input {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.5rem 1rem;
  color: var(--text-primary);
}
.modal-input::placeholder {
  color: var(--text-muted);
}
.modal-input:focus {
  outline: none;
  border-color: var(--brand);
  box-shadow: 0 0 0 3px var(--focus-ring);
}
.modal-input:disabled {
  opacity: 0.6;
}

.modal-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 4.5rem;
  background: var(--button-bg);
  border: var(--button-border-width) solid var(--button-border);
  color: var(--button-text);
  padding: 0.5rem 1rem;
  border-radius: var(--radius-lg);
  font-size: 0.875rem;
  font-weight: var(--button-weight, 500);
}
.modal-btn:hover:not(:disabled) {
  background: var(--button-hover-bg);
  border-color: var(--button-hover-border, var(--button-border));
  color: var(--button-hover-text, var(--button-text));
}
.modal-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.close-btn {
  color: var(--text-muted);
}
.close-btn:hover {
  color: var(--text-primary);
}

.link-btn {
  color: var(--brand);
}
.link-btn:hover {
  text-decoration: underline;
}

.install-warning {
  display: flex;
  gap: 0.625rem;
  border-radius: var(--radius-lg);
  padding: 0.75rem 1rem;
  font-size: 0.875rem;
  background: var(--bg-inset);
  color: var(--warning-text);
  border: 1px solid color-mix(in srgb, var(--warning-text) 35%, transparent);
}

.field-label {
  display: block;
  font-size: 0.75rem;
  font-weight: 600;
  margin-bottom: 0.25rem;
  color: var(--text-secondary);
}
</style>
