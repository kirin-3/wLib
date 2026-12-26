# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import subprocess
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "ui"
DIALOG = UI / "src/components/modals/ImportFolderModal.vue"

CHECK_PATH_EDIT = """
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { compileScript, parse } = require("@vue/compiler-sfc");
const ts = require("typescript");
const { createRenderer, h, ref } = require("vue");

const first = "/games/A";
const second = "/games/B";
const game = (path) => ({ title: path, exe_path: `${path}/Game.exe`, folder: path, in_library: false });
let finishFirstScan;
const firstScan = new Promise((resolve) => { finishFirstScan = resolve; });
const imported = [];
const editing = process.argv[2] === "edit-while-importing";
const copied = [];
let finishImport;
const api = {
  scanGamesFolder: (path) => path === first ? firstScan : { success: true, games: [game(path)] },
  matchGameNames: async () => ({ success: true, results: [] }),
  importGames: async (games) => {
    imported.push(...games.map(({ exe_path }) => exe_path));
    if (editing) await new Promise((resolve) => { finishImport = resolve; });
    return { added: games.length, errors: [], games: [] };
  },
  listLibraryFolders: async () => [{ path: "/library", is_default: true, available: true, free_bytes: null }],
  // "Keep in place" is the default: no copy is planned or started.
  planImportCopy: editing ? async (folders) => ({ success: true, free_bytes: 9, folders: folders.map((folder) => ({ folder, problem: "", size_bytes: 1 })) }) : assert.fail,
  startGameCopy: editing ? async (items, dest) => { copied.push([items, dest]); return { success: true, queued: [1] }; } : assert.fail,
};

const filename = process.argv[1];
const { descriptor } = parse(fs.readFileSync(filename, "utf8"), { filename });
const { outputText } = ts.transpileModule(compileScript(descriptor, { id: "folder-import" }).content, {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
});
const imports = {
  "../../services/api": { api },
  "../../utils/gameMatch": {
    buildImportRowMatchState: () => ({ kind: "none", chosen: null, candidates: [], conflict: null, removed: false }),
    chunkArray: (items) => (items.length ? [items] : []),
    folderNameFromExePath: () => "",
    candidateIdentities: () => [],
    formatCandidateLabel: () => "",
    formatMatchReasons: () => "",
    toggleImportRowIdentity: (s) => s,
    removeImportRowMatch: (s) => s,
    selectImportRowCandidate: (s) => s,
    sharedMatchRows: () => new Set(),
    toImportGameInputs: (games) => games,
  },
  "../../utils/importCopy": {
    COPY_PLAN_BATCH: 20,
    copyItems: editing ? (_added, games) => games.map(({ folder }) => folder) : assert.fail,
    copyRowNote: () => "",
    copySpaceProblem: editing ? () => "" : assert.fail,
    copySpaceText: () => "",
    copySummary: () => ({ count: 0, blocked: 0, needed: 0, counting: false }),
    importedText: () => "",
    preselectCopyFolder: () => "/library",
    selectedAfterScan: (games) => games.map(({ exe_path }) => exe_path),
  },
  "../../utils/gameFiles": { formatBytes: () => "" },
  "../../utils/toast": { notify() {}, notifyError: assert.fail },
  "../../utils/modalKeyboard": { useModalKeyboard() {} },
  "../PathStatus.vue": {},
  "../MatchIdentityPicker.vue": {},
};
const compiled = {};
new Function("require", "exports", outputText)(
  (name) => Object.hasOwn(imports, name) ? imports[name] : require(name),
  compiled,
);
const component = compiled.default;
component.render = () => null;

const renderer = createRenderer({ createComment: () => ({}), insert() {}, remove() {} });
const dialog = ref();
const app = renderer.createApp({ render: () => h(component, { ref: dialog, modelValue: true }) });

async function check() {
  app.mount({});
  const form = dialog.value.$.setupState;
  if (editing) {
    await new Promise((resolve) => setImmediate(resolve));
    form.folder = second;
    await form.scan();
    form.fileChoice = "copy";
    const importing = form.importSelected();
    // The user changes the choice and the folder before the games are added.
    form.fileChoice = "keep";
    form.folder = first;
    finishImport();
    await importing;
    assert.deepEqual(copied, [[[second], "/library"]], "The confirmed copies start");
    app.unmount();
    return;
  }
  form.folder = first;
  const scan = form.scan();
  const complete = () => finishFirstScan({ success: true, games: [game(first)] });

  if (process.argv[2] === "completed") {
    complete();
    await scan;
    assert.equal(form.selectedGames.length, 1, "The first scan selected a game");
    form.folder = second;
  } else {
    form.folder = second;
    complete();
    await scan;
  }

  await form.importSelected();
  assert.deepEqual(imported, [], "A scan for folder A cannot import games under folder B");
  assert.deepEqual(form.games, [], "Old scan results should be gone");
  assert.equal(form.scanning, false, "The next scan must be available");

  await form.scan();
  await form.importSelected();
  assert.deepEqual(imported, [game(second).exe_path], "Import uses the new folder's scan");
  app.unmount();
}

check().catch((error) => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.parametrize("scenario", ["completed", "pending", "edit-while-importing"])
def test_editing_folder_invalidates_scan(scenario: str) -> None:
    node = shutil.which("node")
    if node is None or not (UI / "node_modules/@vue/compiler-sfc").is_dir():
        pytest.skip("Node and the frontend development dependencies are required")

    dialog = os.environ.get("WLIB_TEST_IMPORT_FOLDER_DIALOG", str(DIALOG))
    result = subprocess.run(
        [node, "--input-type=commonjs", "-e", CHECK_PATH_EDIT, dialog, scenario],
        cwd=UI,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
